"""The time bar, the frame preview, the control buttons, the grid picker, and menus that
stay open."""


from PySide6.QtCore import QEvent, QObject, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap, QRegion
from PySide6.QtWidgets import (
    QLabel,
    QPushButton,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from .thumbnails import THUMBNAIL_WIDTH


class SeekSlider(QSlider):
    """A slider that jumps to where it is clicked, instead of paging towards it, and
    tells which value the mouse is over.

    With several segments (the grid's parts), its groove is split into that many
    stretches touching each other, with a black line between them, and each has its
    own handle at the same value: every part of the video shows where its tile is. A
    click or drag in any segment sets the value from where it is in that segment."""

    hovered = Signal(int)  # the value under the mouse, or -1 when it leaves

    SEPARATOR = QColor("black")

    def __init__(self, orientation):
        super().__init__(orientation)
        self.setMouseTracking(True)
        self.segments = 1
        self.dragged = None  # the segment a drag started in
        self.own = None  # (segment, value): a segment whose handle is elsewhere (the enlarged tile)

    def set_segments(self, segments):
        segments = max(int(segments), 1)
        if segments != self.segments:
            self.segments = segments
            self.update()

    def set_own(self, segment, value=0):
        """Puts one segment's handle at its own value (segment None: none has)."""
        own = None if segment is None else (segment, value)
        if own != self.own:
            self.own = own
            self.update()

    def segment_value(self, segment):
        if self.own is not None and self.own[0] == segment:
            return self.own[1]
        return self.sliderPosition()

    def geometry_parts(self):
        """The style option, the groove and the handle, as the style lays them out."""
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        return option, groove, handle

    def whole_track(self):
        """The left end and length of the whole groove, for the handles' centres."""
        _, groove, handle = self.geometry_parts()
        return groove.x() + handle.width() // 2, max(groove.width() - handle.width(), 1)

    def track(self, segment=0):
        """A segment's left end and length, for its handle's centre."""
        left, length = self.whole_track()
        start = left + round(segment * length / self.segments)
        end = left + round((segment + 1) * length / self.segments)
        return start, max(end - start, 1)

    def segment_at(self, x):
        left, length = self.whole_track()
        return min(max(int((x - left) * self.segments // length), 0), self.segments - 1)

    def value_x(self, value, segment=0):
        """Where a value is along a segment's groove: under its handle's centre at that value."""
        left, length = self.track(segment)
        value = min(max(value, self.minimum()), self.maximum())
        return left + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), value, length)

    def x_value(self, x, segment=None):
        """The value at x, in the segment under it (or in the given one, as in a drag)."""
        left, length = self.track(self.segment_at(x) if segment is None else segment)
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), min(max(int(x) - left, 0), length), length
        )

    def paintEvent(self, event):
        if self.segments == 1:
            super().paintEvent(event)
            return
        painter = QStylePainter(self)
        option, groove, handle = self.geometry_parts()
        # Each segment is filled from its start up to its handle: the groove is drawn
        # empty, then full where filled.
        filled = QRegion()
        for segment in range(self.segments):
            start = 0 if segment == 0 else self.track(segment)[0]
            filled += QRect(start, 0, self.value_x(self.segment_value(segment), segment) - start, self.height())
        for value, clip in (
            (self.minimum(), QRegion(self.rect()).subtracted(filled)),
            (self.maximum(), filled),
        ):
            groove_option = QStyleOptionSlider(option)
            groove_option.subControls = QStyle.SC_SliderGroove
            groove_option.sliderPosition = groove_option.sliderValue = value
            painter.setClipRegion(clip)
            painter.drawComplexControl(QStyle.CC_Slider, groove_option)
        painter.setClipping(False)
        middle = groove.center().y()
        reach = max(groove.height() // 2 + 3, 5)
        painter.setPen(QPen(self.SEPARATOR, 2))
        for segment in range(1, self.segments):
            x = self.track(segment)[0]
            painter.drawLine(x, middle - reach, x, middle + reach)
        for segment in range(self.segments):
            handle_option = QStyleOptionSlider(option)
            handle_option.subControls = QStyle.SC_SliderHandle
            # A rect as wide as the handle, so that the handle at the minimum fills it.
            x = self.value_x(self.segment_value(segment), segment) - handle.width() // 2
            handle_option.rect = QRect(x, option.rect.y(), handle.width(), option.rect.height())
            handle_option.sliderPosition = handle_option.sliderValue = self.minimum()
            if segment == self.dragged:
                handle_option.activeSubControls = QStyle.SC_SliderHandle
                handle_option.state |= QStyle.State_Sunken
            painter.drawComplexControl(QStyle.CC_Slider, handle_option)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        x = event.position().x()
        value = self.x_value(x)
        if self.segments == 1:
            self.setValue(value)
            self.sliderMoved.emit(value)
            super().mousePressEvent(event)
            return
        # The style knows one handle only: drag by hand, within the segment pressed.
        self.dragged = self.segment_at(x)
        self.setSliderDown(True)
        self.setSliderPosition(value)
        self.sliderMoved.emit(value)
        self.update()
        event.accept()

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self.dragged is not None:
            self.setSliderPosition(self.x_value(x, self.dragged))  # sliderMoved while down
            event.accept()
        else:
            super().mouseMoveEvent(event)
        self.hovered.emit(self.x_value(x))

    def mouseReleaseEvent(self, event):
        if self.dragged is not None and event.button() == Qt.LeftButton:
            self.dragged = None
            self.setSliderDown(False)  # sliderReleased
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        self.hovered.emit(-1)


class Preview(QWidget):
    """The frame under the mouse on a paused time bar, and its time."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setStyleSheet("background: rgba(0, 0, 0, 200); color: white; border-radius: 4px;")
        self.setAttribute(Qt.WA_StyledBackground)
        self.image = QLabel()
        self.image.setFixedSize(THUMBNAIL_WIDTH, THUMBNAIL_WIDTH * 9 // 16)
        self.image.setAlignment(Qt.AlignCenter)
        self.time = QLabel()
        self.time.setAlignment(Qt.AlignCenter)
        layout = QVBoxLayout()
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)
        layout.addWidget(self.image)
        layout.addWidget(self.time)
        self.setLayout(layout)
        self.hide()
        self.t = None  # the time shown

    def set_frame(self, frame):
        self.image.setPixmap(frame.scaled(self.image.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))


def button(icon, tip, slot, style):
    b = QPushButton()
    b.setIcon(style.standardIcon(icon))
    b.setToolTip(tip)
    b.setFixedWidth(40)
    b.setFocusPolicy(Qt.NoFocus)  # the window handles the keys
    b.clicked.connect(slot)
    return b


class StayOpen(QObject):
    """Installed on a menu: clicking a checkbox entry (or Enter / Space on it) toggles it
    and leaves the menu open, to toggle several. Other entries close the menu as usual."""

    def eventFilter(self, menu, event):
        kind = event.type()
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            action = menu.actionAt(event.position().toPoint())
        elif kind == QEvent.KeyPress and event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            action = menu.activeAction()
        else:
            return False
        if action is None or not action.isCheckable() or not action.isEnabled() or action.menu():
            return False
        action.trigger()
        return True


def keep_open_on_toggle(menu):
    """Checkbox entries of this menu (its submenus have their own) toggle without
    closing it."""
    menu.installEventFilter(StayOpen(menu))


class GridPicker(QWidget):
    """A small grid of cells to choose the mosaic's grid with: hovering a cell lights it
    and every cell above and to the left of it (the grid it would give); clicking takes
    it. Cells past max_parts can't be chosen. The arrows and Enter work too; Esc closes."""

    picked = Signal(int, int)  # rows, columns

    CELL = 22  # pixels, each cell
    GAP = 3

    def __init__(self, size=6, max_parts=36, parent=None):
        super().__init__(parent, Qt.Popup)
        self.size, self.max_parts = size, max_parts
        self.current = (1, 1)  # the grid in use, outlined
        self.hover = None  # (rows, columns) under the mouse or chosen with the keys
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.caption_height = self.fontMetrics().height() + 6
        side = self.GAP + size * (self.CELL + self.GAP)
        self.setFixedSize(side + 2 * self.GAP, side + self.caption_height + 2 * self.GAP)

    def open(self, current, below):
        """Shows above the widget below (the control bar is at the bottom of the window),
        with the grid in use chosen."""
        self.current = current
        self.hover = current if max(current) <= self.size else None
        corner = below.mapToGlobal(below.rect().topLeft())
        screen = below.screen().availableGeometry()
        x = min(max(corner.x(), screen.left()), screen.right() - self.width())
        y = corner.y() - self.height() if corner.y() - self.height() >= screen.top() else corner.y() + below.height()
        self.move(x, y)
        self.show()
        self.setFocus()

    def allowed(self, rows, cols):
        return 1 <= rows <= self.size and 1 <= cols <= self.size and rows * cols <= self.max_parts

    def cell_rect(self, row, col):
        """The cell of row and col, counted from 0."""
        step = self.CELL + self.GAP
        return QRect(2 * self.GAP + col * step, 2 * self.GAP + row * step, self.CELL, self.CELL)

    def cell_at(self, pos):
        for row in range(self.size):
            for col in range(self.size):
                if self.cell_rect(row, col).adjusted(-self.GAP, -self.GAP, 0, 0).contains(pos):
                    return row + 1, col + 1
        return None

    def caption(self):
        rows, cols = self.hover or self.current
        if self.hover is not None and not self.allowed(*self.hover):
            return f"{rows} × {cols}: more than {self.max_parts}"
        return f"{rows} × {cols} = {rows * cols} tile{'s' if rows * cols != 1 else ''}"

    def paintEvent(self, event):
        painter = QPainter(self)
        palette = self.palette()
        painter.fillRect(self.rect(), palette.color(QPalette.Window))
        painter.setPen(palette.color(QPalette.Mid))
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        lit = palette.color(QPalette.Highlight)
        plain = palette.color(QPalette.Base)
        off = palette.color(QPalette.Window).darker(115)
        for row in range(self.size):
            for col in range(self.size):
                rect = self.cell_rect(row, col)
                if not self.allowed(row + 1, col + 1):
                    color = off
                elif self.hover and row < self.hover[0] and col < self.hover[1]:
                    color = lit
                else:
                    color = plain
                painter.fillRect(rect, color)
                inside = row < self.current[0] and col < self.current[1]
                painter.setPen(QPen(palette.color(QPalette.WindowText) if inside else palette.color(QPalette.Mid),
                                    2 if inside else 1))  # fmt: skip
                painter.drawRect(rect.adjusted(0, 0, -1, -1))
        painter.setPen(palette.color(QPalette.WindowText))
        top = self.cell_rect(self.size - 1, 0).bottom() + self.GAP
        painter.drawText(QRect(0, top, self.width(), self.caption_height), Qt.AlignCenter, self.caption())

    def mouseMoveEvent(self, event):
        cell = self.cell_at(event.position().toPoint())
        if cell != self.hover and cell is not None:
            self.hover = cell
            self.update()

    def mouseReleaseEvent(self, event):
        if not self.rect().contains(event.position().toPoint()):
            self.close()  # a click outside
            return
        cell = self.cell_at(event.position().toPoint())
        if cell is not None and self.allowed(*cell):
            self.choose(cell)

    def keyPressEvent(self, event):
        key = event.key()
        rows, cols = self.hover or self.current
        moves = {Qt.Key_Up: (-1, 0), Qt.Key_Down: (1, 0), Qt.Key_Left: (0, -1), Qt.Key_Right: (0, 1)}
        if key in moves:
            dr, dc = moves[key]
            self.hover = (min(max(rows + dr, 1), self.size), min(max(cols + dc, 1), self.size))
            self.update()
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            if self.allowed(rows, cols):
                self.choose((rows, cols))
        elif key == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def choose(self, cell):
        self.close()
        self.picked.emit(*cell)


def grid_icon(color, size=16):
    """A 3x3 grid of squares, for the grid button."""
    picture = QPixmap(size, size)
    picture.fill(Qt.transparent)
    painter = QPainter(picture)
    step = size / 3
    for row in range(3):
        for col in range(3):
            painter.fillRect(QRectF(col * step + 1, row * step + 1, step - 2, step - 2), color)
    painter.end()
    return QIcon(picture)
