"""Keeps a grid from asking more of the machine than it has.

Before a video opens, and before the grid grows, the guard estimates the video
memory and RAM the tiles will take (see resources.py). If they don't fit, it asks
whether to use the largest grid that fits instead. While a video plays, a watchdog
looks every second for the signs that the estimate missed:

- the RAM running out, mosaic's share growing: the tiles are stopped at once, before
  the system starts swapping and freezes, then the guard asks;
- some tiles decoding on the processor while the others use the graphics card: they
  couldn't get video memory, and their frames are filling the RAM. Stopped and asked
  too;
- frames dropped: the tiles can't keep up. The grid pauses and the guard asks.

"Keep" goes on with the grid anyway; the guard then doesn't ask again for this frame
size and number of parts (it is remembered), nor watches this video any more.
"""

import sys
import time

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QMessageBox

from . import resources

WATCH_INTERVAL = 1000  # ms
QUIET_AFTER_START = 4.0  # s after a video opens, seeks or starts playing, while tiles start
LOW_RAM = resources.RAM_MARGIN // 2  # MiB left before the tiles are stopped
RAM_GROWTH = 1024  # MiB mosaic must have grown since the video opened, to be the cause
SLOW_DROPS = 0.3  # the share of frames dropped that counts as too slow...
SLOW_CHECKS = 3  # ...for this many checks in a row


def gib(mib):
    return f"{mib / 1024:.1f} GB"


