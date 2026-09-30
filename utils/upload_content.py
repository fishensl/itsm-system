"""Bounded file-structure checks. These checks are not antivirus or CDR."""
import io
import os
import re
import stat
import warnings
import zipfile
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from defusedxml import ElementTree

TEXT_EXTENSIONS = {'.txt', '.cfg', '.conf', '.log', '.text', '.ini', '.json', '.yaml', '.yml'}
IMAGE_FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.gif': 'GIF',
                 '.bmp': 'BMP', '.webp': 'WEBP'}
OFFICE_PARTS = {'.docx': 'word/document.xml', '.xlsx': 'xl/workbook.xml', '.vsdx': 'visio/document.xml'}
ARCHIVE_EXTENSIONS = TEXT_EXTENSIONS | set(IMAGE_FORMATS) | set(OFFICE_PARTS) | {'.pdf', '.xml', '.drawio', '.zip'}
MAX_ARCHIVE_ENTRIES = 2000
MAX_STORED_ZIP_ENTRIES = 10000
MAX_ARCHIVE_DEPTH = 4
MAX_MEMBER_BYTES = 128 * 1024 * 1024
MAX_XML_BYTES = 16 * 1024 * 1024
OFFICE_REL_BASES = ('http://schemas.openxmlformats.org/officeDocument/2006/relationships/',
                    'http://purl.oclc.org/ooxml/officeDocument/relationships/')


class UnsafeUpload(ValueError):
    pass


def _xml(data):
    if len(data) > MAX_XML_BYTES:
        raise UnsafeUpload('XML 内容过大')
    return ElementTree.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)


def inspect_stored_zip(stream):
    """Check only the outer directory of a download-only configuration archive.

    Members are opaque: do not decompress, parse, normalize or execute them.
    This policy must not be used by importers, previews or document parsers.
    Encrypted/nested archives and vendor backup formats are stored unchanged.
    """
    try:
        stream.seek(0)
        if stream.read(4) not in (b'PK\x03\x04', b'PK\x05\x06'):
            raise UnsafeUpload('配置包必须为 ZIP 格式，不支持改名文件或自解压程序')
        stream.seek(0)
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            if not entries or len(entries) > MAX_STORED_ZIP_ENTRIES:
                raise UnsafeUpload(f'配置包为空或外层条目超过 {MAX_STORED_ZIP_ENTRIES} 项，请分包上传')
            seen = set()
            for entry in entries:
                name = entry.orig_filename.replace('\\', '/')
                path = PurePosixPath(name)
                normalized = str(path).casefold()
                if (not name or name.startswith('/') or ':' in name or '..' in path.parts or
                        any(ord(c) < 32 for c in name) or normalized in seen):
                    raise UnsafeUpload('配置包外层包含不安全或重复路径')
                seen.add(normalized)
                if stat.S_ISLNK(entry.external_attr >> 16):
                    raise UnsafeUpload('配置包外层不支持符号链接，请打包实际文件')
    except UnsafeUpload:
        raise
    except Exception as exc:
        raise UnsafeUpload('配置包 ZIP 目录损坏或格式不正确，请重新压缩后上传') from exc
    finally:
        stream.seek(0)


