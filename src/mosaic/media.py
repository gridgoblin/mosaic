"""Video files, times and fingerprints."""

import json
import os
import re
import struct
import subprocess
import sys
from typing import NamedTuple

VIDEO_EXTENSIONS = {
    ".3gp", ".asf", ".avi", ".divx", ".f4v", ".flv", ".m2ts", ".m4v", ".mk3d",
    ".mkv", ".mov", ".mp4", ".mpeg", ".mpg", ".mts", ".mxf", ".ogm", ".ogv",
    ".rm", ".rmvb", ".ts", ".vob", ".webm", ".wmv",
}  # fmt: skip


class VideoInfo(NamedTuple):
    duration: float
    width: int  # 0 when unknown
    height: int
    fps: float  # 0.0 when unknown
    codec: str = ""  # ffprobe's name, such as "h264" or "hevc"; "" when unknown


def probe_video(path):
    """A video's duration, frame size and frame rate; raises ValueError for a file
    without video."""
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_type,codec_name,width,height,avg_frame_rate:format=duration",
            "-of", "json", path,
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout  # fmt: skip
    info = json.loads(out)
    if not info.get("streams"):
        raise ValueError("no video stream")
    stream = info["streams"][0]
    try:
        num, _, den = stream.get("avg_frame_rate", "0/1").partition("/")
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    return VideoInfo(
        float(info["format"]["duration"]), int(stream.get("width") or 0), int(stream.get("height") or 0), fps,
        stream.get("codec_name", ""),
    )  # fmt: skip


def probe_duration(path):
    """The duration of a video; raises ValueError for a file without video."""
    return probe_video(path).duration


def move_to_trash(path):
    """Moves a file to the system trash, where it can be recovered; False if it can't."""
    from PySide6.QtCore import QFile

    return QFile.moveToTrash(path)


def file_size(path):
    """A file's size in bytes, 0 if it can't be read."""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def size_text(size):
    """"812.0 KB", "1.4 GB": a size in bytes, for people."""
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if size < 1000 or unit == "TB":
            break
        size /= 1000
    return f"{size} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"


def clock(seconds):
    seconds = max(0, int(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m:02}:{s:02}"


def clock_precise(seconds):
    """A time to a tenth of a second, as 1:23.4."""
    whole, tenth = divmod(round(max(0.0, seconds) * 10), 10)
    return f"{clock(whole)}.{tenth}"


def parse_clock(text):
    """Seconds from 83.4, 1:23.4 or 0:01:23.4; raises ValueError."""
    fields = text.strip().split(":")
    if not 1 <= len(fields) <= 3:
        raise ValueError(text)
    seconds = 0.0
    for field in fields:
        value = float(field)
        if not value >= 0:  # also refuses nan
            raise ValueError(text)
        seconds = seconds * 60 + value
    return seconds


def oshash(path):
    """The OpenSubtitles hash, a fingerprint many video tools identify files by: the
    file size plus the sums of the first and last 64 KiB, as little-endian 64-bit numbers."""
    size = os.path.getsize(path)
    block = 64 * 1024
    total = size
    with open(path, "rb") as f:
        for offset in (0, max(0, size - block)):
            f.seek(offset)
            data = f.read(block)
            data = data[: len(data) // 8 * 8]
            total += sum(struct.unpack(f"<{len(data) // 8}Q", data))
    return f"{total & 0xFFFFFFFFFFFFFFFF:016x}"


def natural_key(path):
    """Sorts "Episode 2" before "Episode 10"."""
    name = os.path.basename(path).lower()
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def is_video(path):
    return os.path.splitext(path)[1].lower() in VIDEO_EXTENSIONS


def expand(paths):
    """The videos among the files given, and those directly inside the folders given
    (not in their subfolders)."""
    videos = []
    for path in paths:
        path = os.path.abspath(path)
        if os.path.isdir(path):
            found = [
                os.path.join(path, name)
                for name in os.listdir(path)
                if is_video(name) and os.path.isfile(os.path.join(path, name))
            ]
            videos.extend(sorted(found, key=natural_key))
        elif os.path.isfile(path) and is_video(path):
            videos.append(path)
        elif os.path.isfile(path):
            print(f"mosaic: {path}: not a video, skipped", file=sys.stderr)
        else:
            print(f"mosaic: {path}: no such file or folder", file=sys.stderr)
    return videos
