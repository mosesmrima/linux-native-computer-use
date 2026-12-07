"""Assert that a second session-bus identity has no access to a live grant."""
from desktop_control.compositor_trial import WindowGrant


def check(frame="unissued"):
    foreign = WindowGrant()
    try:
        assert foreign.call("State") == ("closed",)
        assert foreign.call("Capture") == ({},)
        assert foreign.call("Click", "(sii)", (frame, 42, 42)) == (False,)
        assert foreign.call("Type", "(s)", ("unauthorized",)) == (False,)
        foreign.call("Stop")
    finally:
        foreign.bus.close_sync(None)


if __name__ == "__main__":
    check()
