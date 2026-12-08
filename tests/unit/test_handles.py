import pytest

pytest.importorskip("gi")

from desktop_control.semantics import new_handle  # noqa: E402


def test_handles_never_look_like_command_line_options():
    # A handle starting with "-" is read by argparse as an option: `linux-window press -abc` fails.
    handles = {new_handle() for _ in range(2000)}
    assert len(handles) == 2000
    assert all(handle[0].isalnum() and handle.isalnum() for handle in handles)
    assert all(len(handle) >= 22 for handle in handles)
