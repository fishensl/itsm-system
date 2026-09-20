"""Real OS process-lock coverage, no production scheduler is started."""
import subprocess
import sys

from utils import scheduler


def test_scheduler_lock_is_exclusive_and_released_on_exit(tmp_path, monkeypatch):
    (tmp_path / 'instance').mkdir()
    monkeypatch.setattr(scheduler, '__file__', str(tmp_path / 'utils' / 'scheduler.py'))
    monkeypatch.setattr(scheduler, '_lock_handle', None)
    script = (
        'from utils import scheduler; '
        f'scheduler.__file__={str(tmp_path / "utils" / "scheduler.py")!r}; '
        'print(bool(scheduler._acquire_lock()))'
    )
    try:
        assert scheduler._acquire_lock()
        assert scheduler._acquire_lock() is None
        assert subprocess.check_output([sys.executable, '-c', script], text=True).strip() == 'False'
    finally:
        if scheduler._lock_handle:
            scheduler._lock_handle.close()
            scheduler._lock_handle = None
    # Stale PID contents remain deliberately; kernel lock ownership is decisive.
    assert subprocess.check_output([sys.executable, '-c', script], text=True).strip() == 'True'
    assert subprocess.check_output([sys.executable, '-c', script], text=True).strip() == 'True'
