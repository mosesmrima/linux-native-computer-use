"""Check that a retry after an animation cannot authorize a click on changed pixels."""
import hashlib
from unittest import TestCase, main
from unittest.mock import Mock, patch

from desktop_control.compositor_trial import WindowGrant


class FrameRetry(TestCase):
    def setUp(self):
        self.grant = WindowGrant.__new__(WindowGrant)
        self.grant.observation = ("original", hashlib.sha256(b"initial pixels").digest())
        self.grant.require_open = Mock()
        self.grant.call = Mock()

    def test_fresh_identical_frame(self):
        self.grant.call.side_effect = [(False,), ({"frame": "changed", "png": b"caret"},),
                                       ({"frame": "restored", "png": b"initial pixels"},), (True,)]
        with patch("desktop_control.compositor_trial.time.sleep"):
            self.assertTrue(self.grant.click_observation("original", 42, 54))
        clicks = [c.args[-1] for c in self.grant.call.call_args_list if c.args[0] == "Click"]
        self.assertEqual(clicks, [("original", 42, 54), ("restored", 42, 54)])
        self.assertFalse(self.grant.click_observation("original", 42, 54))

    def test_changed_window_receives_no_second_click(self):
        self.grant.call.side_effect = [(False,)] + [({"frame": "new", "png": b"different"},)] * 6
        with patch("desktop_control.compositor_trial.time.sleep"):
            self.assertFalse(self.grant.click_observation("original", 42, 54))
        self.assertEqual([c.args[0] for c in self.grant.call.call_args_list].count("Click"), 1)

    def test_revocation_between_attempts(self):
        self.grant.call.return_value = (False,)
        self.grant.require_open.side_effect = PermissionError("closed")
        with self.assertRaises(PermissionError):
            self.grant.click_observation("original", 42, 54)
        self.grant.call.assert_called_once_with("Click", "(sii)", ("original", 42, 54))

    def test_wrong_token(self):
        self.assertFalse(self.grant.click_observation("older", 42, 54))
        self.grant.call.assert_not_called()


if __name__ == "__main__":
    main()
