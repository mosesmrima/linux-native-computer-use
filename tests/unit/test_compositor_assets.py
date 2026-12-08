import copy
import hashlib
import io
import json
import stat

import pytest

from desktop_control import compositor_assets as ca

MANIFEST = "integrations/release/compositor-manifest.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def entry(**overrides):
    build = {
        "id": "debian-13-gnome-amd64", "desktop": "gnome", "distro": "debian", "release": "13",
        "arch": "amd64", "format": "deb", "tag": "compositor-v1", "asset": "pkg-gnome.deb",
        "sha256": digest(b"gnome"), "requires": {"gnome-shell": "48.7"},
        "sources": [{"asset": "src.1.dsc", "sha256": digest(b"dsc"), "file": "src+1.dsc"}],
        "status": "qualified",
    }
    build.update(overrides)
    return build


def document(*builds):
    return {"schema": 1, "repository": "owner/repo", "builds": list(builds) or [entry()]}


class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self.url = url

    def geturl(self):
        return self.url


class Opener:
    def __init__(self, files):
        self.files = files
        self.calls = []

    def __call__(self, url, timeout):
        self.calls.append(url)
        return Response(self.files[url.rsplit("/", 1)[1]], url)


HOST = ca.Host("debian", "13", "amd64")


# -- manifest ---------------------------------------------------------------------------------------

def test_seeded_manifest_matches_release_digests(root):
    manifest = ca.load_manifest(root / MANIFEST)
    assert manifest.repository == "mosesmrima/linux-native-computer-use"
    assert {b.id for b in manifest.builds} == {"debian-13-gnome-amd64", "debian-13-kde-amd64"}
    pinned = {}
    for name in ("native-packages.sha256", "debian-sources.sha256"):
        for line in (root / "integrations/release" / name).read_text().splitlines():
            value, file = line.split()
            pinned[file] = value
    for build in manifest.builds:
        assert build.status == "qualified" and build.tag == "compositor-v1" and build.format == "deb"
        assert pinned[build.package.file] == build.package.sha256
        debian = [s for s in build.sources if s.file in pinned]
        assert {s.file for s in debian} == {f for f in pinned if f.startswith(("mutter_", "kwin_"))
                                           and f.startswith("mutter_" if build.desktop == "gnome" else "kwin_")}
        assert all(pinned[s.file] == s.sha256 for s in debian)
    gnome = manifest.build("debian-13-gnome-amd64")
    assert dict(gnome.requires) == {"gnome-shell": "48.7-0+deb13u2", "libmutter-16-0": "48.7-0+deb13u1"}
    kde = manifest.build("debian-13-kde-amd64")
    assert dict(kde.requires) == {"kwin-wayland": "4:6.3.6-1+deb13u1", "libkwin6": "4:6.3.6-1+deb13u1"}


def test_asset_names_are_github_safe_but_files_keep_debian_names(root):
    gnome = ca.load_manifest(root / MANIFEST).build("debian-13-gnome-amd64")
    assert gnome.package.name == "native-window-control-gnome_0.1.experimental2_amd64.deb"
    assert gnome.package.file == "native-window-control-gnome_0.1~experimental2_amd64.deb"
    assert ca.github_asset_name("mutter_48.7-0+deb13u1.dsc") == "mutter_48.7-0.deb13u1.dsc"


def test_parse_defaults_file_to_asset_name():
    build = ca.parse_manifest(document(entry(sources=[]))).builds[0]
    assert build.package.file == "pkg-gnome.deb" and build.sources == ()


@pytest.mark.parametrize("change", [
    {"schema": 2},
    {"repository": "https://evil.example/x"},
    {"repository": "../x"},
    {"builds": "nope"},
])
def test_manifest_rejects_bad_top_level(change):
    with pytest.raises(ca.CompositorAssetError):
        ca.parse_manifest({**document(), **change})