class Guard(QObject):
    def __init__(self, player, enabled=True):
        super().__init__(player)
        self.player = player
        self.enabled = enabled
        self.question = None  # the open question, a QMessageBox
        self.watching = False  # off after "Keep", until another video opens
        self.ram_at_open = 0
        self.quiet_until = 0.0
        self.last_drops = None
        self.slow_checks = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.watch)
        self.timer.start(WATCH_INTERVAL)
        # The readings, replaced in tests.
        self.free_video_memory = resources.free_video_memory
        self.available_ram = resources.available_ram
        self.process_ram = resources.process_ram

    # Before: estimates

    def held(self):
        """What the tiles hold now, given back when they open another video or change grid."""
        info = self.player.video_info
        if self.player.current is None or info is None or not info.width:
            return (0, 0)
        return resources.grid_cost(info.width, info.height, self.player.parts)

    def fitting(self, info, rows, cols):
        """None if rows × cols tiles of this video fit; otherwise (the grid that fits or
        None, the text explaining why)."""
        if not self.enabled or not info.width or self.kept(info, rows * cols):
            return None
        free_video_memory, available_ram = self.free_video_memory(), self.available_ram()
        held = self.held()
        tiles = resources.tiles_that_fit(info.width, info.height, free_video_memory, available_ram, held)
        if tiles is None or tiles >= rows * cols:
            return None
        need_video_memory, need_ram = resources.grid_cost(info.width, info.height, rows * cols)
        if free_video_memory is not None and need_video_memory > free_video_memory + held[0]:
            need = (f"about {gib(need_video_memory)} of video memory, and "
                    f"{gib(free_video_memory + held[0])} is free")  # fmt: skip
        else:
            need = f"about {gib(need_ram)} of RAM, and {gib(available_ram + held[1])} can be used"
        text = (
            f"This video is {info.width}×{info.height}. At {rows}×{cols}, its {rows * cols} tiles "
            f"need {need}.\n\nPast that, tiles decode on the processor and fill the RAM "
            "until the whole system freezes."
        )
        return resources.fitting_grid(tiles, rows, cols), text

    def before_open(self, info, name, go):
        """Calls go(grid): at once with None when the grid fits this video, or once
        answered, with the grid chosen ((rows, cols), or None to keep it). Never called
        if the opening is cancelled."""
        rows, cols = self.player.rows, self.player.cols
        fit = self.fitting(info, rows, cols)
        if fit is None:
            go(None)
            return
        suggested, text = fit
        self.ask(f"{name}\n\n{text}", suggested, (rows, cols), info, go, cancel=lambda: None)

    def before_grid(self, rows, cols, go):
        """Calls go(grid) before the grid becomes rows × cols, as before_open does.
        Cancelling leaves the grid as it is."""
        info = self.player.video_info
        fit = None if self.player.current is None or info is None else self.fitting(info, rows, cols)
        if fit is None:
            go(None)
            return
        suggested, text = fit
        self.ask(text, suggested, (rows, cols), info, go, cancel=self.player.show_grid)

    # The question

    def kept(self, info, parts):
        kept = self.player.settings.value("guard/kept", [], type=list) or []
        return f"{info.width}x{info.height}@{parts}" in kept

    def keep(self, info, parts):
        kept = self.player.settings.value("guard/kept", [], type=list) or []
        key = f"{info.width}x{info.height}@{parts}"
        if key not in kept:
            self.player.settings.setValue("guard/kept", [*kept, key])

    def ask(self, text, suggested, grid, info, go, cancel=None):
        """Asks whether to use the suggested grid or keep grid; go(suggested) or go(None)."""
        self.close_question()
        rows, cols = grid
        box = QMessageBox(QMessageBox.Warning, "Grid too large", text, parent=self.player)
        box.setTextFormat(Qt.PlainText)
        use = None
        if suggested is not None:
            box.setInformativeText(f"The largest grid that fits: {suggested[0]}×{suggested[1]}.")
            use = box.addButton(f"Use {suggested[0]}×{suggested[1]}", QMessageBox.AcceptRole)
        else:
            box.setInformativeText("Not even one tile fits.")
        keep = box.addButton(f"Keep {rows}×{cols}", QMessageBox.DestructiveRole)
        stop = box.addButton(QMessageBox.Cancel) if cancel is not None else None
        box.setDefaultButton(use or stop or keep)
        box.setEscapeButton(stop or keep)

        def answered(button):
            if self.question is box:
                self.question = None
            if button is use and use is not None:
                go(suggested)
            elif button is keep:
                self.keep(info, rows * cols)
                self.watching = False
                go(None)
            elif cancel is not None:
                cancel()

        box.buttonClicked.connect(answered)
        box.finished.connect(lambda _: self.question is box and setattr(self, "question", None))
        self.question = box
        self.question_buttons = {"use": use, "keep": keep, "cancel": stop}
        box.open()

    def answer(self, which):
        """Clicks a button of the open question: "use", "keep" or "cancel" (tests)."""
        self.question_buttons[which].click()

    def close_question(self):
        if self.question is not None:
            box, self.question = self.question, None
            box.blockSignals(True)
            box.close()
            box.deleteLater()

    # While playing: the watchdog

    def opened(self):
        """A video was just loaded into the tiles."""
        self.watching = self.enabled and not self.kept_now()
        self.ram_at_open = self.process_ram()
        self.quiet()

    def kept_now(self):
        info = self.player.video_info
        return info is not None and self.kept(info, self.player.parts)

    def quiet(self):
        """Tiles are starting (a seek, a resume): no judging their speed for a moment."""
        self.quiet_until = time.monotonic() + QUIET_AFTER_START
        self.last_drops = None
        self.slow_checks = 0

    def watch(self):
        player = self.player
        if not (self.enabled and self.watching) or self.question is not None:
            return
        if player.current is None or player.closing or player.video_info is None:
            return
        available = self.available_ram()
        grown = self.process_ram() - self.ram_at_open
        if available is not None and available < LOW_RAM and grown > RAM_GROWTH:
            self.emergency(
                f"The tiles were filling the RAM: only {gib(available)} was left, and mosaic "
                f"had grown by {gib(grown)}. They were stopped before the system freezes."
            )
            return
        hwdec = [h for h, t in zip(player.hwdec[: player.parts], player.times) if h and t is not None]
        if "no" in hwdec and any(h != "no" for h in hwdec):
            fallen = hwdec.count("no")
            self.emergency(
                f"{fallen} of the {player.parts} tiles couldn't get video memory and decode on "
                "the processor instead, filling the RAM. They were stopped before the system "
                "freezes."
            )
            return
        self.watch_speed()

    def watch_speed(self):
        player = self.player
        info = player.video_info
        playing = player.playing and not player.seeking and player.mosaic.zoomed is None
        if not playing or not info.fps or time.monotonic() < self.quiet_until:
            self.last_drops = None
            self.slow_checks = 0
            return
        drops = sum(d or 0 for d in player.drops[: player.parts])
        now = time.monotonic()
        if self.last_drops is not None:
            then, before = self.last_drops
            share = (drops - before) / max(info.fps * player.parts * (now - then), 1)
            self.slow_checks = self.slow_checks + 1 if share > SLOW_DROPS else 0
            if self.slow_checks >= SLOW_CHECKS:
                self.slow_checks = 0
                self.too_slow(share)
                return
        self.last_drops = (now, drops)

    def too_slow(self, share):
        player = self.player
        player.set_playing(False)
        rows, cols = player.rows, player.cols
        tiles = max(int(player.parts * (1 - min(share, 0.95))), 1)
        suggested = resources.fitting_grid(tiles, rows, cols) if tiles < player.parts else None
        text = (
            f"The tiles can't keep up: about {share:.0%} of the frames are dropped. "
            "The grid is paused."
        )
        self.ask(text, suggested, (rows, cols), player.video_info, self.answer_slow)

    def answer_slow(self, grid):
        if grid is not None:
            self.player.set_grid(*grid, check=False)
        self.player.set_playing(True)

    def emergency(self, text):
        """Stops every tile to give their memory back, then asks for a smaller grid."""
        player = self.player
        fraction = player.position() / player.chunk if player.chunk else 0.0
        player.stop_tiles()
        rows, cols = player.rows, player.cols
        info = player.video_info
        # The readings don't show yet the memory the stopped tiles are giving back.
        tiles = resources.tiles_that_fit(
            info.width, info.height, self.free_video_memory(), self.available_ram(),
            held=resources.grid_cost(info.width, info.height, player.parts),
        )  # fmt: skip
        if tiles is None or tiles >= player.parts:
            tiles = player.parts // 2
        tiles = max(tiles, 1)
        suggested = resources.fitting_grid(tiles, rows, cols)

        def go(grid):
            player.reload(fraction, grid)

        print(f"mosaic: {text}", file=sys.stderr)
        self.ask(text, suggested, (rows, cols), info, go)
