"""The grid of tiles, each drawing one libmpv player."""

import math
import re

from mpv import MpvGlGetProcAddressFn, MpvRenderContext
from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

DEFAULT_GRID = (4, 4)  # rows, columns


# Each tile's hardware decoder takes a few hundred MB of video memory: 25 tiles fill
# most of a mid-range card, and past that tiles decode on the CPU, slower than real time.
MAX_PARTS = 25


# A tile shows its video at most at its own size: a video larger than that is decoded
# straight to it, the graphics card shrinking each frame as it decodes (NVIDIA's
# cuvid). The card then keeps only the frames the decoder needs at full size, not the
# frames waiting to be shown: a 4K tile takes about 470 MiB of video memory instead of
# 1100, and twice as many fit. The small frames go through RAM (cuda-copy: mpv can't
# keep resized frames on the card), a few MB a second. Without an NVIDIA card,
# cuda-copy fails at once and the usual decoders take over, at full size.
RESIZING_HWDEC = "cuda-copy,nvdec,vaapi,no"
# Never VDPAU: when video memory runs out, mpv falls back to it, and the NVIDIA VDPAU
# driver crashes with several players starting at once.
HWDEC = "nvdec,vaapi,no"
RESIZE_GAIN = 0.75  # decoded smaller only when it saves at least a quarter of the pixels


def decode_size(width, height, box_width, box_height):
    """The size to decode a width × height video at, to fill a box_width × box_height
    tile (in pixels, keeping its shape, even), or None for its own size: when it is no
    larger than the tile, or close."""
    if not (width and height and box_width > 0 and box_height > 0):
        return None
    scale = min(box_width / width, box_height / height)
    w, h = max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)
    if w * h > RESIZE_GAIN * width * height:
        return None
    return w, h


GAP = 2  # pixels between tiles
ZOOM_MS = 500  # a tile growing from its place in the grid to enlarged, or shrinking back


ZOOM_MARGIN = 0.03  # share of each side left around a zoomed tile


def grid_shape(parts):
    """Rows and columns for a number of parts: as square as possible, wider than tall."""
    cols = math.ceil(math.sqrt(parts))
    return math.ceil(parts / cols), cols


def parse_grid(text):
    """(rows, columns) from "3x5"; raises ValueError, also past MAX_PARTS tiles."""
    fields = re.split(r"\s*[x×*]\s*", text.strip().lower())
    if len(fields) != 2:
        raise ValueError(text)
    rows, cols = int(fields[0]), int(fields[1])
    if rows < 1 or cols < 1 or rows * cols > MAX_PARTS:
        raise ValueError(text)
    return rows, cols


def send(player, *command):
    """Queues an mpv command without waiting for it: a player opening a file can take
    a few hundred milliseconds to answer, which would freeze the window."""
    player.command_async(*command)


@MpvGlGetProcAddressFn
def get_proc_address(_, name):
    return int(QOpenGLContext.currentContext().getProcAddress(name))


class Tile(QOpenGLWidget):
    """Shows one mpv player. mpv renders into the widget on the Qt thread, and Qt
    presents the whole window at once: one native window per player would make
    XWayland present them one after another, at a few frames per second each."""

    frame = Signal()
    clicked = Signal(int)
    ready = Signal(int)  # the renderer exists: mpv can now open a file in this tile

    def __init__(self, parent, n, player):
        super().__init__(parent)
        self.n = n
        self.player = player
        self.render_context = None
        self.revealed = False  # shown once; see Mosaic.reveal_next
        # Text from plugins at its bottom left (set_tile_caption):
        # a sibling drawn over it.
        self.caption = QLabel(parent)
        self.caption.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.caption.setTextFormat(Qt.RichText)
        self.caption.setStyleSheet(
            "background: rgba(0, 0, 0, 150); color: #ddd; border-radius: 3px; padding: 2px 5px;"
            "font-size: 11px;"
        )
        self.caption.hide()
        # Its time in the video, at its top right.
        self.clock = QLabel(parent)
        self.clock.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.clock.setStyleSheet(
            "background: rgba(0, 0, 0, 150); color: #ddd; border-radius: 3px; padding: 1px 5px;"
            "font-size: 11px;"
        )
        self.clock.hide()
        self.frame.connect(self.update)

    def initializeGL(self):
        self.render_context = MpvRenderContext(
            self.player, "opengl", opengl_init_params={"get_proc_address": get_proc_address}
        )
        # Called on mpv's thread; the signal brings the repaint to the Qt thread.
        self.render_context.update_cb = self.frame.emit
        self.ready.emit(self.n)

    def paintGL(self):
        ratio = self.devicePixelRatio()
        self.render_context.render(
            flip_y=True,
            # Waiting for each frame's display time, once per tile, would keep the
            # Qt thread busy and make mpv drop frames.
            block_for_target_time=False,
            opengl_fbo={
                "w": int(self.width() * ratio),
                "h": int(self.height() * ratio),
                "fbo": self.defaultFramebufferObject(),
            },
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.n)

    def wheelEvent(self, event):
        self.parentWidget().wheelEvent(event)  # the mosaic turns it into volume

    def enterEvent(self, event):
        self.parentWidget().hovered = self.n  # the tile plugins' keys apply to

    def leaveEvent(self, event):
        if self.parentWidget().hovered == self.n:
            self.parentWidget().hovered = None


EDGE_BUTTON_STYLE = """
QPushButton {
    background: rgba(0, 0, 0, 150); color: white; border: 1px solid rgba(255, 255, 255, 90);
    border-radius: 8px; padding: 14px 18px; font-size: 15px;
}
QPushButton:hover { background: rgba(40, 40, 40, 210); border-color: white; }
"""