@pytest.mark.parametrize("change", [
    {"sha256": "abc"},
    {"sha256": "A" * 64},
    {"asset": "pkg~1.deb"},
    {"asset": "../pkg.deb"},
    {"asset": ".hidden"},
    {"file": "../../etc/passwd"},
    {"file": "a/b.deb"},
    {"tag": "v1"},
    {"tag": "compositor-v0"},
    {"status": "stable"},
    {"desktop": "xfce"},
    {"arch": "x86_64"},
    {"format": "zip"},
    {"distro": "arch"},
    {"requires": ["gnome-shell"]},
    {"requires": {"gnome-shell": 48}},
    {"sources": [{"asset": "x.dsc", "sha256": "0"}]},
    {"id": ""},
])
def test_manifest_rejects_bad_build(change):
    with pytest.raises(ca.CompositorAssetError):
        ca.parse_manifest(document(entry(**change)))


def test_manifest_rejects_missing_field():
    build = entry()
    del build["sha256"]
    with pytest.raises(ca.CompositorAssetError, match="sha256"):
        ca.parse_manifest(document(build))


def test_manifest_rejects_duplicate_ids():
    with pytest.raises(ca.CompositorAssetError, match="duplicate"):
        ca.parse_manifest(document(entry(), entry()))


def test_pending_tag_accepted_for_fragments():
    assert ca.parse_manifest(document(entry(tag="compositor-vPENDING"))).builds[0].tag == "compositor-vPENDING"


def test_load_manifest_reports_invalid_json(tmp_path):
    path = tmp_path / "m.json"
    path.write_text("{")
    with pytest.raises(ca.CompositorAssetError, match="m.json"):
        ca.load_manifest(path)


# -- host detection ---------------------------------------------------------------------------------

@pytest.mark.parametrize(("machine", "expected"), [("x86_64", "amd64"), ("aarch64", "arm64"),
                                                   ("amd64", "amd64"), ("arm64", "arm64"), ("riscv64", None)])
def test_debian_arch(machine, expected):
    assert ca.debian_arch(machine) == expected


def test_detect_host_prefers_dpkg(tmp_path):
    release = tmp_path / "os-release"
    release.write_text('ID=debian\nVERSION_ID="13"\n')
    host = ca.detect_host(release, dpkg_arch=lambda: "arm64", machine=lambda: "x86_64")
    assert host == ca.Host("debian", "13", "arm64")


def test_detect_host_falls_back_to_uname(tmp_path):
    release = tmp_path / "os-release"
    release.write_text("ID=fedora\nVERSION_ID=42\n")
    host = ca.detect_host(release, dpkg_arch=lambda: None, machine=lambda: "aarch64")
    assert host == ca.Host("fedora", "42", "arm64")


def test_detect_host_unknown(tmp_path):
    host = ca.detect_host(tmp_path / "missing", dpkg_arch=lambda: None, machine=lambda: "mips")
    assert host == ca.Host("", "", "mips")


# -- selection --------------------------------------------------------------------------------------

def two_desktops():
    kde = entry(id="debian-13-kde-amd64", desktop="kde", asset="pkg-kde.deb", requires={"kwin-wayland": "6.3.6"})
    arm = entry(id="debian-13-gnome-arm64", arch="arm64", asset="pkg-arm.deb")
    return ca.parse_manifest(document(entry(), kde, arm))


def test_select_builds_filters_host_and_desktop():
    manifest = two_desktops()
    assert [b.id for b in ca.select_builds(manifest, HOST)] == ["debian-13-gnome-amd64", "debian-13-kde-amd64"]
    assert [b.id for b in ca.select_builds(manifest, HOST, "kde")] == ["debian-13-kde-amd64"]
    assert [b.id for b in ca.select_builds(manifest, ca.Host("debian", "13", "arm64"))] == ["debian-13-gnome-arm64"]
    assert ca.select_builds(manifest, ca.Host("ubuntu", "25.04", "amd64")) == []


def test_unmet_requirements():
    build = two_desktops().build("debian-13-gnome-amd64")
    assert ca.unmet_requirements(build, {"gnome-shell": "48.7"}.get) == []
    assert ca.unmet_requirements(build, {}.get) == [("gnome-shell", "48.7", None)]
    assert ca.unmet_requirements(build, {"gnome-shell": "48.6"}.get) == [("gnome-shell", "48.7", "48.6")]


