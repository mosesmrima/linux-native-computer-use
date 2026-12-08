import hashlib
import io
import json
import tarfile

import pytest

from conftest import load_script


def digest(data):
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def release():
    return load_script("integrations/release/compositor-release", "compositor_release")


@pytest.fixture
def sbom():
    return load_script("integrations/release/sbom.py", "release_sbom_test")


def manifest_file(tmp_path, builds):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"schema": 1, "repository": "owner/repo", "builds": builds}))
    return path


def rpm_build(**overrides):
    build = {"id": "fedora-42-kde-amd64", "desktop": "kde", "distro": "fedora", "release": "42",
             "arch": "amd64", "format": "rpm", "tag": "compositor-v2", "asset": "kwin-x86_64.rpm",
             "sha256": digest(b"rpm"), "requires": {"kwin": "6.3.6"},
             "sources": [{"asset": "kwin.1.src.rpm", "sha256": digest(b"srpm"), "file": "kwin+1.src.rpm"}],
             "status": "experimental"}
    build.update(overrides)
    return build


def inputs(tmp_path):
    packages, sources = tmp_path / "pkgs", tmp_path / "src"
    packages.mkdir()
    sources.mkdir()
    (packages / "kwin-x86_64.rpm").write_bytes(b"rpm")
    (sources / "kwin+1.src.rpm").write_bytes(b"srpm")
    return packages, sources


def test_assemble_writes_assets_sums_and_sbom(release, tmp_path):
    packages, sources = inputs(tmp_path)
    out = tmp_path / "out"
    files = release.assemble(manifest_file(tmp_path, [rpm_build()]), "compositor-v2", packages, sources, out)
    assert [p.name for p in files] == ["SHA256SUMS", "bom.cdx.json", "kwin-x86_64.rpm", "kwin.1.src.rpm"]
    sums = (out / "SHA256SUMS").read_text().splitlines()
    assert f"{digest(b'srpm')}  kwin.1.src.rpm" in sums and len(sums) == 3
    bom = json.loads((out / "bom.cdx.json").read_text())
    assert bom["metadata"]["component"]["version"] == "compositor-v2"
    assert {c["bom-ref"] for c in bom["components"]} == {"kwin-x86_64.rpm", "kwin.1.src.rpm"}
    assert bom["dependencies"][0]["dependsOn"] == ["kwin-x86_64.rpm", "kwin.1.src.rpm"]


def test_assemble_rejects_tampered_input(release, tmp_path):
    packages, sources = inputs(tmp_path)
    (sources / "kwin+1.src.rpm").write_bytes(b"evil")
    with pytest.raises(SystemExit, match="Digest mismatch"):
        release.assemble(manifest_file(tmp_path, [rpm_build()]), "compositor-v2", packages, sources, tmp_path / "o")


def test_assemble_requires_sources(release, tmp_path):
    packages, sources = inputs(tmp_path)
    with pytest.raises(SystemExit, match="corresponding sources"):
        release.assemble(manifest_file(tmp_path, [rpm_build(sources=[])]), "compositor-v2", packages, sources,
                         tmp_path / "o")


def test_assemble_unknown_tag_and_missing_file(release, tmp_path):
    packages, sources = inputs(tmp_path)
    path = manifest_file(tmp_path, [rpm_build()])
    with pytest.raises(SystemExit, match="No builds"):
        release.assemble(path, "compositor-v9", packages, sources, tmp_path / "o")
    (packages / "kwin-x86_64.rpm").unlink()
    with pytest.raises(SystemExit, match="Missing input"):
        release.assemble(path, "compositor-v2", packages, sources, tmp_path / "o")


def test_gh_command_and_notes(release, tmp_path, root):
    out = tmp_path / "compositor-v1"
    out.mkdir()
    (out / "a.deb").write_bytes(b"")
    command = release.gh_command("owner/repo", "compositor-v1", out, tmp_path / "notes.md")
    assert command.startswith("gh release create compositor-v1 --repo owner/repo --target main ")
    assert command.endswith(str(out / "a.deb"))
    from desktop_control.compositor_assets import load_manifest

    text = release.notes(load_manifest(root / "integrations/release/compositor-manifest.json"), "compositor-v1")
    assert "debian-13-gnome-amd64" in text and "Corresponding sources" in text


def test_seeded_manifest_includes_project_sources(root):
    manifest = json.loads((root / "integrations/release/compositor-manifest.json").read_text())
    for build in manifest["builds"]:
        assert any(s["asset"].startswith("native-window-control-project-source_") for s in build["sources"])


def test_npm_sbom_lists_only_shipped_vendor(sbom, tmp_path):
    vendor = tmp_path / "vendor"
    vendor.mkdir()
    archive = vendor / "agent-desktop-v1.4.0-x86_64-unknown-linux-gnu.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("agent-desktop")
        info.size = 2
        tar.addfile(info, io.BytesIO(b"hi"))
    bom = sbom.inventory(tmp_path)
    assert [c["name"] for c in bom["components"]] == ["agent-desktop"]
    assert bom["components"][0]["components"][0]["hashes"][0]["content"] == digest(b"hi")


def test_repo_bom_has_no_compositor_packages(root):
    bom = json.loads((root / "bom.cdx.json").read_text())
    names = [c["bom-ref"] for c in bom["components"]]
    assert names == ["agent-desktop-v1.4.0-x86_64-unknown-linux-gnu.tar.gz"]


def test_compositor_sbom_names_every_build_a_shared_source_serves(sbom, tmp_path):
    shared = {"asset": "project.tar", "sha256": digest(b"tar")}
    gnome = rpm_build(id="fedora-42-gnome-amd64", desktop="gnome", asset="g.rpm", sources=[shared])
    kde = rpm_build(asset="k.rpm", sources=[shared])
    for name, data in (("g.rpm", b"g"), ("k.rpm", b"k"), ("project.tar", b"tar")):
        (tmp_path / name).write_bytes(data)
    bom = sbom.compositor_inventory(tmp_path, {"builds": [gnome, kde]}, "compositor-v2")
    source, = [c for c in bom["components"] if c["bom-ref"] == "project.tar"]
    assert source["properties"] == [{"name": "native-window-control:corresponding-source-for",
                                     "value": "fedora-42-gnome-amd64, fedora-42-kde-amd64"}]
