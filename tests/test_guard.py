"""The guard asking for a smaller grid when the machine can't take it, with readings
of free memory made up by the tests (the real ones vary)."""

import pytest

from mosaic import resources
from mosaic.media import VideoInfo
from mosaic.resources import fitting_grid, tile_cost, tiles_that_fit
from mosaic.testing import landed, wait, wait_until
from mosaic.tiles import decode_size


@pytest.mark.parametrize(
    "tiles, grid, expected",
    [(25, (5, 5), (5, 5)), (15, (5, 5), (3, 5)), (7, (5, 5), (2, 3)), (6, (1, 2), (2, 3)),
     (1, (4, 4), (1, 1)), (0, (4, 4), None), (40, (3, 8), (3, 8)), (12, (3, 8), (2, 6))],
)  # fmt: skip
def test_the_grid_that_fits_keeps_the_shape(tiles, grid, expected):
    assert fitting_grid(tiles, *grid) == expected


def test_a_4k_tile_costs_about_twice_as_much_decoded_at_the_tile_size():
    hd, _ = tile_cost(1920, 1080)
    uhd, _ = tile_cost(3840, 2160)
    small, _ = tile_cost(3840, 2160, resized=True)
    assert 300 < hd < 380 and 850 < uhd < 1000 and 420 < small < 500
    assert tile_cost(640, 360, resized=True)[0] > tile_cost(640, 360)[0]  # small videos: more


