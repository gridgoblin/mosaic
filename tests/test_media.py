import struct

import pytest

from mosaic.media import clock, clock_precise, expand, oshash, parse_clock
from mosaic.tiles import MAX_PARTS, grid_shape, parse_grid


@pytest.mark.parametrize(
    "seconds, text", [(0, "00:00"), (59.9, "00:59"), (83.4, "01:23"), (3600, "1:00:00"), (-5, "00:00")]
)
def test_clock(seconds, text):
    assert clock(seconds) == text


@pytest.mark.parametrize("seconds, text", [(83.44, "01:23.4"), (83.46, "01:23.5"), (59.96, "01:00.0")])
def test_clock_precise(seconds, text):
    assert clock_precise(seconds) == text


@pytest.mark.parametrize(
    "text, seconds", [("83.4", 83.4), ("1:23.4", 83.4), ("0:01:23.4", 83.4), (" 2:00 ", 120.0)]
)
def test_parse_clock(text, seconds):
    assert parse_clock(text) == pytest.approx(seconds)


@pytest.mark.parametrize("text", ["", "abc", "1:2:3:4", "-5", "nan", "1:-2"])
def test_parse_clock_refuses(text):
    with pytest.raises(ValueError):
        parse_clock(text)


def test_oshash_is_the_size_plus_the_sums_of_both_ends(tmp_path):
    zeros = tmp_path / "zeros.mkv"
    zeros.write_bytes(bytes(200_000))
    assert oshash(zeros) == f"{200_000:016x}"
    marked = tmp_path / "marked.mkv"
    data = bytearray(200_000)
    data[0:8] = struct.pack("<Q", 1)  # in the first 64 KiB
    data[-8:] = struct.pack("<Q", 2)  # in the last 64 KiB
    marked.write_bytes(bytes(data))
    assert oshash(marked) == f"{200_000 + 3:016x}"


def test_oshash_of_a_small_file_counts_it_twice_and_wraps_at_64_bits(tmp_path):
    # Under 64 KiB, the first and last 64 KiB are the whole file, as other tools compute it.
    path = tmp_path / "small.mkv"
    path.write_bytes(struct.pack("<Q", 2**64 - 1) + bytes(8))
    assert oshash(path) == f"{(16 + 2 * (2**64 - 1)) % 2**64:016x}"


def test_expand_takes_folders_without_subfolders_in_natural_order(tmp_path):
    folder = tmp_path / "Series"
    (folder / "Extras").mkdir(parents=True)
    for name in ("Episode 10.mkv", "Episode 2.mp4", "notes.txt", "Extras/Making of.mkv"):
        (folder / name).write_bytes(b"")
    single = tmp_path / "film.MOV"
    single.write_bytes(b"")
    found = expand([str(single), str(folder), str(tmp_path / "missing.mkv")])
    assert [p.split("/")[-1] for p in found] == ["film.MOV", "Episode 2.mp4", "Episode 10.mkv"]


@pytest.mark.parametrize("text, grid", [("3x5", (3, 5)), ("4 × 6", (4, 6)), ("5*5", (5, 5)), ("1X1", (1, 1))])
def test_parse_grid(text, grid):
    assert parse_grid(text) == grid


@pytest.mark.parametrize("text", ["", "3", "3x", "0x4", "6x5", "x5", "3x5x2"])
def test_parse_grid_refuses(text):
    with pytest.raises(ValueError):
        parse_grid(text)


def test_grid_shape_is_wider_than_tall_and_fits():
    for parts in range(1, MAX_PARTS + 1):
        rows, cols = grid_shape(parts)
        assert rows * cols >= parts and cols >= rows
    assert grid_shape(16) == (4, 4)
    assert grid_shape(12) == (3, 4)
