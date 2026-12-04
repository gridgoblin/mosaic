"""The time bar, the frame preview, the control buttons, and menus that stay open."""


from PySide6.QtCore import QEvent, QObject, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPen, QRegion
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