class Mosaic(QWidget):
    """Lays the tiles out in a grid, or one tile over the grid when zoomed."""

    wheel = Signal(int)  # steps of the mouse wheel over the video

    def __init__(self, parent):
        super().__init__(parent)
        self.setAutoFillBackground(True)
        self.setStyleSheet("background: black")
        self.tiles = []
        self.rows, self.cols = 1, 1
        self.parts = 0  # rows x cols; the tiles beyond are hidden, kept to be reused
        self.zoomed = None
        self.hovered = None  # the tile under the mouse
        self.moving = None  # the animation of a tile growing or shrinking
        # Over the zoomed tile's edges, near the end or the start of its part: they
        # enlarge the next or previous part instead, from its start.
        self.next_button = QPushButton(self)
        self.previous_button = QPushButton(self)
        for b in (self.next_button, self.previous_button):
            b.setStyleSheet(EDGE_BUTTON_STYLE)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.hide()

    def show_edge_buttons(self, before, after):
        """Shows the buttons given a label, hides those given None."""
        for b, text in ((self.previous_button, before), (self.next_button, after)):
            if text is None:
                b.hide()
                continue
            if b.text() != text:
                b.setText(text)
                b.adjustSize()
            if b.isHidden():
                b.show()
        self.place_edge_buttons()

    def place_edge_buttons(self):
        if self.zoomed is None:
            return
        area = self.tiles[self.zoomed].geometry()
        inset = 16
        for b, left in ((self.previous_button, True), (self.next_button, False)):
            x = area.left() + inset if left else area.right() - inset - b.width()
            b.move(x, area.center().y() - b.height() // 2)
            b.raise_()

    def resizeEvent(self, event):
        self.relayout()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() // 120
        if steps:
            self.wheel.emit(steps)

    def reveal_next(self):
        """Shows the next tile never shown yet, then the next one a moment later: a
        tile's first showing sets up mpv's renderer, about 0.2 s, and setting up many
        at once would freeze the window for seconds."""
        for tile in self.tiles[: self.parts]:
            if not tile.revealed:
                tile.revealed = True
                self.relayout()
                QTimer.singleShot(30, self.reveal_next)
                return

    def zoom_animated(self, n):
        """Enlarges tile n, or goes back to the grid when n is None, with the tile
        growing from its place in the grid (or shrinking back to it), so the eye
        follows it."""
        tile = self.tiles[n if n is not None else self.zoomed]
        if self.moving is not None:
            self.moving.stop()  # an earlier one: its tile goes straight to its place
            self.moving = None
        start = tile.geometry()
        self.zoomed = n
        self.relayout()
        end = tile.geometry()
        tile.setGeometry(start)
        tile.raise_()
        tile.caption.hide()
        self.moving = animation = QPropertyAnimation(tile, b"geometry", self)
        animation.setDuration(ZOOM_MS)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(QEasingCurve.InOutCubic)
        animation.finished.connect(lambda: self.animation_done(tile))
        animation.start()

    def animation_done(self, tile):
        self.place_caption(tile)
        self.place_edge_buttons()

    def animating(self, tile):
        moving = self.moving
        return moving is not None and moving.state() == QPropertyAnimation.Running and moving.targetObject() is tile

    def relayout(self):
        w, h = self.width(), self.height()
        rows, cols = self.rows, self.cols
        for i, tile in enumerate(self.tiles):
            r, c = divmod(i, cols)
            x0, x1 = c * w // cols, (c + 1) * w // cols
            y0, y1 = r * h // rows, (r + 1) * h // rows
            tile.setGeometry(QRect(x0, y0, x1 - x0 - GAP, y1 - y0 - GAP))
            tile.setVisible(i < self.parts and tile.revealed)
        # The other tiles keep playing under the zoomed one, so they stay in sync.
        if self.zoomed is not None:
            mx, my = int(w * ZOOM_MARGIN), int(h * ZOOM_MARGIN)
            tile = self.tiles[self.zoomed]
            tile.setGeometry(QRect(mx, my, w - 2 * mx, h - 2 * my))
            tile.raise_()
            self.place_edge_buttons()
        else:
            self.next_button.hide()
            self.previous_button.hide()
        moving = self.moving
        if moving is not None and moving.state() == QPropertyAnimation.Running:
            tile = moving.targetObject()
            if self.zoomed is None or self.zoomed == tile.n:
                # Resized while the tile grows or shrinks (the zoom bar coming or
                # going): it goes on, to its new place.
                moving.setEndValue(tile.geometry())
                tile.setGeometry(moving.currentValue())
                tile.raise_()
            else:
                moving.stop()
        for tile in self.tiles:
            self.place_caption(tile)

    def set_clock(self, n, text):
        label = self.tiles[n].clock
        if text != label.text():
            label.setText(text)
            self.place_caption(self.tiles[n])

    def set_caption(self, n, text):
        tile = self.tiles[n]
        if text != tile.caption.text():
            tile.caption.setText(text)
            self.place_caption(tile)

    def place_caption(self, tile):
        """Places the tile's caption (bottom left) and its time (top right)."""
        clock = tile.clock
        shown = (
            tile.isVisible()
            and not self.animating(tile)
            and bool(clock.text())
            and (self.zoomed is None or self.zoomed == tile.n)
        )
        if shown:
            clock.adjustSize()
            clock.move(tile.x() + tile.width() - clock.width() - 4, tile.y() + 4)
            clock.raise_()
        clock.setVisible(shown)
        label = tile.caption
        shown = (
            tile.isVisible()
            and not self.animating(tile)
            and bool(label.text())
            and (self.zoomed is None or self.zoomed == tile.n)
        )
        if shown:
            label.adjustSize()
            label.move(tile.x() + 4, tile.y() + tile.height() - label.height() - 4)
            label.raise_()
        label.setVisible(shown)
