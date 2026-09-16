# -*- coding: utf-8 -*-
"""
P1-3.2: 统一 Excel 导出工具

提供：
- export_xlsx(headers, rows, filename): 标准导出，列头 + 行数据（单 sheet）
- export_xlsx_sheets(sheets, filename): 多 sheet 导出（如客户汇总 + 任务明细）
"""
import os
import tempfile


def _write_sheet(ws, headers, rows, use_styles=True,
                 header_color=('1890FF', '096DD9'), column_value_styles=None):
    """向已创建的工作表写入带样式的表头与数据行。"""
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side

    thin_border = None
    if use_styles:
        header_font = Font(name='微软雅黑', bold=True, size=11, color='FFFFFF')
        header_fill = PatternFill(start_color=header_color[0], end_color=header_color[1], fill_type='solid')
        header_align = Alignment(horizontal='center', vertical='center')
        thin = Side(style='thin')
        thin_border = Border(left=thin, right=thin, top=thin, bottom=thin)
        for col_idx, h in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_idx, value=h)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align
            cell.border = thin_border
    else:
        for col_idx, h in enumerate(headers, 1):
            ws.cell(row=1, column=col_idx, value=h)

    for row_idx, row in enumerate(rows, 2):
        for col_idx, val in enumerate(row, 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val or '')
            if use_styles:
                cell.alignment = Alignment(vertical='center')
                cell.border = thin_border
            value_styles = (column_value_styles or {}).get(col_idx, {})
            value_style = value_styles.get(str(val))
            if value_style:
                fill_color = value_style.get('fill')
                if fill_color:
                    cell.fill = PatternFill(
                        start_color=fill_color,
                        end_color=fill_color,
                        fill_type='solid',
                    )
                cell.font = Font(
                    name='微软雅黑',
                    size=10,
                    color=value_style.get('font_color', '000000'),
                    bold=value_style.get('bold', False),
                )
                cell.alignment = Alignment(
                    horizontal=value_style.get('horizontal', 'center'),
                    vertical='center',
                )

    # 设置列宽
    for col_idx, h in enumerate(headers, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = max(len(str(h)) * 2.5, 18)


def _save_workbook(wb, filename):
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.xlsx')
    wb.save(tmp.name)
    tmp.close()
    return tmp.name, filename


def export_xlsx(headers, rows, filename, sheet_name='Sheet1', use_styles=True,
                header_color=('1890FF', '096DD9'), column_value_styles=None):
    """生成 Excel 并通过 send_from_directory 发送给客户端

    :param headers: 列名 list，如 ['客户名称', '电话']
    :param rows: 数据 list of list，如 [['张三', '138...'], ...]
    :param filename: 客户端看到的下载文件名
    :param sheet_name: 工作表名
    :param use_styles: 是否使用彩色表头样式
    :param header_color: (起始色, 结束色) 表头渐变，默认蓝；备件用绿 ('52C41A','389E0D')
    :param column_value_styles: 按单元格值设置样式，格式为
        {列号(从 1 开始): {'值': {'fill': '背景色', 'font_color': '文字色',
                                  'bold': True, 'horizontal': 'center'}}}
    :return: (file_path, download_name) — 传给 send_from_directory
    """
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    _write_sheet(ws, headers, rows, use_styles=use_styles,
                 header_color=header_color, column_value_styles=column_value_styles)
    return _save_workbook(wb, filename)


def export_xlsx_sheets(sheets, filename):
    """多 sheet 导出（如工时分析：客户汇总 + 任务明细）。

    :param sheets: [{'name': '客户汇总', 'headers': [...], 'rows': [...],
                     'use_styles': True, 'header_color': (...),
                     'column_value_styles': {...}}, ...]
    :return: (file_path, download_name)
    """
    import openpyxl
    wb = openpyxl.Workbook()
    for index, spec in enumerate(sheets):
        ws = wb.active if index == 0 else wb.create_sheet()
        ws.title = spec.get('name') or f'Sheet{index + 1}'
        _write_sheet(
            ws, spec.get('headers') or [], spec.get('rows') or [],
            use_styles=spec.get('use_styles', True),
            header_color=spec.get('header_color', ('1890FF', '096DD9')),
            column_value_styles=spec.get('column_value_styles'))
    return _save_workbook(wb, filename)


def cleanup_export_tmp(path):
    """清理导出临时文件"""
    try:
        os.unlink(path)
    except Exception:
        pass


def send_temp_export(path, download_name, *, cleanup_paths=()):
    """Send a generated file and remove all temporary artifacts on response close."""
    from flask import send_file

    response = send_file(path, as_attachment=True, download_name=download_name)

    def _cleanup():
        cleanup_export_tmp(path)
        for extra in cleanup_paths:
            cleanup_export_tmp(extra)

    response.call_on_close(_cleanup)
    return response
