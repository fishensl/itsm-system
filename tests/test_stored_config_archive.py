import io
import stat
import zipfile

import pytest
from werkzeug.datastructures import FileStorage

from utils.upload import validate_upload
from utils import upload_content


def packed(items):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in items:
            archive.writestr(name, data)
    return stream.getvalue()


def stored(data, filename='客户配置.zip', max_mb=20):
    file = FileStorage(io.BytesIO(data), filename=filename)
    result = validate_upload(file, {'.zip', '.docx'}, max_mb, storage_only_zip=True)
    assert file.tell() == 0
    assert file.read() == data
    return result


def test_storage_accepts_deep_archives_without_opening_member_content(monkeypatch):
    data = packed([('交换机.bak', b'\x00\xff vendor binary'),
                   ('启动配置', b'hostname core'),
                   ('UTF16.cfg', '配置'.encode('utf-16')),
                   ('原厂恢复脚本.py', b'print("restore")'),
                   ('配置清单.xlsx', b'opaque vendor attachment')])
    for _ in range(8):
        data = packed([('归档.zip', data)])

    def no_member_access(*args, **kwargs):
        raise AssertionError('Configuration archive contents must stay opaque')

    monkeypatch.setattr(zipfile.ZipFile, 'open', no_member_access)
    assert stored(data) == (True, None, '客户配置.zip')


def test_storage_does_not_reject_repetitive_logs_or_vendor_files():
    data = packed([('日志.log', b'A' * (2 * 1024 * 1024)), ('设备备份.bin', b'\x00\x01')])
    assert stored(data)[0]
    # General ZIP uploads still use the strict document policy.
    assert not validate_upload(FileStorage(io.BytesIO(data), filename='报告.zip'), {'.zip'})[0]


def test_storage_accepts_real_encrypted_zip():
    import pyzipper
    stream = io.BytesIO()
    with pyzipper.AESZipFile(stream, 'w', encryption=pyzipper.WZ_AES) as archive:
        archive.setpassword(b'test-fixture-only')
        archive.writestr('设备备份.dat', b'opaque encrypted backup')
    assert stored(stream.getvalue())[0]


@pytest.mark.parametrize('name', ['../escape.cfg', '/etc/passwd', r'C:\config.cfg',
                                  r'folder\..\escape.cfg', 'config.cfg:stream'])
def test_storage_rejects_outer_unsafe_paths(name):
    ok, error, _ = stored(packed([(name, b'content')]))
    assert not ok and '不安全' in error


def test_storage_rejects_outer_links_and_duplicate_paths():
    link = zipfile.ZipInfo('link.cfg')
    link.create_system = 3
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    assert '符号链接' in stored(packed([(link, b'../../secret')]))[1]
    assert '重复路径' in stored(packed([('a/b.cfg', b'one'), ('a/./b.cfg', b'two')]))[1]


@pytest.mark.parametrize('data', [b'', b'not a zip', b'PK\x03\x04truncated',
                                 b'MZ' + packed([('a.cfg', b'data')]), packed([])])
def test_storage_rejects_empty_corrupt_or_self_extracting_zip(data):
    assert not stored(data)[0]


def test_storage_keeps_upload_size_entry_limit_and_extension_checks(monkeypatch):
    data = packed([('a.cfg', b'one'), ('b.cfg', b'two')])
    assert '文件过大' in stored(data, max_mb=0)[1]
    assert '仅支持 ZIP' in stored(data, filename='not-a-config.docx')[1]
    monkeypatch.setattr(upload_content, 'MAX_STORED_ZIP_ENTRIES', 1)
    assert '外层条目' in stored(data)[1]
