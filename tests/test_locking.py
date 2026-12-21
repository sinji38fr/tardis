import builtins
import fcntl

import pytest

from app import locking
from app.locking import open_lock_file


def test_open_lock_file_normal(tmp_path):
    path = tmp_path / 'initialize.lock'
    with open_lock_file(path) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert path.exists()


def _deny_first_open(monkeypatch, path):
    real_open = builtins.open
    denied = {'done': False}

    def fake_open(file, mode='r', *args, **kwargs):
        if str(file) == str(path) and 'a' in mode and not denied['done']:
            denied['done'] = True
            raise PermissionError(13, 'Permission denied', str(path))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(locking, 'open', fake_open, raising=False)
    return denied


def test_readonly_lock_owned_by_service_is_repaired(tmp_path, monkeypatch):
    path = tmp_path / 'initialize.lock'
    path.write_text('stale')
    path.chmod(0o444)
    _deny_first_open(monkeypatch, path)
    with open_lock_file(path) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert path.stat().st_mode & 0o200


def test_foreign_owned_stale_lock_is_replaced(tmp_path, monkeypatch):
    # Leftover created as root by an older image: not writable, chmod
    # refused, but the data directory is writable and nobody holds it.
    path = tmp_path / 'initialize.lock'
    path.write_text('created as root')
    _deny_first_open(monkeypatch, path)

    def refuse_chmod(*args, **kwargs):
        raise PermissionError(1, 'Operation not permitted', str(path))

    monkeypatch.setattr(locking.os, 'chmod', refuse_chmod)
    with open_lock_file(path) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert path.read_text() == ''


def test_held_lock_is_never_unlinked(tmp_path, monkeypatch):
    path = tmp_path / 'initialize.lock'
    path.write_text('active')
    holder = builtins.open(path, 'a+')
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        _deny_first_open(monkeypatch, path)
        monkeypatch.setattr(
            locking.os, 'chmod',
            lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
        with pytest.raises(RuntimeError, match='détenu par un autre processus'):
            open_lock_file(path)
        assert path.read_text() == 'active'
    finally:
        holder.close()


def test_unwritable_directory_gives_repair_command(tmp_path, monkeypatch):
    path = tmp_path / 'initialize.lock'
    path.write_text('stale')
    _deny_first_open(monkeypatch, path)
    monkeypatch.setattr(
        locking.os, 'chmod',
        lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
    monkeypatch.setattr(
        type(path), 'unlink',
        lambda self, **k: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(RuntimeError, match='chown initialize') as excinfo:
        open_lock_file(path)
    # Without DAC_OVERRIDE, cap_drop: [ALL] leaves root unable to read the
    # 0700 /secrets and /database-backups directories during the repair.
    assert '--cap-add CHOWN --cap-add DAC_OVERRIDE' in str(excinfo.value)


def test_root_with_service_owned_lock_gets_user_pin_hint(tmp_path, monkeypatch):
    # Published image once ran as UID 0 (test stage) while the volumes
    # belong to 10001: with cap_drop: [ALL] root cannot open, chmod or
    # unlink the lock. The error must name both repairs.
    monkeypatch.setattr(locking.os, 'getuid', lambda: 0)
    path = tmp_path / 'initialize.lock'
    path.write_text('owned by 10001')
    _deny_first_open(monkeypatch, path)
    monkeypatch.setattr(
        locking.os, 'chmod',
        lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
    monkeypatch.setattr(
        type(path), 'unlink',
        lambda self, **k: (_ for _ in ()).throw(PermissionError()))
    with pytest.raises(RuntimeError, match='UID 0') as excinfo:
        open_lock_file(path)
    assert 'user: "10001:10001"' in str(excinfo.value)
    assert '--cap-add CHOWN --cap-add DAC_OVERRIDE' in str(excinfo.value)


def test_service_user_with_root_owned_lock_replaces_it(tmp_path, monkeypatch):
    # Reverse leftover: lock created as root by the old image, initialize
    # now runs as 10001 in a writable data directory.
    monkeypatch.setattr(locking.os, 'getuid', lambda: 10001)
    path = tmp_path / 'initialize.lock'
    path.write_text('created as root')
    _deny_first_open(monkeypatch, path)
    monkeypatch.setattr(
        locking.os, 'chmod',
        lambda *a, **k: (_ for _ in ()).throw(PermissionError()))
    with open_lock_file(path) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert path.read_text() == ''
