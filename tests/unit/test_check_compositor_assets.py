import hashlib
import io
import json

import pytest

from conftest import load_script


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def gate():
    return load_script("integrations/release/check-compositor-assets", "check_compositor_assets")


def build(**overrides):
    entry = {"id": "debian-13-gnome-amd64", "desktop": "gnome", "distro": "debian", "release": "13",
             "arch": "amd64", "format": "deb", "tag": "compositor-v1", "asset": "g.1.deb", "file": "g~1.deb",
             "sha256": digest(b"gnome"), "requires": {"gnome-shell": "48.7"},
             "sources": [{"asset": "m.dsc", "sha256": digest(b"dsc")}], "status": "qualified"}
    entry.update(overrides)
    return entry


def manifest_file(tmp_path, *builds):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"schema": 1, "repository": "o/r", "builds": list(builds) or [build()]}))
    return path


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


def opener_for(files, calls):
    def opener(url, timeout):
        calls.append(url)
        return Response(files[url.rsplit("/", 1)[1]], url)
    return opener


def test_gate_downloads_and_verifies_every_package_and_source(gate, tmp_path):
    calls = []
    files = {"g.1.deb": b"gnome", "m.dsc": b"dsc"}
    verified = gate.check(manifest_file(tmp_path), tmp_path / "cache", opener_for(files, calls))
    assert sorted(p.name for p in verified) == ["g~1.deb", "m.dsc"]
    assert calls == ["https://github.com/o/r/releases/download/compositor-v1/g.1.deb",
                     "https://github.com/o/r/releases/download/compositor-v1/m.dsc"]


def test_gate_refuses_tampered_asset(gate, tmp_path):
    files = {"g.1.deb": b"evil", "m.dsc": b"dsc"}
    with pytest.raises(gate.ca.CompositorAssetError, match="SHA-256 mismatch"):
        gate.check(manifest_file(tmp_path), tmp_path / "cache", opener_for(files, []))


def test_gate_refuses_pending_tag(gate, tmp_path):
    with pytest.raises(gate.ca.CompositorAssetError, match="compositor-vPENDING"):
        gate.check(manifest_file(tmp_path, build(tag="compositor-vPENDING")), tmp_path / "cache",
                   opener_for({}, []))


def test_gate_refuses_build_without_sources(gate, tmp_path):
    with pytest.raises(gate.ca.CompositorAssetError, match="sources"):
        gate.check(manifest_file(tmp_path, build(sources=[])), tmp_path / "cache", opener_for({}, []))
