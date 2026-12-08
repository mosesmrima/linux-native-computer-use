import hashlib
import io
import shlex

import pytest

from desktop_control import compositor_assets as ca
from desktop_control import compositor_command as cc


def digest(data):
    return hashlib.sha256(data).hexdigest()


def build(**overrides):
    entry = {"id": "debian-13-gnome-amd64", "desktop": "gnome", "distro": "debian", "release": "13",
             "arch": "amd64", "format": "deb", "tag": "compositor-v1", "asset": "gnome.1.deb",
             "sha256": digest(b"gnome"), "file": "gnome~1.deb", "requires": {"gnome-shell": "48.7"},
             "sources": [{"asset": "m.dsc", "sha256": digest(b"dsc")}], "status": "qualified"}
    entry.update(overrides)
    return entry


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


def context(tmp_path, builds=None, versions=None, euid=1000, host=("debian", "13", "amd64")):
    files = {"gnome.1.deb": b"gnome", "m.dsc": b"dsc", "kde.deb": b"kde", "kde.rpm": b"kde"}
    said, ran = [], []
    manifest = ca.parse_manifest({"schema": 1, "repository": "o/r", "builds": builds or [build()]})
    ctx = cc.Context(
        manifest=manifest, host=ca.Host(*host),
        version_of=(versions if versions is not None else {"gnome-shell": "48.7"}).get,
        cache=lambda: tmp_path, opener=lambda url, timeout: Response(files[url.rsplit("/", 1)[1]], url),
        run=ran.append, euid=lambda: euid, say=said.append)
    return ctx, said, ran


def test_list_reports_machine_and_builds(tmp_path):
    ctx, said, _ = context(tmp_path)
    assert cc.main("list", None, tmp_path, ctx=ctx) == 0
    text = "\n".join(said)
    assert "debian 13 amd64" in text and "debian-13-gnome-amd64" in text and "ready" in text


def test_download_with_sources(tmp_path):
    ctx, said, _ = context(tmp_path)
    cc.main("download", None, tmp_path, sources=True, ctx=ctx)
    assert (tmp_path / "compositor-v1/gnome~1.deb").read_bytes() == b"gnome"
    assert (tmp_path / "compositor-v1/m.dsc").read_bytes() == b"dsc"
    assert any("gnome~1.deb" in line for line in said)


def test_install_as_user_prints_sudo_and_runs_nothing(tmp_path):
    ctx, said, ran = context(tmp_path)
    cc.main("install", "gnome", tmp_path, ctx=ctx)
    assert ran == []
    text = "\n".join(said)
    assert "sudo apt-get install " + shlex.quote(f"{tmp_path}/compositor-v1/gnome~1.deb") in text
    assert "codex-window-session-gnome enable" in text


def test_install_as_root_runs_apt(tmp_path):
    ctx, _, ran = context(tmp_path, euid=0)
    cc.main("install", None, tmp_path, ctx=ctx)
    assert ran == [["apt-get", "install", str(tmp_path / "compositor-v1/gnome~1.deb")]]


def test_install_refuses_mismatched_compositor_before_download(tmp_path):
    ctx, _, ran = context(tmp_path, versions={"gnome-shell": "48.6"})
    with pytest.raises(ca.CompositorAssetError, match="48.6"):
        cc.main("install", "gnome", tmp_path, ctx=ctx)
    assert ran == [] and not (tmp_path / "compositor-v1").exists()


def test_install_rpm_uses_dnf_and_warns_experimental(tmp_path):
    rpm = build(id="fedora-42-kde-amd64", desktop="kde", distro="fedora", release="42", format="rpm",
                asset="kde.rpm", sha256=digest(b"kde"), file="kde.rpm", requires={}, status="experimental")
    ctx, said, ran = context(tmp_path, builds=[rpm], host=("fedora", "42", "amd64"), euid=0)
    cc.main("install", None, tmp_path, ctx=ctx)
    assert ran == [["dnf", "install", str(tmp_path / "compositor-v1/kde.rpm")]]
    assert any("experimental" in line for line in said)


def test_install_no_build_for_arm64(tmp_path):
    ctx, _, _ = context(tmp_path, host=("debian", "13", "arm64"))
    with pytest.raises(ca.CompositorAssetError, match="Agent commands still work"):
        cc.main("install", None, tmp_path, ctx=ctx)


def test_gnome_preview_package(tmp_path):
    ctx, _, _ = context(tmp_path)
    assert cc.gnome_preview_package(ctx) == tmp_path / "compositor-v1/gnome~1.deb"
    ctx, _, _ = context(tmp_path, versions={})
    with pytest.raises(ca.CompositorAssetError, match="needs exactly"):
        cc.gnome_preview_package(ctx)


def test_load_context_uses_host_package_manager(tmp_path, monkeypatch, root):
    monkeypatch.setattr(ca, "detect_host", lambda: ca.Host("fedora", "42", "amd64"))
    ctx = cc.load_context(root / "integrations/release/compositor-manifest.json")
    assert ctx.host.distro == "fedora" and callable(ctx.version_of)
