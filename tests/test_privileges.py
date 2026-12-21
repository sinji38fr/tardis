import pytest

from app import privileges
from app.privileges import drop_to_service_user


def test_non_root_is_left_alone(monkeypatch):
    monkeypatch.setattr(privileges.os, 'getuid', lambda: 10001)
    calls = []
    monkeypatch.setattr(privileges.os, 'setuid', calls.append)
    assert drop_to_service_user() is False
    assert calls == []


def test_root_drops_to_service_user_before_touching_volumes(monkeypatch):
    # Old published image (test stage, USER root) or user: 0:0 forced in
    # compose, with the default capabilities: initialize must become
    # UID/GID 10001 so the lock, database and vault it creates belong to
    # the service user, not to root.
    monkeypatch.setattr(privileges.os, 'getuid', lambda: 0)
    calls = []
    monkeypatch.setattr(privileges.os, 'setgroups',
                        lambda groups: calls.append(('setgroups', groups)))
    monkeypatch.setattr(privileges.os, 'setgid',
                        lambda gid: calls.append(('setgid', gid)))
    monkeypatch.setattr(privileges.os, 'setuid',
                        lambda uid: calls.append(('setuid', uid)))
    assert drop_to_service_user() is True
    assert calls == [('setgroups', []), ('setgid', 10001), ('setuid', 10001)]


def test_root_without_setuid_capability_fails_with_exact_fix(monkeypatch):
    # cap_drop: [ALL] also removes SETUID/SETGID and DAC_OVERRIDE: a root
    # initialize can neither drop nor write into the 10001 volumes. The
    # error must name the compose fix, not just the lock file.
    monkeypatch.setattr(privileges.os, 'getuid', lambda: 0)

    def refuse(*args, **kwargs):
        raise PermissionError(1, 'Operation not permitted')

    monkeypatch.setattr(privileges.os, 'setgroups', refuse)
    with pytest.raises(RuntimeError, match='10001:10001') as excinfo:
        drop_to_service_user()
    assert '--cap-add CHOWN --cap-add DAC_OVERRIDE' in str(excinfo.value)
