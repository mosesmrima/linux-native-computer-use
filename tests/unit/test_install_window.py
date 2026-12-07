import os

from conftest import load_script


def test_prune_keeps_active_release(tmp_path):
    installer = load_script("integrations/install-window", "install_window")
    keep = tmp_path / "window-new"
    old = tmp_path / "window-old"
    other = tmp_path / "unrelated"
    for directory in (keep, old, other):
        directory.mkdir()
    (tmp_path / "window-link").symlink_to(keep)
    installer.prune(tmp_path, keep)
    assert keep.is_dir() and other.is_dir() and not old.exists()
    assert os.path.islink(tmp_path / "window-link")