def _archive(stream, ext, budget, state, depth):
    if depth >= MAX_ARCHIVE_DEPTH:
        raise UnsafeUpload('压缩包嵌套超过 4 层（含最外层及 Office 容器）')
    with zipfile.ZipFile(stream) as archive:
        entries = archive.infolist()
        state['entries'] += len(entries)
        if not entries or state['entries'] > MAX_ARCHIVE_ENTRIES:
            raise UnsafeUpload('压缩包为空或累计文件数量超限')
        seen = set()
        for entry in entries:
            name = entry.filename.replace('\\', '/')
            parts = PurePosixPath(name).parts
            if (name.startswith('/') or ':' in name or '..' in parts or
                    '\x00' in name or name.casefold() in seen):
                raise UnsafeUpload('压缩包包含不安全或重复路径')
            seen.add(name.casefold())
            if stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                raise UnsafeUpload('不支持符号链接或加密压缩包')
            state['bytes'] += entry.file_size
            if (state['bytes'] > budget or entry.file_size > MAX_MEMBER_BYTES or
                    (entry.file_size > 1024 * 1024 and
                     entry.file_size > max(1, entry.compress_size) * 200)):
                raise UnsafeUpload('压缩包展开大小或压缩比超限')
        names = {e.filename for e in entries}
        if ext in OFFICE_PARTS and not {'[Content_Types].xml', OFFICE_PARTS[ext]} <= names:
            raise UnsafeUpload('Office 文件结构与扩展名不符')
        for entry in entries:
            if entry.is_dir():
                continue
            name = entry.filename.replace('\\', '/').lower()
            member_ext = os.path.splitext(name)[1]
            if ext in OFFICE_PARTS:
                if ('vbaproject' in name or '/embeddings/' in name or '/activex/' in name or
                        '/externallinks/' in name or member_ext in {'.exe', '.dll', '.js', '.vbs'}):
                    raise UnsafeUpload('Office 文件包含宏、嵌入对象或外部数据链接')
            elif member_ext not in ARCHIVE_EXTENSIONS:
                raise UnsafeUpload('压缩包包含不允许的文件类型')
            # read() validates CRC; the central-directory budget bounds memory use.
            data = archive.read(entry)
            if ext in OFFICE_PARTS:
                if member_ext in {'.xml', '.rels'}:
                    root = _xml(data)
                    if ext == '.xlsx' and name.startswith('xl/worksheets/'):
                        rows = [n for n in root.iter() if n.tag.rsplit('}', 1)[-1] == 'row']
                        if len(rows) > 5000:
                            raise UnsafeUpload('Excel 实际行数超过 5000')
                        for row in rows:
                            if int(row.attrib.get('r', '0')) > 5000 or len(row) > 256:
                                raise UnsafeUpload('Excel 行数或列数超限')
                    for node in root.iter():
                        values = ' '.join(node.attrib.values()).lower()
                        if 'macroenabled' in values or 'vbaproject' in values:
                            raise UnsafeUpload('不支持含宏的 Office 文件')
                        if node.attrib.get('TargetMode', '').lower() == 'external':
                            relation = node.attrib.get('Type', '')
                            target = node.attrib.get('Target', '')
                            if relation in {base + 'hyperlink' for base in OFFICE_REL_BASES}:
                                if urlsplit(target.strip()).scheme.lower() not in {'http', 'https', 'mailto'}:
                                    raise UnsafeUpload('Office 超链接指向本地文件或不支持的协议，请移除该链接后上传')
                            elif (ext == '.docx' and depth == 0 and name == 'word/_rels/settings.xml.rels'
                                  and relation in {base + 'attachedTemplate' for base in OFFICE_REL_BASES}
                                  and 'detachable_templates' in state):
                                state['detachable_templates'].add(node.attrib.get('Id', ''))
                            else:
                                kind = relation.rsplit('/', 1)[-1]
                                hint = ('图片使用了外部链接，请在 Word/WPS 中将图片嵌入文档后上传'
                                        if kind == 'image' else
                                        '文档关联外部模板，请移除模板关联或另存为 PDF 后上传'
                                        if kind in ('attachedTemplate', 'template') else
                                        '请将链接对象转换为文档内的静态内容，或另存为 PDF 后上传')
                                raise UnsafeUpload(f'Office 文件包含外部资源关系（{kind[:60] or "未知类型"}）；{hint}')
                        if (ext == '.xlsx' and node.tag.rsplit('}', 1)[-1] == 'f'):
                            raise UnsafeUpload('资产/导入表不允许公式，请粘贴为值后上传')
                elif member_ext in IMAGE_FORMATS:
                    inspect_content(io.BytesIO(data), member_ext, budget,
                                    _archive_state=state, _archive_depth=depth + 1)
            else:
                inspect_content(io.BytesIO(data), member_ext, budget,
                                _archive_state=state, _archive_depth=depth + 1)


