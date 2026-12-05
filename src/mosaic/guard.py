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

The graphics card decodes only so many frames a second: about 200 of 4K H.264 on an
RTX 2080, twice as many of HEVC. The guard learns it for each codec, in megapixels a
second, from the tiles playing: when they can't keep up (what they still decoded), and
when they play smoothly faster than known. Then it asks before a grid that can't keep
up plays, as for memory.

Speeds are learned for each graphics card (another card decodes at another speed), and
for the processor: a codec the card can't decode (AV1 on an RTX 2080) has all its tiles
decoding on the processor. The guard then remembers it, and estimates that codec's
grids with the processor's costs: every frame in RAM, and the processor's speed. A
video of that codec decoded by the card again forgets it.

With a second decoder (the processor's graphics, beside an NVIDIA card), the tiles the
NVIDIA card can't decode in time go to it, as many as it decodes in time and the idle
cores carry: its frames are copied through RAM (see resources.second_decoder). Its
speed is learned as the card's; a codec it can't decode is remembered, and the video
loaded again without it.

"Keep" goes on with the grid anyway; the guard then doesn't ask again for this frame
size and number of parts (it is remembered), nor watches this video any more for memory.
The speed is still learned: a grid kept that plays smoothly corrects a speed learned
too low (on a machine busy then).
"""

import sys
import time

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QMessageBox

from . import resources
from .tiles import decode_size

WATCH_INTERVAL = 1000  # ms
QUIET_AFTER_START = 4.0  # s after a video opens, seeks or starts playing, while tiles start
LOW_RAM = resources.RAM_MARGIN // 2  # MiB left before the tiles are stopped
RAM_GROWTH = 1024  # MiB mosaic must have grown since the video opened, to be the cause
SLOW_DROPS = 0.3  # the share of frames missed (dropped, or late) that counts as too slow...
SLOW_CHECKS = 3  # ...for this many checks in a row
SMOOTH_DROPS = 0.1  # at most this share missed, for SLOW_CHECKS checks: smooth (the times come in steps)


def megapixels(info):
    return info.width * info.height / 1e6


def gib(mib):
    return f"{mib / 1024:.1f} GB"


class Guard(QObject):
    def __init__(self, player, enabled=True):
        super().__init__(player)
        self.player = player
        self.enabled = enabled
        self.question = None  # the open question, a QMessageBox
        self.watching = False  # for memory: off after "Keep", until another video opens
        self.ram_at_open = 0
        self.quiet_until = 0.0
        self.last_drops = None
        self.slow_checks = 0
        self.samples = []  # the last checks' (share of frames dropped, frames decoded a second)
        self.processor_checked = False  # all the tiles on the processor: checked for this video
        self.decoder_noted = False  # whether the card decodes this video's codec: noted
        self.cpu = resources.CpuMeter()  # read every check: the idle cores when a video loads
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.watch)
        self.timer.start(WATCH_INTERVAL)
        # The readings, replaced in tests.
        self.free_video_memory = resources.free_video_memory
        self.own_video_memory = resources.own_video_memory
        self.available_ram = resources.available_ram
        self.process_ram = resources.process_ram

    # Before: estimates

    def held(self):
        """What the tiles hold now, given back when they open another video or change
        grid: estimated from the video they hold, which they keep after it is removed or
        deleted, until they open the next. Or the video memory the driver reports, when
        that is more (it reports only what the decoders hold)."""
        player = self.player
        info = player.loaded_info
        video_memory, ram = (0, 0) if info is None or not info.width else resources.grid_cost(
            info.width, info.height, player.parts, player.resizing
        )  # fmt: skip
        own = self.own_video_memory()
        return (max(video_memory, own or 0), ram)

    def plan(self, info, rows, cols):
        """How many tiles of this video fit, decoded at its own size and decoded at the
        tiles' size (None when it can't be: no NVIDIA card, or the video is no larger
        than the tiles), with the readings used: (full, resized, free video memory,
        available RAM, held)."""
        free_video_memory, available_ram = self.free_video_memory(), self.available_ram()
        held = self.held()
        if self.on_processor(info):
            # Every frame in RAM, as with no memory of its own; the card's memory isn't the limit.
            fit = resources.tiles_that_fit(info.width, info.height, None, available_ram, (0, held[1]))
            return fit, None, None, available_ram, (0, held[1])
        fit = lambda resized: resources.tiles_that_fit(  # noqa: E731
            info.width, info.height, free_video_memory, available_ram, held, resized
        )
        resizable = resources.can_resize() and decode_size(
            info.width, info.height, *self.player.grid_box(rows, cols)
        ) is not None  # fmt: skip
        return fit(False), fit(True) if resizable else None, free_video_memory, available_ram, held

    # The decoding speed, learned

    def decoder(self, info):
        """What decodes this video's tiles here: the graphics card, or the processor."""
        return "processor" if self.on_processor(info) else resources.gpu_id()

    def rate_key(self, info, decoder=None):
        if not info.codec:
            return None
        return f"guard/decode_rate/{decoder or self.decoder(info)}/{info.codec}"

    def processor_key(self, info):
        return f"guard/on_processor/{resources.gpu_id()}/{info.codec}" if info.codec else None

    def on_processor(self, info):
        """Whether this video's codec is known to decode on the processor here: the card
        doesn't decode it."""
        key = self.processor_key(info)
        return bool(key) and self.player.settings.value(key, False, type=bool)

    def decode_rate(self, info, decoder=None):
        """The megapixels a second this machine decodes of this video's codec (by its
        graphics card, or by the processor when the card doesn't), or None."""
        key = self.rate_key(info, decoder)
        rate = self.player.settings.value(key) if key else None
        try:
            return float(rate) if rate is not None else None
        except (TypeError, ValueError):
            return None

    def learn_rate(self, info, rate, only_more=False, decoder=None):
        key = self.rate_key(info, decoder)
        known = self.decode_rate(info, decoder)
        if key and rate > 0 and not (only_more and known is not None and known >= rate):
            self.player.settings.setValue(key, float(rate))

    def tiles_in_time(self, info):
        """How many tiles of this video the card decodes in time, or None when unknown."""
        rate = self.decode_rate(info)
        if rate is None or not info.fps or not info.width:
            return None
        return int(rate / (info.fps * megapixels(info)) + 1e-6)  # 11.9999… is 12

    def second_key(self, info):
        second = self.player.second
        return f"guard/second_fails/{second.id}/{info.codec}" if second and info.codec else None

    def second_tiles(self, info, rows, cols):
        """How many of rows × cols tiles of this video go to the second decoder: those the
        card doesn't decode in time, as many as the second decoder does (when known) and
        the idle cores carry (copying the frames). 0 without one, or for a codec it can't
        decode."""
        player = self.player
        second, parts = player.second, rows * cols
        if not self.enabled or second is None or info is None or not info.width or not info.codec:
            return 0
        if player.settings.value(self.second_key(info), False, type=bool):
            return 0
        in_time = self.tiles_in_time(info)
        if in_time is None or in_time >= parts:
            return 0
        tiles = parts - in_time
        rate = self.decode_rate(info, second.id)
        if rate is not None and info.fps:
            tiles = min(tiles, int(rate / (info.fps * megapixels(info)) + 1e-6))
        idle, own = self.cpu.sample()
        if idle is not None:
            # mosaic's own use comes back too: the tiles playing now stop for these.
            cores = idle + own - resources.CORES_LEFT
            tiles = min(tiles, int(max(cores, 0) / resources.second_tile_cores(info.width, info.height, info.fps)))
        return max(tiles, 0)

    def should_resize(self, info, rows, cols):
        """Whether to decode rows × cols tiles of this video at the tiles' size: only
        when they don't fit at the video's own size, and more of them fit so (seeking is
        slower, and small videos take more)."""
        if not self.enabled or info is None or not info.width:
            return False
        full, resized, *_ = self.plan(info, rows, cols)
        return full is not None and full < rows * cols and resized is not None and resized > full

    def fitting(self, info, rows, cols):
        """None if rows × cols tiles of this video fit; otherwise (the grid that fits or
        None, the text explaining why)."""
        if not self.enabled or not info.width or self.kept(info, rows * cols):
            return None
        full, resized, free_video_memory, available_ram, held = self.plan(info, rows, cols)
        in_time = self.tiles_in_time(info)
        second = self.second_tiles(info, rows, cols)
        if in_time is not None:
            in_time += second
        in_memory = None if full is None else max(full, resized or 0)
        if in_time is not None and in_time < rows * cols and (in_memory is None or in_time <= in_memory):
            decoder = "The processor" if self.on_processor(info) else "The graphics card"
            also = f" ({second} of them on the processor's graphics)" if second else ""
            text = (
                f"This video is {info.width}×{info.height} {info.codec.upper()} at {info.fps:.0f} "
                f"frames a second. {decoder} decodes about {in_time} tiles of it in time{also} "
                f"(as seen on this machine), and {rows}×{cols} has {rows * cols}.\n\nPast that, the "
                "tiles drop frames and stutter."
            )
            return resources.fitting_grid(max(in_time, 1), rows, cols), text
        if in_memory is None or in_memory >= rows * cols:
            return None
        tiles = in_memory
        need_video_memory, need_ram = resources.grid_cost(
            info.width, info.height, rows * cols, resized is not None and resized > full
        )  # fmt: skip
        if free_video_memory is not None and need_video_memory > free_video_memory + held[0]:
            need = (f"about {gib(need_video_memory)} of video memory, and "
                    f"{gib(free_video_memory + held[0])} is free")  # fmt: skip
        else:
            need = f"about {gib(need_ram)} of RAM, and {gib(available_ram + held[1])} can be used"
        if self.on_processor(info):
            text = (
                f"This video is {info.width}×{info.height} {info.codec.upper()}, which the graphics "
                f"card here doesn't decode: its tiles decode on the processor, with their frames in "
                f"RAM. At {rows}×{cols}, its {rows * cols} tiles need {need}.\n\nPast that, the RAM "
                "fills until the whole system freezes."
            )
        else:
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
        self.processor_checked = False
        self.decoder_noted = False
        self.quiet()

    def kept_now(self):
        info = self.player.video_info
        return info is not None and self.kept(info, self.player.parts)

    def quiet(self):
        """Tiles are starting (a seek, a resume): no judging their speed for a moment."""
        self.quiet_until = time.monotonic() + QUIET_AFTER_START
        self.last_drops = None
        self.slow_checks = 0
        self.samples = []

    def watch(self):
        player = self.player
        if not self.enabled:
            return
        self.cpu.sample()
        if self.question is not None:
            return
        if player.current is None or player.closing or player.video_info is None:
            return
        info = player.video_info
        if self.second_failed(info):
            return
        # The card's tiles: the second decoder's are watched by second_failed.
        hwdec = [
            h for n, (h, t) in enumerate(zip(player.hwdec[: player.parts], player.times))
            if h and t is not None and not player.on_second(n)
        ]  # fmt: skip
        if len(hwdec) == player.parts - player.second_tiles and not self.decoder_noted:
            self.decoder_noted = True  # once a video: noting reads the card's memory
            self.note_decoder(info, hwdec)
        if not self.watching:  # kept: only the speed is learned
            self.watch_speed()
            return
        available = self.available_ram()
        grown = self.process_ram() - self.ram_at_open
        if available is not None and available < LOW_RAM and grown > RAM_GROWTH:
            self.emergency(
                f"The tiles were filling the RAM: only {gib(available)} was left, and mosaic "
                f"had grown by {gib(grown)}. They were stopped before the system freezes."
            )
            return
        if hwdec and all(h == "no" for h in hwdec) and not self.processor_checked:
            self.processor_checked = True
            if self.processor_too_much(info, available, grown):
                return
        if "no" in hwdec and any(h != "no" for h in hwdec):
            fallen = hwdec.count("no")
            self.emergency(
                f"{fallen} of the {player.parts} tiles couldn't get video memory and decode on "
                "the processor instead, filling the RAM. They were stopped before the system "
                "freezes."
            )
            return
        self.watch_speed()

    def second_failed(self, info):
        """A tile on the second decoder decoding on the processor: it can't decode this
        codec. Remembered, and the video loaded again without it. Whether it was."""
        player = self.player
        first = player.parts - player.second_tiles
        if not any(player.hwdec[n] == "no" for n in range(first, player.parts)):
            return False
        key = self.second_key(info)
        if key:
            player.settings.setValue(key, True)
        print(f"mosaic: the processor's graphics don't decode {info.codec.upper()}: "
              "their tiles go back to the other decoder", file=sys.stderr)  # fmt: skip
        fraction = player.position() / player.chunk if player.chunk else 0.0
        player.reload(fraction)
        return True

    def note_decoder(self, info, hwdec):
        """Remembers whether the card decodes this codec: all the tiles on the processor
        with the card's memory not short (else it's memory, see watch), or none."""
        key = self.processor_key(info)
        if key is None:
            return
        if all(h == "no" for h in hwdec):
            free = self.free_video_memory()
            if free is None or free > resources.VIDEO_MEMORY_MARGIN + resources.tile_cost(info.width, info.height)[0]:
                self.player.settings.setValue(key, True)
        elif all(h != "no" for h in hwdec) and self.on_processor(info):
            self.player.settings.remove(key)

    def processor_too_much(self, info, available, grown):
        """All the tiles decode on the processor, their frames in RAM: if that many don't
        fit the RAM, stops them and asks for a grid that does. Whether it asked."""
        player = self.player
        if available is None:
            return False
        # The RAM the tiles took already comes back when they change grid.
        tiles = resources.tiles_that_fit(info.width, info.height, None, available + max(grown, 0))
        if tiles is None or tiles >= player.parts:
            return False
        self.emergency(
            f"The graphics card here doesn't decode this video's codec ({info.codec.upper()}): its "
            f"tiles decode on the processor, with their frames in RAM, and only about {tiles} of "
            "them fit. They were stopped before the system freezes.",
            tiles=max(tiles, 1),
        )
        return True

    def watch_speed(self):
        """Every check, the share of frames missed since the last one, and the frames each
        decoder decoded: too many missed for SLOW_CHECKS checks, and the grid pauses and
        asks; few, and the decoding speeds seen are learned, when more than known. Missed:
        dropped, or late, the tiles playing slower than real time (mpv slows down rather
        than drop frames when it has no sound device to keep time with)."""
        player = self.player
        info = player.video_info
        playing = player.playing and not player.seeking and player.mosaic.zoomed is None
        if not playing or not info.fps or time.monotonic() < self.quiet_until:
            self.last_drops = None
            self.slow_checks = 0
            self.samples = []
            return
        now = time.monotonic()
        times = player.times[: player.parts]
        # For each decoder, the frames its tiles went through, and those dropped: by the
        # output (decoded, not shown) and by the decoder (not even decoded).
        counts = {}
        for n, (t, (output, decoder_drops)) in enumerate(zip(times, player.drop_counts[: player.parts])):
            c = counts.setdefault(self.tile_decoder(n), [0, 0.0, 0, 0])
            c[0] += 1
            c[1] += (t or 0.0) * info.fps
            c[2] += output or 0
            c[3] += decoder_drops or 0
        if self.last_drops is not None and None not in times and counts.keys() == self.last_drops[1].keys():
            then, before = self.last_drops
            elapsed = now - then
            groups, shown_all = {}, 0.0
            for decoder, (tiles, passed, output, dropped) in counts.items():
                _, passed_before, output_before, dropped_before = before[decoder]
                decoded = (passed - passed_before) - (dropped - dropped_before)
                shown = decoded - (output - output_before)
                shown_all += shown
                # (tiles, frames decoded a second, share missed)
                groups[decoder] = (tiles, decoded / elapsed, 1 - shown / max(info.fps * tiles * elapsed, 1))
            share = min(max(1 - shown_all / max(info.fps * player.parts * elapsed, 1), 0.0), 1.0)
            if all(0 <= rate <= 4 * info.fps * tiles for tiles, rate, _ in groups.values()):  # not across a jump
                self.samples = [*self.samples, (share, groups)][-SLOW_CHECKS:]
            self.slow_checks = self.slow_checks + 1 if share > SLOW_DROPS else 0
            if self.slow_checks >= SLOW_CHECKS:
                self.slow_checks = 0
                self.too_slow(share)
                return
            if len(self.samples) == SLOW_CHECKS and all(sh <= SMOOTH_DROPS for sh, _ in self.samples):
                for decoder, (_, rate, _) in self.mean_groups().items():
                    if decoder:
                        self.learn_rate(info, rate * megapixels(info), only_more=True, decoder=decoder)
        self.last_drops = (now, {d: tuple(c) for d, c in counts.items()})

    def tile_decoder(self, n):
        """What decodes tile n: the second decoder, the processor or the card (their ids,
        as their speeds are learned under), or None when unknown or fallen back."""
        player = self.player
        h = player.hwdec[n]
        if player.on_second(n):
            return player.second.id if h and h != "no" else None
        if not h:
            return None
        if h == "no":
            # The card's tiles all on the processor: it doesn't decode the codec. Some
            # only: they fell back (their speed is neither's).
            card = player.hwdec[: player.parts - player.second_tiles]
            return "processor" if all(x == "no" for x in card) else None
        return resources.gpu_id()

    def mean_groups(self):
        """{decoder: (tiles, frames decoded a second, share missed)} over the samples."""
        groups = {}
        for _, sample in self.samples:
            for decoder, (tiles, rate, missed) in sample.items():
                groups.setdefault(decoder, []).append((tiles, rate, missed))
        return {
            d: (v[0][0], sum(r for _, r, _ in v) / len(v), sum(m for _, _, m in v) / len(v))
            for d, v in groups.items()
        }

    def too_slow(self, share):
        """The tiles can't keep up. A decoder whose tiles missed too many frames decodes
        what they still decoded: that is learned, and it keeps as many tiles as that
        decodes in time; a decoder whose tiles kept up keeps them all."""
        player = self.player
        info = player.video_info
        rows, cols = player.rows, player.cols
        groups = self.mean_groups()
        if groups and info.fps:
            tiles = 0
            for decoder, (count, rate, missed) in groups.items():
                if missed > SLOW_DROPS:
                    if decoder:
                        self.learn_rate(info, rate * megapixels(info), decoder=decoder)
                    tiles += int(rate / info.fps + 1e-6)
                else:
                    tiles += count
        else:
            tiles = int(player.parts * (1 - min(share, 0.95)))
        tiles = max(tiles, 1)
        self.samples = []
        if not self.watching:  # kept: learned, not asked
            return
        player.set_playing(False)
        suggested = resources.fitting_grid(tiles, rows, cols) if tiles < player.parts else None
        text = (
            f"The tiles can't keep up: about {share:.0%} of the frames are dropped or late. "
            "The grid is paused."
        )
        self.ask(text, suggested, (rows, cols), info, self.answer_slow)

    def answer_slow(self, grid):
        if grid is not None:
            self.player.set_grid(*grid, check=False)
        self.player.set_playing(True)

    def emergency(self, text, tiles=None):
        """Stops every tile to give their memory back, then asks for a smaller grid: of
        tiles, or as many as the memory fits."""
        player = self.player
        fraction = player.position() / player.chunk if player.chunk else 0.0
        player.stop_tiles()
        rows, cols = player.rows, player.cols
        info = player.video_info
        # The readings don't show yet the memory the stopped tiles are giving back.
        held = resources.grid_cost(info.width, info.height, player.parts, player.resizing)
        tiles = tiles or max(
            (resources.tiles_that_fit(info.width, info.height, self.free_video_memory(),
                                      self.available_ram(), held, resized) or 0)
            for resized in ((False, True) if resources.can_resize() else (False,))
        ) or None  # fmt: skip
        if tiles is None or tiles >= player.parts:
            tiles = player.parts // 2
        tiles = max(tiles, 1)
        suggested = resources.fitting_grid(tiles, rows, cols)

        def go(grid):
            player.reload(fraction, grid)

        print(f"mosaic: {text}", file=sys.stderr)
        self.ask(text, suggested, (rows, cols), info, go)
