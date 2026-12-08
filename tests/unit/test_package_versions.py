import subprocess

import pytest

from desktop_control import compositor_assets as ca
from desktop_control import package_versions as pv


class Runner:
    def __init__(self, outputs):
        self.outputs = outputs
        self.calls = []

    def __call__(self, command, **_kwargs):
        self.calls.append(command)
        result = self.outputs.get(command[-1])
        if result is None:
            raise subprocess.CalledProcessError(1, command)
        return result


def test_dpkg_prefers_arch_qualified_query():
    run = Runner({"libmutter-16-0:amd64": "installed 48.7-0+deb13u1"})
    assert pv.dpkg_version("libmutter-16-0", "amd64", run) == "48.7-0+deb13u1"
    assert run.calls[0][-1] == "libmutter-16-0:amd64"


def test_dpkg_falls_back_to_unqualified_for_arch_all():
    run = Runner({"foo": "installed 1.0"})
    assert pv.dpkg_version("foo", "amd64", run) == "1.0"


def test_dpkg_not_installed_or_multiarch_garbage():
    assert pv.dpkg_version("foo", "amd64", Runner({"foo": "config-files 1.0"})) is None
    assert pv.dpkg_version("foo", "amd64", Runner({})) is None
    # Two installed arches of a Multi-Arch: same package concatenate: never a match.
    garbage = Runner({"foo": "installed 1.0installed 1.0"})
    assert pv.dpkg_version("foo", "amd64", garbage) != "1.0"


def test_rpm_version_formats_epoch_only_when_set():
    assert pv.rpm_version("kwin", Runner({"kwin": "6.3.6-1.fc42"})) == "6.3.6-1.fc42"
    assert pv.rpm_version("kwin", Runner({"kwin": "1:6.3.6-1.fc42"})) == "1:6.3.6-1.fc42"
    assert pv.rpm_version("kwin", Runner({})) is None
    multiple = Runner({"kwin": "6.3.6-1.fc42\n6.3.6-1.fc42"})
    assert pv.rpm_version("kwin", multiple) is None


def test_missing_tool_is_not_installed():
    def run(command, **_kwargs):
        raise FileNotFoundError(command[0])
    assert pv.dpkg_version("foo", "amd64", run) is None
    assert pv.rpm_version("foo", run) is None


@pytest.mark.parametrize("distro, tool", [("debian", "dpkg-query"), ("ubuntu", "dpkg-query"),
                                          ("fedora", "rpm")])
def test_version_query_matches_host_package_manager(distro, tool):
    run = Runner({})
    pv.version_query(ca.Host(distro, "1", "amd64"), run)("kwin")
    assert run.calls[0][0] == tool