def test_what_fits():
    vram, _ = tile_cost(3840, 2160)
    # 7000 MiB free: 8 tiles of 4K, far from 25.
    assert tiles_that_fit(3840, 2160, 7000, 20000) == int((7000 - resources.VIDEO_MEMORY_MARGIN) // vram)
    # What the tiles hold now comes back when they change video.
    assert tiles_that_fit(3840, 2160, 1000, 20000, held=(6000, 0)) == tiles_that_fit(3840, 2160, 7000, 20000)
    # Without memory of its own, the card's frames are in RAM.
    assert tiles_that_fit(1920, 1080, None, 6000) == int((6000 - resources.RAM_MARGIN) // sum(tile_cost(1920, 1080)))
    assert tiles_that_fit(1920, 1080, None, None) is None
    assert tiles_that_fit(1920, 1080, 100, 100) == 0


@pytest.fixture
def guard(player):
    """The guard on, with a little free video memory: at 640×360, the 16 tiles shown
    plus 500 MiB fit 15 tiles."""
    g = player.guard
    g.enabled = True
    g.timer.stop()  # the tests call watch() themselves
    second = player.second
    player.second = None  # this machine's processor graphics and idle cores vary: see second_decoder
    g.free_video_memory = lambda: 500
    g.own_video_memory = lambda: None  # the estimate of what the tiles hold
    g.available_ram = lambda: 20000
    g.process_ram = lambda: 1000
    player.settings.remove("guard/kept")
    player.settings.remove("guard/decode_rate")
    player.settings.remove("guard/on_processor")
    yield g
    g.close_question()
    g.enabled = False
    g.timer.start()
    g.free_video_memory = resources.free_video_memory
    g.own_video_memory = resources.own_video_memory
    g.available_ram = resources.available_ram
    g.process_ram = resources.process_ram
    g.cpu = resources.CpuMeter()
    player.second = second
    player.settings.remove("guard/kept")
    player.settings.remove("guard/decode_rate")
    player.settings.remove("guard/on_processor")


def test_a_grid_too_large_asks_for_one_that_fits(player, guard):
    player.set_grid(5, 5)
    assert guard.question is not None
    assert (player.rows, player.cols) == (4, 4)  # nothing changes before the answer
    assert "640×360" in guard.question.text() and "video memory" in guard.question.text()
    assert guard.question_buttons["use"].text() == "Use 3×5"
    guard.answer("use")
    landed(player)
    assert (player.rows, player.cols) == (3, 5)
    assert guard.question is None


def test_cancelling_keeps_the_grid(player, guard):
    player.set_grid(5, 5)
    guard.answer("cancel")
    assert (player.rows, player.cols) == (4, 4)
    assert player.grid_button.text() == "4×4"


def test_keeping_a_grid_too_large_is_remembered(player, guard):
    player.set_grid(5, 5)
    guard.answer("keep")
    landed(player)
    assert (player.rows, player.cols) == (5, 5)
    assert not guard.watching  # going on regardless: not watched any more
    player.set_grid(4, 4)
    landed(player)
    player.set_grid(5, 5)  # the same size and parts: not asked again
    assert guard.question is None and (player.rows, player.cols) == (5, 5)


def test_opening_a_video_too_large_asks_first(player, guard):
    item = player.playlist.item(0)
    player.open_item(item, playing=False)
    assert guard.question is not None
    guard.answer("use")
    landed(player)
    assert (player.rows, player.cols) == (3, 5) and player.current is item


def test_the_tiles_memory_counts_after_the_playing_video_goes(player, guard):
    # Removing or deleting the video playing leaves no current video, but the tiles
    # keep its memory until they open the next one, which then gets it: with it, 17
    # tiles fit; without, 1.
    vram, _ = tile_cost(640, 360)
    guard.free_video_memory = lambda: int(resources.VIDEO_MEMORY_MARGIN + vram)
    player.current = None
    player.open_item(player.playlist.item(0), playing=False)
    assert guard.question is None
    landed(player)


def test_the_video_memory_mosaic_holds_is_read_when_the_driver_tells(player, guard):
    estimate = resources.grid_cost(640, 360, 16)[0]
    guard.own_video_memory = lambda: 0  # the driver counts only the decoders: the estimate stays
    assert guard.held()[0] == estimate
    vram, _ = tile_cost(640, 360)
    guard.own_video_memory = lambda: int(25 * vram + resources.VIDEO_MEMORY_MARGIN)
    assert guard.held()[0] > estimate
    player.set_grid(5, 5)
    assert guard.question is None
    landed(player)


@pytest.mark.parametrize(
    "video, box, expected",
    [((3840, 2160), (480, 270), (480, 270)), ((3840, 2160), (640, 270), (480, 270)),
     ((1920, 1080), (1920, 1080), None), ((1920, 1080), (1800, 1080), None),
     ((1920, 1080), (1600, 1080), (1600, 900)),
     ((720, 540), (480, 270), (360, 270)), ((1080, 1920), (480, 270), (152, 270)), ((0, 0), (480, 270), None)],
)  # fmt: skip
def test_a_video_is_decoded_at_the_tile_size_only_when_much_larger(video, box, expected):
    assert decode_size(*video, *box) == expected


def test_tiles_are_decoded_smaller_only_when_the_grid_wouldnt_fit_otherwise(player, guard, monkeypatch):
    monkeypatch.setattr(resources, "can_resize", lambda: True)
    uhd = VideoInfo(100.0, 3840, 2160, 30.0)
    full, _ = tile_cost(3840, 2160)
    resized, _ = tile_cost(3840, 2160, resized=True)
    player.loaded_info = None  # nothing held
    try:
        # Room for 16 at full size: decoded at full size, seeking faster.
        guard.free_video_memory = lambda: int(resources.VIDEO_MEMORY_MARGIN + 16 * full) + 1
        assert not guard.should_resize(uhd, 4, 4)
        # Room for 8 at full size, 16 smaller: smaller, and the guard doesn't ask.
        guard.free_video_memory = lambda: int(resources.VIDEO_MEMORY_MARGIN + 16 * resized) + 1
        assert guard.should_resize(uhd, 4, 4)
        assert guard.fitting(uhd, 4, 4) is None
        # Not even so: it asks, offering what fits decoded smaller.
        guard.free_video_memory = lambda: int(resources.VIDEO_MEMORY_MARGIN + 12 * resized) + 1
        assert guard.fitting(uhd, 4, 4)[0] == (3, 4)
        # No NVIDIA card: never smaller.
        monkeypatch.setattr(resources, "can_resize", lambda: False)
        guard.free_video_memory = lambda: int(resources.VIDEO_MEMORY_MARGIN + 16 * resized) + 1
        assert not guard.should_resize(uhd, 4, 4)
        # Small videos take more decoded smaller: never.
        monkeypatch.setattr(resources, "can_resize", lambda: True)
        guard.free_video_memory = lambda: 600
        assert not guard.should_resize(VideoInfo(100.0, 640, 360, 30.0), 4, 4)
    finally:
        player.loaded_info = player.video_info


def test_resized_tiles_decode_at_full_size_while_enlarged(player, guard, monkeypatch):
    if not resources.can_resize():
        pytest.skip("needs an NVIDIA card")
    monkeypatch.setattr(guard, "should_resize", lambda *_: True)
    try:
        player.reload(0.0)
        wait_until(lambda: player.hwdec[0] == "cuda-copy", 10, "not decoded by the resizing decoder")
        landed(player)
        assert player.decoded_sizes[:16] == [(480, 270)] * 16  # the hidden screen is 1920×1080
        player.zoom(2)
        assert player.decoded_sizes[2] == (640, 360)  # the video's own: smaller than the screen
        player.seek_zoomed(1.5)
        wait_until(lambda: abs(player.zoomed_position() - 1.5) < 0.05, 10, "the enlarged tile didn't seek")
        player.zoom(None)
        assert player.decoded_sizes[2] == (480, 270)
        landed(player)
    finally:
        monkeypatch.undo()
        player.reload(0.0)
        landed(player)
    assert player.decoded_sizes[:16] == [None] * 16 and not player.resizing


def test_own_video_memory_reads_a_number_or_nothing():
    own = resources.own_video_memory()
    assert own is None or own >= 0


def test_running_out_of_ram_stops_the_tiles(player, guard):
    guard.opened()
    guard.available_ram = lambda: 100
    guard.process_ram = lambda: guard.ram_at_open + 3000
    player.set_playing(True)
    guard.watch()
    assert guard.question is not None and "RAM" in guard.question.text()
    assert not player.playing
    wait_until(lambda: all(t is None for t in player.times[: player.parts]), 5, "the tiles didn't stop")
    guard.available_ram = lambda: 20000
    guard.answer("use")
    landed(player)
    assert player.parts < 16 and player.playing


def test_tiles_decoding_on_the_processor_stop_the_grid(player, guard):
    guard.opened()
    wait_until(lambda: all(player.hwdec[: player.parts]), 5, "no decoder reported")
    if player.hwdec[0] == "no":
        pytest.skip("no hardware decoding here")
    player.hwdec[3] = "no"
    guard.watch()
    assert guard.question is not None
    assert guard.question.text().startswith("1 of the 16 tiles")
    guard.answer("keep")
    landed(player)
    assert player.parts == 16 and not guard.watching


def test_dropping_frames_pauses_and_asks(player, guard):
    guard.opened()
    player.set_playing(True)
    guard.quiet_until = 0.0
    for _ in range(resources_checks() + 1):
        for counts in player.drop_counts[: player.parts]:
            counts[0] += 30  # 30 frames a tile, at 30 fps, every 0.3 s or so: most of them
        guard.watch()
        wait(0.3)
    assert guard.question is not None and "can't keep up" in guard.question.text()
    assert not player.playing
    guard.answer("keep")
    assert player.playing


def test_a_grid_too_slow_is_offered_what_the_card_decoded(player, guard):
    # The 16 tiles decoded 120 frames a second in all: 4 tiles' worth at 30 fps.
    guard.free_video_memory = lambda: 20000  # memory isn't what limits here
    guard.opened()
    player.set_playing(True)
    guard.samples = [(0.7, {resources.gpu_id(): (16, 120.0, 0.7)})] * 3
    guard.too_slow(0.7)
    assert "can't keep up" in guard.question.text()
    assert guard.question_buttons["use"].text() == "Use 2×2"
    guard.answer("keep")
    # Learned: 120 frames of 640×360 a second, for H.264.
    assert guard.decode_rate(player.video_info) == pytest.approx(120 * 0.2304, abs=0.1)
    assert guard.tiles_in_time(player.video_info) == 4


def test_a_grid_known_too_slow_asks_before_it_plays(player, guard):
    guard.free_video_memory = lambda: 20000
    guard.learn_rate(player.video_info, 6 * 30 * 0.2304)  # 6 tiles in time
    player.open_item(player.playlist.item(0), playing=False)
    text = guard.question.text()
    assert "640×360 H264 at 30 frames a second" in text and "about 6 tiles" in text
    assert guard.question_buttons["use"].text() == "Use 2×3"
    guard.answer("use")
    landed(player)
    assert (player.rows, player.cols) == (2, 3)


def test_the_tighter_of_speed_and_memory_is_offered(player, guard):
    # Memory: 15 tiles fit (see the fixture). Speed: 20 in time, so memory limits.
    guard.learn_rate(player.video_info, 20 * 30 * 0.2304)
    player.set_grid(5, 5)
    assert "video memory" in guard.question.text() and guard.question_buttons["use"].text() == "Use 3×5"
    guard.answer("cancel")
    # Speed: 12 in time, fewer than memory allows.
    guard.learn_rate(player.video_info, 12 * 30 * 0.2304)
    player.set_grid(5, 5)
    assert "about 12 tiles" in guard.question.text() and guard.question_buttons["use"].text() == "Use 3×4"
    guard.answer("cancel")


def test_a_grid_playing_smoothly_teaches_its_speed(player, guard):
    guard.free_video_memory = lambda: 20000
    guard.learn_rate(player.video_info, 1.0)  # far too little: the tiles show better
    guard.opened()
    player.set_playing(True)
    guard.quiet_until = 0.0
    for _ in range(resources_checks() + 2):
        guard.watch()
        wait(0.4)
    # 16 tiles of 640×360 at 30 fps: about 110 megapixels a second, never less learned.
    assert guard.decode_rate(player.video_info) > 80
    assert guard.question is None
    rate = guard.decode_rate(player.video_info)
    guard.learn_rate(player.video_info, 5.0, only_more=True)
    assert guard.decode_rate(player.video_info) == rate


def test_speeds_are_learned_for_each_graphics_card(player, guard, monkeypatch):
    monkeypatch.setattr(resources, "gpu_id", lambda: "card-A")
    guard.learn_rate(player.video_info, 50.0)
    assert guard.decode_rate(player.video_info) == 50.0
    monkeypatch.setattr(resources, "gpu_id", lambda: "card-B")  # another card: unknown
    assert guard.decode_rate(player.video_info) is None


def test_a_kept_grid_still_learns_its_speed(player, guard):
    """After "Keep", the guard doesn't ask any more, but learns: a speed learned too low,
    on a machine busy then, rises when the grid plays smoothly."""
    guard.free_video_memory = lambda: 20000
    guard.learn_rate(player.video_info, 1.0)
    guard.opened()
    guard.watching = False  # as after "Keep"
    player.set_playing(True)
    guard.quiet_until = 0.0
    for _ in range(resources_checks() + 2):
        guard.watch()
        wait(0.4)
    assert guard.decode_rate(player.video_info) > 80 and guard.question is None
    # Too slow while kept: learned, neither paused nor asked.
    guard.samples = [(0.7, {resources.gpu_id(): (16, 120.0, 0.7)})] * 3
    guard.too_slow(0.7)
    assert guard.question is None and player.playing
    assert guard.decode_rate(player.video_info) == pytest.approx(120 * 0.2304, abs=0.1)


def all_on_processor(player):
    wait_until(lambda: None not in player.times[: player.parts], 5, "no times")
    player.hwdec[: player.parts] = ["no"] * player.parts


def test_a_codec_the_card_cant_decode_is_estimated_on_the_processor(player, guard):
    guard.free_video_memory = lambda: 20000  # the card's memory isn't short: it's the codec
    guard.opened()
    all_on_processor(player)
    guard.watch()
    assert guard.question is None  # the 16 tiles fit the RAM (20 GB)
    assert guard.on_processor(player.video_info) and guard.decoder(player.video_info) == "processor"
    # Opening it again: every frame in RAM, counted so, with what the tiles hold given
    # back. RAM for 11.
    per_tile = sum(tile_cost(640, 360))
    held = resources.grid_cost(640, 360, 16)[1]
    guard.available_ram = lambda: int(resources.RAM_MARGIN + 11 * per_tile - held) + 1
    player.open_item(player.playlist.item(0), playing=False)
    text = guard.question.text()
    assert "H264, which the graphics card here doesn't decode" in text and "RAM" in text
    assert guard.question_buttons["use"].text() == "Use 3×3"
    guard.answer("keep")
    landed(player)
    # Decoded by the card again (another driver, say): forgotten.
    guard.opened()
    guard.watch()
    assert not guard.on_processor(player.video_info)


def test_tiles_all_on_the_processor_beyond_the_ram_stop_the_grid(player, guard):
    guard.free_video_memory = lambda: 20000
    per_tile = sum(tile_cost(640, 360))
    guard.available_ram = lambda: int(resources.RAM_MARGIN + 6 * per_tile) + 1
    guard.process_ram = lambda: 1000  # the tiles haven't grown yet
    guard.opened()
    all_on_processor(player)
    guard.watch()
    text = guard.question.text()
    assert text.startswith("The graphics card here doesn't decode this video's codec (H264)")
    assert guard.question_buttons["use"].text() == "Use 2×3"
    guard.answer("use")
    landed(player)
    assert (player.rows, player.cols) == (2, 3)


class Cores:
    """A processor meter that reads what the test says: (idle cores, mosaic's own)."""

    def __init__(self, idle, own=0.0):
        self.idle, self.own = idle, own

    def sample(self):
        return self.idle, self.own


SECOND = resources.SecondDecoder("/dev/dri/renderD128", "iHD", "8086:3e98")


def test_the_tiles_the_card_cant_decode_in_time_go_to_the_second_decoder(player, guard):
    guard.free_video_memory = lambda: 20000
    player.second = SECOND
    info = player.video_info  # 640×360 at 30 fps: a tile is 6.9 megapixels a second
    guard.learn_rate(info, 6 * 30 * 0.2304)  # the card: 6 tiles in time
    per_tile = resources.second_tile_cores(640, 360, 30)
    guard.cpu = Cores(idle=resources.CORES_LEFT + 4.5 * per_tile)  # cores for 4 more
    assert guard.second_tiles(info, 4, 4) == 4
    guard.learn_rate(info, 3 * 30 * 0.2304, decoder=SECOND.id)  # it decodes 3 in time
    assert guard.second_tiles(info, 4, 4) == 3
    assert guard.second_tiles(info, 2, 3) == 0  # the card decodes 6 in time
    guard.cpu = Cores(idle=0.0, own=resources.CORES_LEFT + 2.5 * per_tile)  # mosaic's own cores come back
    assert guard.second_tiles(info, 4, 4) == 2
    guard.cpu = Cores(idle=0.0)  # busy: none
    assert guard.second_tiles(info, 4, 4) == 0
    # Asked before playing: the card's 6, and 2 on the processor's graphics.
    guard.cpu = Cores(idle=resources.CORES_LEFT + 2.5 * per_tile)
    player.set_grid(4, 4) if (player.rows, player.cols) != (4, 4) else None
    fit = guard.fitting(info, 4, 4)
    assert "about 8 tiles of it in time (2 of them on the processor's graphics)" in fit[1]
    assert fit[0] == (2, 4)
    # No second decoder, or a codec it can't decode: none.
    player.settings.setValue(guard.second_key(info), True)
    assert guard.second_tiles(info, 4, 4) == 0
    player.second = None
    assert guard.second_tiles(info, 4, 4) == 0


def test_each_decoder_keeps_the_tiles_it_decodes_in_time(player, guard):
    """Too slow: the card's tiles missed most frames, the second decoder's kept up. The
    card keeps what it decoded in time, the second decoder all its tiles."""
    guard.free_video_memory = lambda: 20000
    player.second = SECOND
    guard.opened()
    player.set_playing(True)
    guard.samples = [(0.5, {resources.gpu_id(): (12, 180.0, 0.5), SECOND.id: (4, 120.0, 0.0)})] * 3
    guard.too_slow(0.5)
    assert guard.question_buttons["use"].text() == "Use 3×3"  # 6 + 4 tiles, in a square
    guard.answer("keep")
    info = player.video_info
    assert guard.decode_rate(info) == pytest.approx(180 * 0.2304, abs=0.1)
    assert guard.decode_rate(info, SECOND.id) is None  # it kept up: its speed isn't known


def resources_checks():
    from mosaic.guard import SLOW_CHECKS

    return SLOW_CHECKS
