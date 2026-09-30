import io
import stat
import zipfile

import pytest
from werkzeug.datastructures import FileStorage

from utils.upload import validate_upload


def check(data, filename):
    file = FileStorage(io.BytesIO(data), filename=filename)
    result = validate_upload(file, {'.xlsx', '.docx', '.pdf', '.zip', '.cfg', '.png', '.xml', '.doc'})
    assert file.tell() == 0
    return result


def archive(items, compression=zipfile.ZIP_DEFLATED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression) as z:
        for name, data in items:
            z.writestr(name, data)
    return buffer.getvalue()


@pytest.mark.parametrize('name,data', [
    ('a.docx', b'MZ binary'), ('a.pdf', b'<html>test</html>'),
    ('a.png', b'not a picture'), ('a.cfg', b'MZ executable'),
    ('a.cfg', b'<script>alert(1)</script>'), ('a.doc', b'legacy'),
    ('a.xml', b'<!DOCTYPE a [<!ENTITY x "test">]><a>&x;</a>'),
    ('a.pdf', b'%PDF-1.4 /JavaScript (test) %%EOF'),
])
def test_rejects_disguised_or_active_content(name, data):
    assert not check(data, name)[0]


@pytest.mark.parametrize('member', ['../config.cfg', '/config.cfg', 'C:/config.cfg', 'run.exe', 'nested.zip'])
def test_rejects_unsafe_archive_members(member):
    assert not check(archive([(member, b'data')]), 'config.zip')[0]


def test_rejects_zip_bomb_and_symlink():
    assert not check(archive([('config.cfg', b'A' * (2 * 1024 * 1024))]), 'config.zip')[0]
    link = zipfile.ZipInfo('link.cfg')
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    assert not check(archive([(link, b'../../secret')]), 'config.zip')[0]


def test_safe_config_archive_and_text_are_accepted():
    assert check(archive([('switch/core.cfg', b'hostname core\ninterface vlan 10')]), 'config.zip')[0]
    assert check(b'hostname core\ninterface vlan 10', 'config.cfg')[0]


