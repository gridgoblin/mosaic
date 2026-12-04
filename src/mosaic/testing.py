"""Test fixtures and helpers for mosaic and its plugins, as a pytest plugin.

mosaic's tests load it from the conftest.py at the top of the repository; a plugin's
tests load it from their own conftest.py:

    pytest_plugins = ["mosaic.testing"]

and run with mosaic's virtualenv, where the plugin is installed:

    ~/dev/mosaic/.venv/bin/pytest

Tests never touch the user's desktop, sound or files:

- Windows open in a hidden Wayland compositor (mutter, headless, still on the GPU),
  started here for the run. Nothing appears on screen and the user's focus is untouched.
  MOSAIC_TEST_WAYLAND_DISPLAY=name reuses a compositor already running instead.
- The tiles' mpv gets ao=null: no sound.
- Settings, data and caches go to a temporary folder (XDG_CONFIG_HOME, XDG_DATA_HOME,
  XDG_CACHE_HOME).

Fixtures: video (a 160 s test video), window (one Player for the whole run, with every
installed plugin), player (that window put back in a known state before each test).
Helpers: wait_until, wait, press, type_text, hover, enter, click, landed, reset, and
running_plugin(player, name) for a plugin's own fixture.

The window tests share one window (making one starts up to 25 mpv players and GL
contexts); `player` puts it back in a known state before each test.
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

RUN_DIR = tempfile.mkdtemp(prefix="mosaic-tests-")
VIDEO_SECONDS = 160  # 16 parts of 10 s in the 4x4 grid
_state = {"mutter": None, "window": None, "status": 0}


def pytest_configure(config):
    config.addinivalue_line("markers", "gui: needs the hidden Wayland compositor and the GPU")
    os.environ["XDG_CONFIG_HOME"] = os.path.join(RUN_DIR, "config")
    os.environ["XDG_DATA_HOME"] = os.path.join(RUN_DIR, "data")
    os.environ["XDG_CACHE_HOME"] = os.path.join(RUN_DIR, "cache")  # Qt's shader cache
    # Until the hidden compositor runs, Qt can reach no display at all: never the user's.
    os.environ.pop("DISPLAY", None)
    os.environ["QT_QPA_PLATFORM"] = "wayland"
    os.environ["WAYLAND_DISPLAY"] = "mosaic-tests-no-display-yet"


def start_compositor():
    reuse = os.environ.get("MOSAIC_TEST_WAYLAND_DISPLAY")
    if reuse:
        os.environ["WAYLAND_DISPLAY"] = reuse
        return
    for program in ("mutter", "dbus-run-session"):
        if shutil.which(program) is None:
            pytest.skip(f"window tests need {program}")
    name = f"mosaic-tests-{os.getpid()}"
    log = open(os.path.join(RUN_DIR, "mutter.log"), "w")
    _state["mutter"] = subprocess.Popen(
        ["dbus-run-session", "--", "mutter", "--headless", "--wayland", "--no-x11",
         "--wayland-display", name, "--virtual-monitor", "1920x1080"],
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
    )  # fmt: skip
    socket = os.path.join(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"), name)
    deadline = time.monotonic() + 20
    while not os.path.exists(socket):
        if time.monotonic() > deadline or _state["mutter"].poll() is not None:
            pytest.fail(f"the hidden compositor didn't start: see {log.name}")
        time.sleep(0.1)
    os.environ["WAYLAND_DISPLAY"] = name


@pytest.fixture(scope="session")
def qapp_args():
    return ["mosaic-tests"]


@pytest.fixture(scope="session")
def qapp(qapp_args, pytestconfig):
    """pytest-qt's application, made only once the hidden compositor runs."""
    start_compositor()
    from PySide6.QtWidgets import QApplication

    from mosaic.app import prepare_process

    app = QApplication.instance() or QApplication(qapp_args)
    prepare_process()
    return app


@pytest.fixture(scope="session")
def video():
    """A 160 s test video with sound, made once per run."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    path = os.path.join(RUN_DIR, "test.mp4")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=30:duration={VIDEO_SECONDS}",
         "-f", "lavfi", "-i", f"sine=frequency=440:duration={VIDEO_SECONDS}",
         "-c:v", "libx264", "-preset", "ultrafast", "-g", "30", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", path],
        check=True,
    )  # fmt: skip
    return path


@pytest.fixture(scope="session")
def window(qapp, video):
    from mosaic.player import Player

    # No guard: what it reads of the machine varies. Its own tests turn it on, with
    # readings of their own.
    w = Player([video], grid=(4, 4), plugins=installed_plugins(), mpv_options={"ao": "null"}, guard=False)
    qapp.installEventFilter(w)
    w.show()
    w.start()
    _state["window"] = w
    wait_until(lambda: w.current is not None and not w.seeking, 30, "the video didn't load")
    yield w
    w.close()


@pytest.fixture
def player(window):
    """The window, back in a known state: the test video, 4x4, paused at 0, not
    enlarged, nothing in the Deleted list, no markers, nothing typed."""
    reset(window)
    return window


def installed_plugins():
    """{name: class} of every plugin installed in the virtualenv: the window tests run
    with them all, as mosaic does. One that can't be imported is left out."""
    from mosaic.plugins import loader

    classes = {}
    for ep, info in loader.discover():
        try:
            classes[info.name] = ep.load()
        except Exception as error:  # noqa: BLE001
            print(f"mosaic tests: plugin {info.name} left out: {error}", file=sys.stderr)
    return classes


