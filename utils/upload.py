# -*- coding: utf-8 -*-
"""通用工具：导入文件校验、上传安全"""
import os
import re
import tempfile


# 允许的 Excel 扩展名
ALLOWED_EXCEL_EXT = {'.xlsx', '.xls'}
# 允许的图片扩展名
ALLOWED_IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp'}
# 导入最大行数（防 DoS）
MAX_IMPORT_ROWS = 5000
# 文件名安全正则：中文/英文/数字/常见分隔符
SAFE_FILENAME_RE = re.compile(r'[\x00-\x1f<>:"/\\|?*]')


def _sanitize_filename(fname):
    """安全文件名清洗：保留中文/英文/数字，替换非法字符，防路径穿越。

    werkzeug secure_filename 会丢弃全部非 ASCII 字符（中文文件名被删成空），
    导致上传的「巡检报告2026.docx」保存成「2026.docx」。改为仅替换非法字符。
    """
    name = re.sub(SAFE_FILENAME_RE, '_', fname or '').strip().replace(' ', '_')
    stem, ext = os.path.splitext(name)
    name = stem[:max(0, 150 - len(ext))] + ext if len(name) > 150 else name
    return name or 'upload'


def validate_upload(f, allowed_ext, max_size_mb=20, *, storage_only_zip=False):
    """校验上传文件

    返回: (ok: bool, error: str|None, safe_name: str|None)
    storage_only_zip 仅用于原样归档/下载的完整配置包，禁止用于解析或导入入口。
    """
    if not f or not f.filename:
        return False, '请选择文件', None

    # 1) 扩展名校验
    fname = f.filename
    ext = os.path.splitext(fname)[1].lower()
    if ext not in allowed_ext:
        return False, f'不支持的文件类型: {ext}（允许: {", ".join(sorted(allowed_ext))}）', None

    # 2) 文件名安全处理（保留中文，替换非法字符）
    safe_name = _sanitize_filename(fname)
    # 阻止 path traversal
    if '..' in safe_name or safe_name.startswith('.'):
        return False, '文件名不合法', None

    # 3) 大小校验（Flask 的 MAX_CONTENT_LENGTH 也会兜底；此处给友好错误）
    f.seek(0, os.SEEK_END)
    size = f.tell()
    f.seek(0)
    if size > max_size_mb * 1024 * 1024:
        return False, f'文件过大（{size//1024}KB > {max_size_mb}MB）', None

    from utils.upload_content import inspect_content, inspect_stored_zip, detach_report_template, UnsafeUpload
    try:
        budget = min(max_size_mb * 4, 1024) * 1024 * 1024
        if storage_only_zip:
            if ext != '.zip':
                raise UnsafeUpload('完整配置包仅支持 ZIP 格式')
            inspect_stored_zip(f)
        elif ext == '.docx':
            normalized = detach_report_template(f, budget)
            if normalized is not None:
                if normalized.getbuffer().nbytes > max_size_mb * 1024 * 1024:
                    normalized.close()
                    return False, '移除模板关联后的文件超过上传大小限制', None
                old_stream = f.stream
                f.stream = normalized
                old_stream.close()
                f.safety_notes = ['已移除 Word 外部模板关联，保留文档正文、样式和内嵌图片']
                from flask import current_app, has_app_context
                if has_app_context():
                    current_app.logger.info('报告上传：已移除外部模板关联；文件名=%s', safe_name)
        else:
            inspect_content(f, ext, budget)
    except UnsafeUpload as exc:
        return False, str(exc), None

    return True, None, safe_name


def save_uploaded_file(f, path):
    """Write through a private temporary file; publish inert, owner-readable data.

    POSIX files become 0400 after writing. Deletion uses directory permissions.
    Windows ACLs remain deployment-managed; setting its read-only flag would
    prevent the existing deletion flow. Never execute or extract this file.
    """
    destination = os.path.abspath(os.fspath(path))
    fd, temporary = tempfile.mkstemp(prefix='.upload-', dir=os.path.dirname(destination))
    try:
        with os.fdopen(fd, 'wb') as target:
            f.save(target)
            target.flush()
            if os.name == 'posix':
                os.fchmod(target.fileno(), 0o400)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_temp_upload(f, suffix=None):
    """保存上传文件到临时目录并返回路径"""
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix or '')
    tmp.close()
    try:
        save_uploaded_file(f, tmp.name)
    except Exception:
        cleanup_temp_file(tmp.name)
        raise
    return tmp.name


def open_excel(path, app=None, max_rows=MAX_IMPORT_ROWS):
    """打开上传的 Excel 并校验行数

    返回: (wb, ws, error_response|None)
    error_response 不为 None 时直接返回给调用方
    """
    import openpyxl
    try:
        from utils.upload_content import inspect_content
        with open(path, 'rb') as source:
            inspect_content(source, '.xlsx')
        wb = openpyxl.load_workbook(path, read_only=True, keep_links=False)
        ws = wb.active
    except Exception as e:
        if app:
            app.logger.exception('Excel 解析失败: %s', path)
        return None, None, ('无法解析 Excel: %s' % e, 'danger', 'redirect')

    if (ws.max_row or 0) > max_rows or (ws.max_column or 0) > 256:
        wb.close()
        return None, None, (
            '导入文件行数或列数超限（最多 %d 行、256 列）' % max_rows,
            'danger',
            'redirect',
        )
    wb.close()
    wb = openpyxl.load_workbook(path, keep_links=False)
    return wb, wb.active, None


def cleanup_temp_file(path):
    """清理临时文件（吞 OSError）"""
    import os
    try:
        os.unlink(path)
    except Exception:
        pass
