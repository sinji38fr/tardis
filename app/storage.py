import os
import shutil
import stat


def measure_storage(root):
    """Allocated blocks counted once per (device,inode), across cache and versions."""
    seen, allocated, logical, files = set(), 0, 0, 0
    pending = [root]
    while pending:
        path = pending.pop()
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        identity = (info.st_dev, info.st_ino)
        if identity not in seen:
            seen.add(identity)
            allocated += getattr(info, 'st_blocks', 0) * 512
        if stat.S_ISREG(info.st_mode):
            logical += info.st_size; files += 1
        elif stat.S_ISDIR(info.st_mode):
            try:
                pending.extend(path.iterdir())
            except FileNotFoundError:
                pass
    usage = shutil.disk_usage(root)
    return {'allocated_bytes': allocated, 'logical_bytes': logical, 'file_entries': files,
            'unique_inodes': len(seen), 'filesystem_total_bytes': usage.total,
            'filesystem_used_bytes': usage.used, 'filesystem_free_bytes': usage.free,
            'filesystem_used_percent': round(usage.used / usage.total * 100, 1)}


def make_directories_writable(path):
    """Give the owner rwx on every directory below path, files untouched.

    rsync -a preserves source permissions, so a backed-up read-only directory
    (0555, or even 0000) lands in the cache without owner write. Deleting a
    file needs write+execute on its parent directory, so rm -rf of such a
    tree fails with Permission denied even though the files themselves are
    removable. Only directories are adjusted: chmod on a hard-linked FILE
    would also modify another retained version, while directory trees are
    never hard-linked. Symlinks are never followed.
    """
    if path.is_symlink() or not path.is_dir():
        return
    pending = [path]
    while pending:
        current = pending.pop()
        # chmod before listing so a 0000 directory can still be descended.
        os.chmod(current, current.lstat().st_mode | stat.S_IRWXU)
        for entry in current.iterdir():
            if entry.is_dir() and not entry.is_symlink():
                pending.append(entry)


def remove_tree(path):
    if path.is_symlink():
        raise ValueError('Refus de supprimer un cache qui est un lien symbolique.')
    make_directories_writable(path)
    shutil.rmtree(path)