def inspect_content(stream, ext, budget=128 * 1024 * 1024, *,
                    _archive_state=None, _archive_depth=0, _detachable_templates=None):
    """Validate a seekable stream, leaving it at the beginning even after failure."""
    try:
        stream.seek(0)
        head = stream.read(1024)
        stream.seek(0)
        if not head:
            raise UnsafeUpload('不能上传空文件')
        if ext in {'.doc', '.xls', '.vsd'}:
            raise UnsafeUpload('旧版二进制 Office 文件无法安全检查，请转换为 docx/xlsx/vsdx 或 PDF')
        if ext in OFFICE_PARTS or ext == '.zip':
            state = _archive_state if _archive_state is not None else {'bytes': 0, 'entries': 0}
            if _detachable_templates is not None:
                state['detachable_templates'] = _detachable_templates
            _archive(stream, ext, budget, state, _archive_depth)
        elif ext in IMAGE_FORMATS:
            from PIL import Image
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(stream) as picture:
                    if picture.format != IMAGE_FORMATS[ext] or picture.width * picture.height > 25_000_000:
                        raise UnsafeUpload('图片格式不符或像素数量超限')
                    picture.verify()
        elif ext == '.pdf':
            if not head.startswith(b'%PDF-'):
                raise UnsafeUpload('PDF 文件签名不正确')
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 2048))
            if b'%%EOF' not in stream.read():
                raise UnsafeUpload('PDF 文件结构不完整')
            # Supplementary check only; compressed/obfuscated payloads need AV/CDR.
            stream.seek(0)
            tail = b''
            while chunk := stream.read(64 * 1024):
                data = tail + chunk
                if re.search(rb'/(JavaScript|JS|Launch|EmbeddedFile|OpenAction|AA)\b', data):
                    raise UnsafeUpload('PDF 包含活动内容或嵌入文件')
                tail = data[-64:]
        elif ext in {'.xml', '.drawio'}:
            _xml(stream.read(MAX_XML_BYTES + 1))
        elif ext in TEXT_EXTENSIONS:
            # Device configurations are inert text, never executable server content.
            if head.startswith((b'MZ', b'\x7fELF', b'PK\x03\x04')) or b'\x00' in head:
                raise UnsafeUpload('配置文件必须是文本，不能使用二进制或压缩文件伪装')
            tail = b''
            while chunk := stream.read(64 * 1024):
                if b'\x00' in chunk:
                    raise UnsafeUpload('文本文件包含二进制内容')
                data = (tail + chunk).lower()
                if any(marker in data for marker in (b'<?php', b'<script', b'<html', b'<!doctype html')):
                    raise UnsafeUpload('文本文件包含网页或脚本内容')
                tail = data[-32:]
        else:
            raise UnsafeUpload('没有适用于此文件类型的安全校验器')
    except UnsafeUpload:
        raise
    except Exception as exc:
        raise UnsafeUpload('文件内容损坏或与扩展名不符') from exc
    finally:
        stream.seek(0)


def detach_report_template(stream, budget):
    """Detach only Word's template dependency, never fetch or delete visible content.

    The strict validator runs again on the result. Other external resources remain
    blocked. Keep untouched ZIP parts byte-identical and preserve XML namespaces.
    """
    template_ids = set()
    inspect_content(stream, '.docx', budget, _detachable_templates=template_ids)
    if not template_ids:
        return None
    from lxml import etree
    result = io.BytesIO()
    try:
        with zipfile.ZipFile(stream) as original, zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as output:
            if any(n.lower().startswith('_xmlsignatures/') for n in original.namelist()):
                raise UnsafeUpload('带数字签名的报告不能自动移除模板关联，请在签名前移除外部模板或上传 PDF')
            if 'word/settings.xml' not in original.namelist():
                raise UnsafeUpload('Word 模板关系缺少设置部件，请重新另存为 docx 或 PDF')
            for item in original.infolist():
                data = original.read(item)
                if item.filename in {'word/settings.xml', 'word/_rels/settings.xml.rels'}:
                    root = etree.fromstring(data, parser=etree.XMLParser(resolve_entities=False, no_network=True))
                    for node in list(root):
                        local = etree.QName(node).localname
                        if ((item.filename.endswith('.rels') and node.get('Id') in template_ids) or
                                (item.filename == 'word/settings.xml' and local in ('attachedTemplate', 'linkStyles'))):
                            root.remove(node)
                    data = etree.tostring(root, encoding='UTF-8', xml_declaration=True)
                output.writestr(item, data)
        inspect_content(result, '.docx', budget)
        return result
    except UnsafeUpload:
        result.close()
        raise
    except Exception as exc:
        result.close()
        raise UnsafeUpload('Word 模板关联无法安全移除，请另存为 docx 或 PDF 后上传') from exc
    finally:
        stream.seek(0)
