"""The time bar, the frame preview and the control buttons."""


from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QSlider, QStyle, QStyleOptionSlider, QVBoxLayout, QWidget

from .thumbnails import THUMBNAIL_WIDTH


class SeekSlider(QSlider):
    """A slider that jumps to where it is clicked, instead of paging towards it, and
    tells which value the mouse is over."""

    hovered = Signal(int)  # the value under the mouse, or -1 when it leaves

    def __init__(self, orientation):
        super().__init__(orientation)
        self.setMouseTracking(True)

    def track(self):
        """The groove's left end and length, for the handle's centre."""
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        groove = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self)
        return groove.x() + handle.width() // 2, max(groove.width() - handle.width(), 1)

    def value_x(self, value):
        """Where a value is along the groove: under the handle's centre at that value."""
        left, length = self.track()
        value = min(max(value, self.minimum()), self.maximum())
        return left + QStyle.sliderPositionFromValue(self.minimum(), self.maximum(), value, length)

    def x_value(self, x):
        left, length = self.track()
        return QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), min(max(int(x) - left, 0), length), length
        )

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            value = self.x_value(event.position().x())
            self.setValue(value)
            self.sliderMoved.emit(value)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self.hovered.emit(self.x_value(event.position().x()))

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