def test_choose_build_by_installed_compositor():
    manifest = two_desktops()
    chosen = ca.choose_build(manifest, HOST, None, {"kwin-wayland": "6.3.6"}.get)
    assert chosen.id == "debian-13-kde-amd64"
    assert ca.choose_build(manifest, HOST, "gnome", {}.get).id == "debian-13-gnome-amd64"


def test_choose_build_ambiguous_or_missing():
    manifest = two_desktops()
    with pytest.raises(ca.CompositorAssetError, match="--desktop"):
        ca.choose_build(manifest, HOST, None, {}.get)
    with pytest.raises(ca.CompositorAssetError, match="No compositor build"):
        ca.choose_build(manifest, ca.Host("ubuntu", "25.04", "amd64"), None, {}.get)


# -- downloads --------------------------------------------------------------------------------------

def test_asset_url_is_https_and_quoted():
    url = ca.asset_url("owner/repo", "compositor-v1", "a b.deb")
    assert url == "https://github.com/owner/repo/releases/download/compositor-v1/a%20b.deb"


def test_cache_dir_is_private(tmp_path):
    path = ca.cache_dir({"XDG_CACHE_HOME": str(tmp_path / "cache")})
    assert path == tmp_path / "cache/native-linux-computer-use/compositor"
    assert stat.S_IMODE(path.stat().st_mode) == 0o700
    path.chmod(0o755)
    assert stat.S_IMODE(ca.cache_dir({"XDG_CACHE_HOME": str(tmp_path / "cache")}).stat().st_mode) == 0o700


def test_cache_dir_uses_home_and_rejects_symlink(tmp_path):
    assert ca.cache_dir({"HOME": str(tmp_path)}) == tmp_path / ".cache/native-linux-computer-use/compositor"
    target = tmp_path / "x" / "native-linux-computer-use"
    target.mkdir(parents=True)
    (tmp_path / "x" / "native-linux-computer-use" / "compositor").symlink_to(tmp_path)
    with pytest.raises(ca.CompositorAssetError, match="symlink"):
        ca.cache_dir({"XDG_CACHE_HOME": str(tmp_path / "x")})


def test_download_verifies_and_reuses(tmp_path):
    opener = Opener({"f.deb": b"data"})
    url = "https://github.com/o/r/releases/download/t/f.deb"
    path = ca.download(url, tmp_path / "f.deb", digest(b"data"), opener=opener)
    assert path.read_bytes() == b"data" and stat.S_IMODE(path.stat().st_mode) == 0o600
    ca.download(url, tmp_path / "f.deb", digest(b"data"), opener=opener)
    assert len(opener.calls) == 1


def test_download_replaces_corrupt_cache(tmp_path):
    (tmp_path / "f.deb").write_bytes(b"tampered")
    ca.download("https://h/f.deb", tmp_path / "f.deb", digest(b"data"), opener=Opener({"f.deb": b"data"}))
    assert (tmp_path / "f.deb").read_bytes() == b"data"


def test_download_digest_mismatch_leaves_nothing(tmp_path):
    with pytest.raises(ca.CompositorAssetError, match="SHA-256"):
        ca.download("https://h/f.deb", tmp_path / "f.deb", digest(b"other"), opener=Opener({"f.deb": b"data"}))
    assert list(tmp_path.iterdir()) == []


def test_download_refuses_plain_http(tmp_path):
    with pytest.raises(ca.CompositorAssetError, match="HTTPS"):
        ca.download("http://h/f.deb", tmp_path / "f.deb", digest(b"x"), opener=Opener({"f.deb": b"x"}))


def test_download_refuses_redirect_to_http(tmp_path):
    def opener(url, timeout):
        return Response(b"x", "http://mirror/f.deb")

    with pytest.raises(ca.CompositorAssetError, match="HTTPS"):
        ca.download("https://h/f.deb", tmp_path / "f.deb", digest(b"x"), opener=opener)
    assert list(tmp_path.iterdir()) == []