def test_nested_config_archives_are_accepted_without_extraction(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = archive([('核心交换机/配置.cfg', b'hostname core')])
    for _ in range(3):
        data = archive([('设备资料.zip', data)])
    assert check(data, '全套配置.zip')[0]
    assert list(tmp_path.iterdir()) == []
    assert not check(archive([('too-deep.zip', data)]), '全套配置.zip')[0]


@pytest.mark.parametrize('name,data', [('../escape.cfg', b'hostname test'),
                                      ('run.exe', b'MZ executable'),
                                      ('script.cfg', b'<script>unsafe</script>'),
                                      ('fake.zip', b'not a zip'),
                                      ('bomb.cfg', b'A' * (2 * 1024 * 1024))],
                         ids=['traversal', 'executable', 'script', 'fake-zip', 'zip-bomb'])
def test_nested_archive_keeps_content_and_path_checks(name, data):
    nested = archive([(name, data)])
    assert not check(archive([('nested.zip', nested)]), 'config.zip')[0]


def test_nested_archives_share_size_and_entry_budgets(monkeypatch):
    from utils import upload_content
    data = archive([('one.zip', archive([('a.cfg', b'abc')])),
                    ('two.zip', archive([('b.cfg', b'def')]))])
    monkeypatch.setattr(upload_content, 'MAX_ARCHIVE_ENTRIES', 3)
    assert not check(data, 'config.zip')[0]  # Each zip fits separately, combined count does not.
    monkeypatch.setattr(upload_content, 'MAX_ARCHIVE_ENTRIES', 2000)
    inner = archive([('a.cfg', b'abc' * 100)], zipfile.ZIP_STORED)
    data = archive([('one.zip', inner), ('two.zip', inner)])
    stream = io.BytesIO(data)
    with pytest.raises(upload_content.UnsafeUpload, match='展开大小'):
        upload_content.inspect_content(stream, '.zip', budget=len(inner) * 2 + 400)
    assert stream.tell() == 0


def test_asset_workbook_rejects_formula_and_accepts_values():
    from openpyxl import Workbook
    workbook = Workbook()
    workbook.active.append(['名称', '备注'])
    workbook.active.append(['core', '=1+1'])
    buffer = io.BytesIO()
    workbook.save(buffer)
    assert not check(buffer.getvalue(), 'assets.xlsx')[0]
    workbook.active['B2'] = 'ordinary text'
    buffer = io.BytesIO()
    workbook.save(buffer)
    assert check(buffer.getvalue(), 'assets.xlsx')[0]


def test_rejects_macro_and_external_office_relationships():
    from docx import Document
    buffer = io.BytesIO()
    Document().save(buffer)
    with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as original:
        entries = [(name, original.read(name)) for name in original.namelist()]
    assert not check(archive(entries + [('word/vbaProject.bin', b'macro')]), 'report.docx')[0]
    relation = b'<Relationships><Relationship TargetMode="External" Type="template" Target="https://example.invalid"/></Relationships>'
    assert not check(archive(entries + [('word/_rels/evil.rels', relation)]), 'report.docx')[0]


def template_report(target='file:///C:/Users/engineer/Templates/report.dotx'):
    from docx import Document
    from lxml import etree
    report = Document()
    report.add_paragraph('现场检查正常；交换机与路由器配置已归档。')
    buffer = io.BytesIO()
    report.save(buffer)
    with zipfile.ZipFile(buffer) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    word_ns = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    rel_ns = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    settings = etree.fromstring(parts['word/settings.xml'])
    node = etree.SubElement(settings, '{' + word_ns + '}attachedTemplate')
    node.set('{' + rel_ns + '}id', 'rIdTemplate')
    parts['word/settings.xml'] = etree.tostring(settings)
    root = etree.Element('Relationships', nsmap={None: 'http://schemas.openxmlformats.org/package/2006/relationships'})
    etree.SubElement(root, 'Relationship', Id='rIdTemplate', Type=rel_ns + '/attachedTemplate', Target=target, TargetMode='External')
    parts['word/_rels/settings.xml.rels'] = etree.tostring(root)
    return parts


@pytest.mark.parametrize('target', ['file:///C:/old/巡检模板.dotx', 'https://example.invalid/template.dotm', r'\\server\share\template.dotx'])
def test_report_template_detached_without_fetching_or_changing_body(target):
    from docx import Document
    from utils.upload_content import inspect_content
    parts = template_report(target)
    file = FileStorage(io.BytesIO(archive(parts.items())), filename='巡检报告.docx')
    assert validate_upload(file, {'.docx'}) == (True, None, '巡检报告.docx')
    assert file.tell() == 0
    assert file.safety_notes
    inspect_content(file, '.docx')  # Persisted bytes satisfy the strict validator.
    with zipfile.ZipFile(file) as clean:
        for name, data in parts.items():
            if name not in ('word/settings.xml', 'word/_rels/settings.xml.rels'):
                assert clean.read(name) == data
        assert b'attachedTemplate' not in clean.read('word/settings.xml')
        assert b'rIdTemplate' not in clean.read('word/_rels/settings.xml.rels')
    file.seek(0)
    assert Document(file).paragraphs[0].text == '现场检查正常；交换机与路由器配置已归档。'


def test_template_normalization_does_not_let_other_external_resources_through():
    parts = template_report()
    parts['word/_rels/document.xml.rels'] = b'<Relationships><Relationship TargetMode="External" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="https://example.invalid/image.png"/></Relationships>'
    ok, error, _ = check(archive(parts.items()), 'report.docx')
    assert not ok and '图片' in error and '嵌入' in error
    parts = template_report()
    parts['word/vbaProject.bin'] = b'active'
    assert not check(archive(parts.items()), 'report.docx')[0]
    parts = template_report()
    parts['_xmlsignatures/sig1.xml'] = b'<signature/>'
    assert '数字签名' in check(archive(parts.items()), 'report.docx')[1]


@pytest.mark.parametrize('target,accepted', [('https://example.invalid/manual', True), ('mailto:ops@example.invalid', True), ('file:///C:/evil.exe', False), ('javascript:alert(1)', False)])
def test_office_hyperlinks_are_passive_supported_schemes(target, accepted):
    from lxml import etree
    parts = template_report()
    root = etree.Element('Relationships')
    etree.SubElement(root, 'Relationship', Id='link', TargetMode='External', Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink', Target=target)
    parts['word/_rels/document.xml.rels'] = etree.tostring(root)
    assert check(archive(parts.items()), 'report.docx')[0] is accepted