def running_plugin(player, name):
    """The plugin of this name running in the window; skips the test without it."""
    for info in player.plugin_infos:
        if info.name == name and info.plugin is not None:
            return info.plugin
    pytest.skip(f"the {name} plugin isn't installed")


def pytest_sessionfinish(session, exitstatus):
    _state["status"] = int(exitstatus)


def _group_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config):
    # With a window made, end the process at once, as mosaic itself does: freeing the
    # players and GL contexts one by one takes seconds. The report is printed by now.
    if _state["window"] is not None or _state["mutter"] is not None:
        sys.stdout.flush()
        sys.stderr.flush()
        if _state["mutter"] is not None:
            os.killpg(_state["mutter"].pid, signal.SIGTERM)
            # mutter writes its session file as it quits, after dbus-run-session has gone:
            # the folder can go once nothing of its process group is left.
            deadline = time.monotonic() + 5
            while _group_alive(_state["mutter"].pid):
                _state["mutter"].poll()  # reaps dbus-run-session
                if time.monotonic() > deadline:
                    os.killpg(_state["mutter"].pid, signal.SIGKILL)
                    break
                time.sleep(0.05)
        shutil.rmtree(RUN_DIR, ignore_errors=True)
        os._exit(_state["status"])
    shutil.rmtree(RUN_DIR, ignore_errors=True)


# Driving the window like a user, in the hidden compositor




def wait_until(condition, timeout=5.0, message="timed out"):
    """Runs the event loop until condition() is true."""
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError(message)
        QTest.qWait(20)


def wait(seconds):
    QTest.qWait(int(seconds * 1000))


def target():
    """Where a key goes, as with a real key press: the widget with the focus."""
    return QApplication.focusWidget() or QApplication.activeWindow() or _window


def press(key, modifiers=Qt.NoModifier):
    QTest.keyClick(target(), key, modifiers)


def type_text(text):
    QTest.keyClicks(target(), text)


def hover(widget, point):
    """Mouse movement: the compositor ignores QTest.mouseMove, so the event is sent."""
    point = QPointF(point)
    global_point = QPointF(widget.mapToGlobal(point.toPoint()))
    event = QMouseEvent(QEvent.MouseMove, point, global_point, Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    QApplication.sendEvent(widget, event)


def enter(widget):
    """The mouse entering a widget (a tile: it becomes the hovered tile)."""
    centre = QPointF(widget.rect().center())
    QApplication.sendEvent(widget, QEnterEvent(centre, centre, QPointF(widget.mapToGlobal(QPoint()))))


def click(widget, point=None):
    QTest.mouseClick(widget, Qt.LeftButton, Qt.NoModifier, point if point is not None else widget.rect().center())


_window = None


def landed(player, timeout=10.0):
    """Waits until every tile has finished seeking."""
    wait_until(lambda: not player.seeking, timeout, "the tiles didn't land")
    if player.mosaic.zoomed is not None:
        n = player.mosaic.zoomed
        wait_until(lambda: not player.tile_seeking[n], timeout, "the enlarged tile didn't land")
    wait(0.15)


def reset(player):
    """The window back to the test video, 4x4, paused at 0, not enlarged, nothing in
    the Deleted list (put back in the playlist). Plugins' own
    state is reset by their tests' fixtures."""
    global _window
    _window = player
    focus = QApplication.focusWidget()
    if focus is not None:
        focus.clearFocus()
    player.guard.close_question()
    player.guard.enabled = False
    if player.isFullScreen():
        player.showNormal()
    if player.mosaic.zoomed is not None:
        player.zoom(None)
    if (player.rows, player.cols) != (4, 4):
        player.set_grid(4, 4)
    player.restore(player.deleted_items())  # nothing waits to be deleted
    if player.current is None or player.current is not player.playlist.item(0):
        player.open_item(player.playlist.item(0))
    player.last_list = None
    player.set_playing(False)
    player.seek_all(0.0)
    landed(player)
