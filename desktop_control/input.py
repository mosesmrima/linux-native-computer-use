"""Send a complete key press through an already authorized EIS connection."""

import subprocess


def send_eis_key(helper, fd, keycode):
    _run_input(helper, fd, [keycode])


def measure_eis_keys(helper, fd, keycodes):
    """Return libei's monotonic event timestamps in microseconds."""
    return [int(value) for value in _run_input(helper, fd, keycodes, timings=True).splitlines()]


def _run_input(helper, fd, keycodes, *, timings=False):
    result = subprocess.run(
        [str(helper), *(["--timings"] if timings else []), str(fd), *map(str, keycodes)],
        pass_fds=(fd,),
        capture_output=True, text=True, timeout=7,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"EIS helper exited with {result.returncode}")
    return result.stdout
