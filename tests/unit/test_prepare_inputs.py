import io
import tarfile

import pytest

from conftest import load_script

KIT = "package/kit/project/"


@pytest.fixture
def prepare():
    return load_script("integrations/release/prepare-inputs.py", "prepare_inputs_test")


def baseline(files):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(KIT + name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    buffer.seek(0)
    return tarfile.open(fileobj=buffer)


def test_baseline_paths_come_from_the_archive_not_the_checkout(prepare, capsys):
    files = {"native/mutter-window-control/a.patch": b"old", "integrations/package-compositor": b"x",
             "native/mutter-window-control/tests/t.py": b"t", "README.md": b"r"}
    with baseline(files) as archive:
        paths = prepare.baseline_native_paths(archive, checkout=lambda path: b"new")
    assert paths == ["integrations/package-compositor", "native/mutter-window-control/a.patch"]
    # A changed checkout no longer blocks the compositor-v1 asset set: its sources are the baseline's.
    assert "differ" in capsys.readouterr().err


def test_project_source_tar_is_reproducible(prepare, tmp_path):
    files = {"native/gtk-window-identity/p.patch": b"p", "integrations/window-control-session": b"s"}
    outputs = []
    for name in ("a.tar", "b.tar"):
        with baseline(files) as archive:
            prepare.write_project_source(archive, sorted(files), tmp_path / name)
        outputs.append((tmp_path / name).read_bytes())
    assert outputs[0] == outputs[1]
    with tarfile.open(tmp_path / "a.tar") as tar:
        assert all(m.mtime == 0 and m.uid == 0 and m.uname == "" for m in tar.getmembers())