def test_download_size_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "MAX_ASSET_BYTES", 3)
    with pytest.raises(ca.CompositorAssetError, match="larger"):
        ca.download("https://h/f.deb", tmp_path / "f.deb", digest(b"data"), opener=Opener({"f.deb": b"data"}))
    assert list(tmp_path.iterdir()) == []


def test_https_only_redirects():
    handler = ca.HttpsOnlyRedirects()
    with pytest.raises(ca.CompositorAssetError):
        handler.redirect_request(None, None, 302, "Found", {}, "http://evil/x")


def test_fetch_build_with_sources(tmp_path):
    build = ca.parse_manifest(document()).builds[0]
    opener = Opener({"pkg-gnome.deb": b"gnome", "src.1.dsc": b"dsc"})
    fetched = ca.fetch_build(build, "owner/repo", tmp_path, include_sources=True, opener=opener)
    assert fetched.package == tmp_path / "compositor-v1" / "pkg-gnome.deb"
    assert fetched.sources == (tmp_path / "compositor-v1" / "src+1.dsc",)
    assert opener.calls[0] == "https://github.com/owner/repo/releases/download/compositor-v1/pkg-gnome.deb"
    assert stat.S_IMODE((tmp_path / "compositor-v1").stat().st_mode) == 0o700
    only = ca.fetch_build(build, "owner/repo", tmp_path, opener=Opener({}))
    assert only.sources == ()


def test_fetch_build_refuses_pending_tag(tmp_path):
    build = ca.parse_manifest(document(entry(tag="compositor-vPENDING"))).builds[0]
    with pytest.raises(ca.CompositorAssetError, match="not published"):
        ca.fetch_build(build, "owner/repo", tmp_path, opener=Opener({}))


def test_manifest_is_immutable():
    manifest = ca.parse_manifest(document())
    with pytest.raises(AttributeError):
        manifest.builds[0].tag = "x"  # type: ignore[misc]
    original = document()
    snapshot = copy.deepcopy(original)
    ca.parse_manifest(original)
    assert original == snapshot


def test_describe_lists_status_and_match():
    manifest = two_desktops()
    lines = ca.describe(manifest, HOST, {"gnome-shell": "48.7"}.get)
    assert any("debian-13-gnome-amd64" in line and "qualified" in line and "ready" in line for line in lines)
    assert any("debian-13-gnome-arm64" in line and "other machine" in line for line in lines)
    assert any("debian-13-kde-amd64" in line and "kwin-wayland" in line for line in lines)


def test_find_manifest(tmp_path):
    kit = tmp_path / "kit"
    (kit / "project/desktop_control").mkdir(parents=True)
    (kit / "compositor-manifest.json").write_text(json.dumps(document()))
    assert ca.find_manifest(kit / "project/desktop_control") == kit / "compositor-manifest.json"


def test_download_network_error_is_explained(tmp_path):
    def opener(url, timeout):
        raise OSError("HTTP Error 404: Not Found")

    with pytest.raises(ca.CompositorAssetError, match="404.*published"):
        ca.download("https://h/f.deb", tmp_path / "f.deb", digest(b"x"), opener=opener)
    assert list(tmp_path.iterdir()) == []


# -- review fixes -----------------------------------------------------------------------------------

@pytest.mark.parametrize("asset, file", [
    ("other.deb", "pkg~1.deb"),
    ("pkg-1.deb", "pkg~1.deb"),
])
def test_manifest_rejects_asset_that_is_not_the_github_name_of_file(asset, file):
    with pytest.raises(ca.CompositorAssetError, match="GitHub"):
        ca.parse_manifest(document(entry(asset=asset, file=file)))
    source = {"asset": asset, "sha256": digest(b"x"), "file": file}
    with pytest.raises(ca.CompositorAssetError, match="GitHub"):
        ca.parse_manifest(document(entry(sources=[source])))


def test_manifest_accepts_github_name_of_file():
    build = ca.parse_manifest(document(entry(asset="pkg.1.deb", file="pkg~1.deb"))).builds[0]
    assert (build.package.name, build.package.file) == ("pkg.1.deb", "pkg~1.deb")
