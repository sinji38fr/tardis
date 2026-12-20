import os
import shutil
import stat

from app.engines.rsnapshot import RsnapshotEngine
from app.storage import make_directories_writable, remove_tree


def read_only_tree(root):
    nested = root / 'folder-1' / 'home' / 'olivier' / 'Projets' / '.ai_raw'
    nested.mkdir(parents=True)
    payload = nested / 'claude_invalid_json.txt'
    payload.write_text('data')
    payload.chmod(0o444)
    for directory in [nested, *nested.parents]:
        if directory == root.parent:
            break
        directory.chmod(0o555)
    return payload


def test_make_directories_writable_unblocks_read_only_tree(tmp_path):
    tree = tmp_path / 'daily.1'
    payload = read_only_tree(tree)
    retained = tmp_path / 'retained.txt'
    os.link(payload, retained)
    try:
        make_directories_writable(tree)
        for current, directories, _ in os.walk(tree):
            assert os.stat(current).st_mode & stat.S_IRWXU == stat.S_IRWXU
        # Files are untouched: the hard-linked retained copy keeps its mode.
        assert stat.S_IMODE(retained.stat().st_mode) == 0o444
        shutil.rmtree(tree)
        assert retained.read_text() == 'data'
    finally:
        retained.chmod(0o644)


def test_remove_tree_handles_zero_permission_directories(tmp_path):
    tree = tmp_path / 'stuck'
    payload = read_only_tree(tree)
    payload.parent.chmod(0o000)
    try:
        remove_tree(tree)
    finally:
        if tree.exists():
            for current, _, _ in os.walk(tree):
                os.chmod(current, 0o755)
    assert not tree.exists()


class FakeContext:
    def __init__(self, work_dir):
        self.work_dir = work_dir
        self.ssh_options = []
        self.configuration = {
            'login': 'root', 'server': {'host': '192.0.2.1'}, 'revision': 1,
            'excludes': [], 'folders': ['/home/olivier/Projets'],
        }
        self.commands = []

    def checkpoint(self):
        pass

    def run(self, command):
        self.commands.append(command)
        if command[-1] == 'daily':
            oldest = self.work_dir / 'revision-1' / 'cache' / 'daily.1'
            # The engine must have made every directory owner-writable before
            # rsnapshot runs rm -rf on this tree (the 2026-12-20 failure).
            for current, _, _ in os.walk(oldest):
                assert os.stat(current).st_mode & stat.S_IWUSR, current
            shutil.rmtree(oldest)


def test_capture_makes_oldest_tree_writable_before_rotation(tmp_path):
    work = tmp_path / 'work'
    cache = work / 'revision-1' / 'cache'
    read_only_tree(cache / 'daily.1')
    complete = cache / 'daily.0' / 'folder-0'
    complete.mkdir(parents=True)
    (complete / 'file.txt').write_text('new version')
    context = FakeContext(work)
    destination = tmp_path / 'published'
    try:
        RsnapshotEngine().capture(context, destination)
    finally:
        for current, _, _ in os.walk(tmp_path):
            os.chmod(current, 0o755)
    assert [command[-1] for command in context.commands if 'rsnapshot' in command[0]] == [
        'configtest', 'sync', 'daily']
    assert not (cache / 'daily.1').exists()
    assert (destination / 'folder-0' / 'file.txt').read_text() == 'new version'
