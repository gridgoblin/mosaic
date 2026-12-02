"""The time bar, the frame preview and the control buttons."""


from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPen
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

    With several segments (the grid's parts), it is drawn as that many small bars side
    by side, split by black lines, each with its own handle at the same value: every
    part of the video shows where its tile is. A click or drag in any segment sets the
    value from where it is in that segment."""

    hovered = Signal(int)  # the value under the mouse, or -1 when it leaves

    SEPARATOR = QColor("black")

    def __init__(self, orientation):
        super().__init__(orientation)
        self.setMouseTracking(True)
        self.segments = 1
        self.dragged = None  # the segment a drag started in

    def set_segments(self, segments):
        segments = max(int(segments), 1)
        if segments != self.segments:
            self.segments = segments
            self.update()

    def segment_rect(self, segment):
        """The part of the widget a segment takes."""
        width = self.width()
        left = round(segment * width / self.segments)
        right = round((segment + 1) * width / self.segments)
        return QRect(left, 0, right - left, self.height())

    def segment_at(self, x):
        return min(max(int(x * self.segments // max(self.width(), 1)), 0), self.segments - 1)

    def style_option(self, segment=0):
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        if self.segments > 1:
            option.rect = self.segment_rect(segment)
        return option

    def track(self, segment=0):
        """The groove's left end and length, for the handle's centre."""
        option = self.style_option(segment)
        style = self.style()
        groove = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        return groove.x() + handle.width() // 2, max(groove.width() - handle.width(), 1)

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
        for segment in range(self.segments):
            option = self.style_option(segment)
            option.subControls = QStyle.SC_SliderGroove | QStyle.SC_SliderHandle
            if self.isSliderDown():
                option.activeSubControls = QStyle.SC_SliderHandle
                option.state |= QStyle.State_Sunken
            painter.drawComplexControl(QStyle.CC_Slider, option)
        groove = self.style().subControlRect(
            QStyle.CC_Slider, self.style_option(0), QStyle.SC_SliderGroove, self
        )
        middle = groove.center().y()
        reach = max(groove.height() // 2 + 3, 5)
        painter.setPen(QPen(self.SEPARATOR, 2))
        for segment in range(1, self.segments):
            x = self.segment_rect(segment).left()
            painter.drawLine(x, middle - reach, x, middle + reach)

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
