"""What a grid of tiles costs the machine, what the machine has free, and the largest
grid that fits.

Every tile decodes its part on the graphics card, which keeps a pool of frames in
video memory. When a grid needs more video memory than is free, the tiles that
can't get any fall back to decoding on the processor, with their frames in RAM: a
grid of large videos (4K at 5×5) then fills the RAM within a minute, and the whole
system freezes until the kernel kills mosaic. These estimates let mosaic ask for a
smaller grid before that happens.
"""

import glob
import math
import os
import subprocess

from .tiles import MAX_PARTS

# Measured per tile while playing, with hardware decoding (an RTX 2080, mpv 0.41): a
# fixed part, plus a part that grows with the video's frame size, in MiB per
# megapixel. Decoded at its own size, a 1920×1080 tile takes about 340 MiB of video
# memory, a 3840×2160 one about 920 MiB. Decoded smaller (see tiles.decode_size), the
# card keeps only the decoder's own frames at full size: a 4K tile takes about 460
# MiB, but a small video takes more than at its own size, and seeking is about twice
# as slow. So tiles are decoded smaller only when the grid wouldn't fit otherwise.
TILE_VIDEO_MEMORY = (150, 93)
RESIZED_TILE_VIDEO_MEMORY = (240, 27)
TILE_RAM = (200, 20)
# Left free: video memory for the desktop and the window's own buffers, and RAM for
# everything else running.
VIDEO_MEMORY_MARGIN = 512
RAM_MARGIN = 2048


def tile_cost(width, height, resized=False):
    """The video memory and RAM (MiB) that one tile of a width × height video takes,
    decoded at its own size or (resized) at the tile's."""
    megapixels = width * height / 1e6
    video_memory = RESIZED_TILE_VIDEO_MEMORY if resized else TILE_VIDEO_MEMORY
    return (
        video_memory[0] + video_memory[1] * megapixels,
        TILE_RAM[0] + TILE_RAM[1] * megapixels,
    )


def can_resize():
    """Whether tiles can be decoded smaller than their video: with an NVIDIA card,
    whose decoder resizes (see tiles.RESIZING_HWDEC)."""
    global _nvidia
    if _nvidia is None:
        try:
            subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=3, check=True)
            _nvidia = True
        except (OSError, subprocess.SubprocessError):
            _nvidia = False
    return _nvidia


_nvidia = None
_gpu = None


def gpu_id():
    """A name for the graphics card decoding, to learn its speeds under: the NVIDIA
    card's model, or the PCI ids of the others ("1002:731f"); "unknown" without one."""
    global _gpu
    if _gpu is None:
        names = []
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=3, check=True,
            ).stdout  # fmt: skip
            names = [out.splitlines()[0].strip()] if out.strip() else []
        except (OSError, subprocess.SubprocessError):
            pass
        if not names:
            for device in sorted(glob.glob("/sys/class/drm/card[0-9]*/device")):
                try:
                    with open(f"{device}/vendor") as v, open(f"{device}/device") as d:
                        names.append(f"{v.read().strip()[2:]}:{d.read().strip()[2:]}")
                except OSError:
                    continue
        name = "+".join(dict.fromkeys(names)) or "unknown"
        _gpu = "".join(c if c.isalnum() or c in ":+-" else "_" for c in name)
    return _gpu


def free_video_memory():
    """Free video memory in MiB, or None when the card doesn't tell (or has no memory
    of its own, like most integrated graphics)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout  # fmt: skip
        return int(out.split()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    free = []
    for total_path in glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"):  # AMD
        try:
            with open(total_path) as total, open(total_path.replace("_total", "_used")) as used:
                free.append((int(total.read()) - int(used.read())) // 2**20)
        except (OSError, ValueError):
            continue
    return max(free) if free else None


def own_video_memory():
    """The video memory mosaic itself holds, in MiB, as the driver reports it (NVIDIA,
    or AMD and Intel through the DRM fdinfo), or None when it doesn't tell."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout  # fmt: skip
        # Not listed: no decoder on the card (yet), and graphics alone aren't listed.
        mine = [
            int(used) for pid, _, used in (line.partition(",") for line in out.splitlines())
            if pid.strip() == str(os.getpid())
        ]  # fmt: skip
        return sum(mine) if mine else None
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    clients = {}  # one DRM client can be open through several file descriptors
    for path in glob.glob("/proc/self/fdinfo/*"):
        try:
            with open(path) as f:
                fields = dict(line.split(":", 1) for line in f if ":" in line)
        except OSError:
            continue
        if "drm-client-id" in fields and "drm-memory-vram" in fields:
            amount, _, unit = fields["drm-memory-vram"].strip().partition(" ")
            scale = {"": 2**-20, "KiB": 2**-10, "MiB": 1, "GiB": 2**10}.get(unit)
            if scale is not None and amount.isdigit():
                clients[fields["drm-client-id"].strip()] = int(amount) * scale
    return int(sum(clients.values())) if clients else None


def meminfo(field):
    """A /proc/meminfo field in MiB, or None."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                name, _, value = line.partition(":")
                if name == field:
                    return int(value.split()[0]) // 1024
    except (OSError, ValueError):
        pass
    return None


def available_ram():
    """RAM that can still be used without swapping, in MiB, or None."""
    return meminfo("MemAvailable")


def process_ram():
    """The RAM mosaic itself uses, in MiB."""
    try:
        with open(f"/proc/{os.getpid()}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError):
        pass
    return 0


def tiles_that_fit(width, height, video_memory, ram, held=(0, 0), resized=False):
    """How many tiles of a width × height video fit in the free video memory and RAM
    (MiB, None when unknown), counting what the tiles hold now (held: their video
    memory and RAM, given back when they change video), decoded at the video's size or
    (resized) at the tiles'. None when nothing is known."""
    tile_video_memory, tile_ram = tile_cost(width, height, resized)
    limits = []
    if video_memory is not None:
        budget = video_memory + held[0] - VIDEO_MEMORY_MARGIN
        limits.append(budget // tile_video_memory)
    if ram is not None:
        budget, per_tile = ram + held[1] - RAM_MARGIN, tile_ram
        if video_memory is None:  # no memory of its own: the frames are in RAM too
            budget, per_tile = budget + held[0], per_tile + tile_video_memory
        limits.append(budget // per_tile)
    return max(int(min(limits)), 0) if limits else None


def grid_cost(width, height, parts, resized=False):
    """The video memory and RAM (MiB) that a grid of parts tiles takes."""
    tile_video_memory, tile_ram = tile_cost(width, height, resized)
    return parts * tile_video_memory, parts * tile_ram


def fitting_grid(tiles, rows, cols):
    """The grid with the most parts, at most tiles, shaped like rows × cols: its
    columns-to-rows ratio stays within twice the wanted one when it can. None when
    not even one tile fits."""
    tiles = min(tiles, MAX_PARTS)
    if tiles < 1:
        return None
    wanted = math.log(cols / rows)
    shapes = [(r, c) for r in range(1, tiles + 1) for c in range(1, tiles // r + 1)]
    close = [s for s in shapes if abs(math.log(s[1] / s[0]) - wanted) <= math.log(2) + 1e-9]
    # The most parts, then the closest shape, then the wider one (screens are wide).
    return max(
        close or shapes,
        key=lambda s: (s[0] * s[1], -abs(math.log(s[1] / s[0]) - wanted), s[1]),
    )
