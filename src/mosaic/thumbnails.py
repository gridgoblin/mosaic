"""Frames extracted with ffmpeg, shown when hovering a paused time bar."""

from collections import OrderedDict

from PySide6.QtCore import QObject, QProcess, Signal
from PySide6.QtGui import QPixmap

THUMBNAIL_WIDTH = 320  # pixels, of the frame shown when hovering a paused time bar


class Thumbnailer(QObject):
    """Extracts frames with ffmpeg, one at a time, in the background: while one is
    being made, only the last one asked for waits, so moving the mouse along a bar
    doesn't pile them up."""

    ready = Signal(str, float, QPixmap)  # video, time, frame

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None
        self.waiting = None
        self.cache = OrderedDict()  # (video, time to a tenth of a second) -> frame

    def request(self, path, t):
        key = (path, round(t, 1))
        if key in self.cache:
            self.cache.move_to_end(key)
            self.ready.emit(path, key[1], self.cache[key])
            return
        self.waiting = key
        if self.process is None:
            self.start_next()

    def start_next(self):
        key, self.waiting = self.waiting, None
        process = self.process = QProcess(self)
        process.finished.connect(lambda *_: self.finished(process, key))
        process.start("ffmpeg", [
            "-hide_banner", "-loglevel", "error", "-nostdin",
            "-ss", f"{key[1]:.3f}", "-i", key[0], "-an", "-sn", "-frames:v", "1",
            "-vf", f"scale={THUMBNAIL_WIDTH}:-2", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4", "-",
        ])  # fmt: skip

    def finished(self, process, key):
        frame = QPixmap()
        frame.loadFromData(process.readAllStandardOutput().data())
        process.deleteLater()
        self.process = None
        if not frame.isNull():
            self.cache[key] = frame
            while len(self.cache) > 300:
                self.cache.popitem(last=False)
            self.ready.emit(key[0], key[1], frame)
        if self.waiting is not None:
            self.start_next()
