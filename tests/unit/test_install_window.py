import os

import pytest

from conftest import load_script

# Digests of vercel-labs/agent-desktop v1.4.0 release assets (GitHub asset digests and checksums.txt).
UPSTREAM = {
    "x86_64": "f602cc8c33374a99bdb03d9af3ebe1abc36b0216d18c6914cb780960139cf6f3",
    "aarch64": "40132c7eb6d9e4393137ba6a6700848c3114966cd75fea45618bbd72e0be898d",
}


@pytest.fixture
def installer():
    return load_script("integrations/install-window", "install_window")


def test_prune_keeps_active_release(installer, tmp_path):
    keep = tmp_path / "window-new"
    old = tmp_path / "window-old"
    other = tmp_path / "unrelated"
    for directory in (keep, old, other):
        directory.mkdir()
    (tmp_path / "window-link").symlink_to(keep)
    installer.prune(tmp_path, keep)
    assert keep.is_dir() and other.is_dir() and not old.exists()
    assert os.path.islink(tmp_path / "window-link")


def test_pinned_digests_match_upstream_release(installer):
    assert installer.CHECKSUM == UPSTREAM


def test_archive_name_per_arch(installer):
    assert installer.archive_name("x86_64") == "agent-desktop-v1.4.0-x86_64-unknown-linux-gnu.tar.gz"
    assert installer.archive_name("aarch64") == "agent-desktop-v1.4.0-aarch64-unknown-linux-gnu.tar.gz"


def test_machine_arch_normalises_and_rejects_unknown(installer):
    assert installer.machine_arch(lambda: "x86_64") == "x86_64"
    assert installer.machine_arch(lambda: "amd64") == "x86_64"
    assert installer.machine_arch(lambda: "arm64") == "aarch64"
    with pytest.raises(RuntimeError, match="riscv64"):
        installer.machine_arch(lambda: "riscv64")


def test_bundled_archive_used_only_for_matching_arch(installer, tmp_path):
    bundled = tmp_path / installer.archive_name("x86_64")
    bundled.write_bytes(b"")
    assert installer.local_archive(tmp_path, "x86_64") == bundled
    # arm64 machines download the pinned aarch64 archive instead of using the amd64 one.
    assert installer.local_archive(tmp_path, "aarch64") is None
    assert installer.local_archive(None, "x86_64") is None


def test_release_url_is_pinned_https(installer):
    url = installer.release_url("aarch64")
    assert url == ("https://github.com/vercel-labs/agent-desktop/releases/download/v1.4.0/"
                   "agent-desktop-v1.4.0-aarch64-unknown-linux-gnu.tar.gz")
