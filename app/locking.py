"""Lock files that survive ownership leftovers from older images.

A lock file created by an older image running as root (or with read-only
permissions) must not block startup forever: the service user (10001) cannot
open it for writing, yet the data directory itself is writable. In that case
the stale file is replaced, but only after checking nobody holds the lock,
so the mutual exclusion the lock provides is never weakened. If even the
directory is not writable, startup fails with the exact repair command
instead of a bare PermissionError.
"""
import fcntl
import os
import stat


def _repair_hint(path):
    return (
        f'Verrou {path} inaccessible en écriture pour l’utilisateur du service '
        f'(UID {os.getuid()}). Réparer les droits des volumes sans supprimer '
        # cap_drop: [ALL] in compose also removes DAC_OVERRIDE, so a root
        # chown cannot even read the 0700 vault/backup directories without
        # adding it back explicitly.
        'de données : docker compose run --rm --user 0:0 --cap-add CHOWN '
        '--cap-add DAC_OVERRIDE '
        '--entrypoint chown initialize -R 10001:10001 '
        '/data /secrets /public-keys /database-backups. '
        'Vérifier aussi qu’aucun service ne force user: 0:0 : le '
        'compose fixe user: "10001:10001" sur initialize, web et worker.'
    )


def _ensure_directory_writable(directory):
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except PermissionError:
        raise RuntimeError(_repair_hint(directory)) from None
    if not os.access(directory, os.W_OK | os.X_OK):
        try:
            # Only works when we own the directory; harmless otherwise.
            os.chmod(directory, directory.stat().st_mode | stat.S_IRWXU)
        except OSError:
            pass


def _is_locked(path):
    """True when another process currently holds the flock on path."""
    try:
        probe = open(path, 'rb')
    except OSError:
        return False
    with probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(probe, fcntl.LOCK_UN)
        return False


def open_lock_file(path):
    """Open path for flocking, replacing a stale unwritable lock file."""
    _ensure_directory_writable(path.parent)
    try:
        return open(path, 'a+')
    except PermissionError:
        pass
    # Owned by us but read-only: restore write access in place.
    try:
        os.chmod(path, 0o600)
        return open(path, 'a+')
    except OSError:
        pass
    # Foreign-owned leftover (for example created as root by an older
    # image). Replace it only when nobody holds it: unlinking a held lock
    # would let two processes believe they own it.
    if _is_locked(path):
        raise RuntimeError(
            f'Verrou {path} détenu par un autre processus et inaccessible '
            'en écriture ; ne pas le supprimer pendant qu’il est actif.')
    try:
        path.unlink()
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    except OSError:
        raise RuntimeError(_repair_hint(path)) from None
    return os.fdopen(fd, 'a+')
