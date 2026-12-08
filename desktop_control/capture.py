"""Read frames from a desktop-authorized PipeWire connection."""

import os
import time
from contextlib import ExitStack, contextmanager

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst

from .portal import WINDOW

ENCODERS = {"png": "video/x-raw,format=RGBA ! pngenc", "jpeg": "jpegenc quality=92",
            "rgba": "video/x-raw,format=RGBA"}  # rgba: raw pixels, width * 4 bytes per row


class CaptureStream:
    """Keep one capture pipeline open and use a one-frame queue."""

    def __init__(self, fd, stream, *, encoding="png", continuous=False, check_open=None):
        self.check_open = check_open
        if encoding not in ENCODERS:
            raise ValueError(f"Unsupported frame format {encoding!r}")
        node, metadata = stream
        Gst.init(None)
        self.encoding = encoding
        self.read_window = None
        convert = f"videoconvert ! {ENCODERS[encoding]} ! "
        sample_rate = "videorate drop-only=true max-rate=30 ! " if continuous else ""
        if metadata.get("source_type") == WINDOW:
            try:
                from ._native_capture import read_rgba
            except ImportError as error:
                raise RuntimeError("Build the window capture helper with make window-capture") from error
            self.read_window = read_rgba
            # Crop metadata can be dropped as buffers pass through raw video filters.
            sample_rate = ""
            convert = "video/x-raw,format=(string){RGBA,BGRA,ARGB,ABGR,RGBx,BGRx,xRGB,xBGR} ! "
        limits = "num-buffers=1"
        if continuous:
            # Window capture should stop yielding frames when its source stops.
            limits = "" if self.read_window is not None else "keepalive-time=120"
        self.pipeline = Gst.parse_launch(
            f"pipewiresrc name=source {limits} ! {sample_rate}{convert}"
            "appsink name=sink sync=false max-buffers=1 drop=true",
        )
        source = self.pipeline.get_by_name("source")
        if "pipewire-serial" in metadata:
            source.set_property("target-object", str(metadata["pipewire-serial"]))
        else:
            source.set_property("path", str(node))
        source.set_property("fd", fd)
        self.sink = self.pipeline.get_by_name("sink")

    def __enter__(self):
        try:
            if self.pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                self.raise_stream_error()
            return self
        except BaseException:
            self.pipeline.set_state(Gst.State.NULL)
            raise

    def __exit__(self, *_args):
        self.pipeline.set_state(Gst.State.NULL)

    def raise_stream_error(self):
        message = self.pipeline.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
        if message is not None and message.type == Gst.MessageType.ERROR:
            error, details = message.parse_error()
            raise RuntimeError(f"PipeWire capture failed: {error.message} ({details})")
        if message is not None or self.sink.get_property("eos"):
            raise RuntimeError("PipeWire stream ended")
        raise TimeoutError("PipeWire produced no frame before the deadline")

    def grab(self, *, timeout=8, fresh=False):
        if self.check_open is not None:
            self.check_open()
        frame = self._grab(timeout, fresh)
        if self.check_open is not None:
            self.check_open()
        return frame

    def _grab(self, timeout, fresh):
        if fresh:
            # Drop the one queued buffer. The next sample arrives after the call.
            self.sink.emit("try-pull-sample", 0)
        deadline = time.monotonic() + timeout
        while True:
            remaining = max(0., deadline - time.monotonic())
            wait = min(remaining, 0.05) if self.check_open is not None else remaining
            sample = self.sink.emit("try-pull-sample", int(wait * Gst.SECOND))
            if sample is not None:
                break
            if self.check_open is not None:
                self.check_open()
            try:
                self.raise_stream_error()
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise
        if self.read_window is not None:
            return self.encode_window(sample)
        buffer = sample.get_buffer()
        caps = sample.get_caps().get_structure(0)
        return buffer.extract_dup(0, buffer.get_size()), (caps.get_value("width"), caps.get_value("height"))

    def encode_window(self, sample):
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, GLib

        rgba, width, height = self.read_window(sample)
        image = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(rgba), GdkPixbuf.Colorspace.RGB, True, 8, width, height, width * 4,
        )
        keys, values = (["quality"], ["92"]) if self.encoding == "jpeg" else ([], [])
        success, encoded = image.save_to_bufferv(self.encoding, keys, values)
        if not success:
            raise RuntimeError("Could not encode the selected window frame")
        return bytes(encoded), (width, height)


def capture_png(session, stream, timeout=8):
    return capture_image(session, stream, timeout=timeout, encoding="png")


def capture_image(session, stream, *, timeout=8, encoding="png"):
    with session_capture(session, stream, encoding=encoding) as reader:
        return reader.grab(timeout=timeout)


@contextmanager
def session_capture(session, stream, *, encoding="png", continuous=False):
    """Release PipeWire and its queued buffers when the desktop ends the session."""
    with ExitStack() as resources:
        fd = session.open_pipewire()
        resources.callback(os.close, fd)
        reader = resources.enter_context(CaptureStream(fd, stream, encoding=encoding, continuous=continuous,
                                                      check_open=session._require_open))
        unsubscribe = session.on_close(resources.close)
        try:
            yield reader
        finally:
            unsubscribe()


def capture_from_pipewire(fd, stream, *, timeout=8, encoding="png"):
    """Read a frame using a caller-owned PipeWire connection file descriptor."""
    with CaptureStream(fd, stream, encoding=encoding) as reader:
        return reader.grab(timeout=timeout)
