import io
import os
import stat

import pytest
from werkzeug.datastructures import FileStorage

from utils.upload import save_uploaded_file, save_temp_upload, cleanup_temp_file


def test_upload_remains_readable_replaceable_and_deletable(tmp_path):
    path = tmp_path / '设备配置.cfg'
    for content in (b'hostname core', b'hostname updated'):
        save_uploaded_file(FileStorage(io.BytesIO(content)), path)
        assert path.read_bytes() == content
        if os.name == 'posix':
            assert stat.S_IMODE(path.stat().st_mode) == 0o400
    path.unlink()
    assert list(tmp_path.iterdir()) == []


def test_failed_write_preserves_existing_file_and_cleans_temporary(tmp_path):
    class BrokenUpload:
        def save(self, destination):
            destination.write(b'partial')
            raise OSError('interrupted')

    path = tmp_path / 'report.pdf'
    path.write_bytes(b'original')
    with pytest.raises(OSError, match='interrupted'):
        save_uploaded_file(BrokenUpload(), path)
    assert path.read_bytes() == b'original'
    assert list(tmp_path.iterdir()) == [path]


def test_import_temp_file_can_be_read_and_removed():
    path = save_temp_upload(FileStorage(io.BytesIO(b'import data')), suffix='.xlsx')
    try:
        with open(path, 'rb') as source:
            assert source.read() == b'import data'
    finally:
        cleanup_temp_file(path)
    assert not os.path.exists(path)
