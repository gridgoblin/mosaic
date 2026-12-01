"""Play parts of a video at the same time, in a grid (4x4 by default), with one time bar.

With N parts, tile n starts at n * duration / N, so together the tiles cover the whole
video.
Click a tile to see it bigger (with its sound), click it again or press Esc to go
back to the grid. Several videos, or folders of videos, make a playlist.
"""

import argparse
import locale
import os
import resource
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from . import config
from .media import expand
from .player import Player
from .tiles import MAX_PARTS, parse_grid


def prepare_process():
    """What the tiles need from the process, once the QApplication exists."""
    # Each tile keeps about 45 files open (mostly NVIDIA device handles): 25 tiles
    # pass the usual limit of 1024, and then audio and video fail to start.
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
    locale.setlocale(locale.LC_NUMERIC, "C")  # libmpv refuses to start otherwise


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "videos",
        nargs="*",
        help="video files, or folders whose videos (not in subfolders) are added",
    )
    parser.add_argument(
        "-g",
        "--grid",
        metavar="ROWSxCOLUMNS",
        help=f"the grid, such as 3x5: as many parts as cells, up to {MAX_PARTS} "
        "(default: the last used, or 4x4)",
    )
    args = parser.parse_args()
    grid = None
    if args.grid is not None:
        try:
            grid = parse_grid(args.grid)
        except ValueError:
            parser.error(f"--grid must be rows x columns, such as 3x5, with at most {MAX_PARTS} cells")

    config.load_env()  # before the plugins start: they read it
    app = QApplication(sys.argv)
    prepare_process()
    window = Player(expand(args.videos), grid)
    app.installEventFilter(window)
    window.show()
    QTimer.singleShot(0, window.start)
    status = app.exec()
    # Freeing the render contexts and players one by one takes seconds; the system
    # reclaims them all at once when the process ends. The window is gone first:
    # sync() makes sure the compositor got the request to remove it.
    app.sync()
    sys.stdout.flush()
    sys.stderr.flush()
    command = window.restart_command
    if command:  # File > Configuration > Restart now: the same process, a new mosaic
        os.execve(command[0], command, config.original_environment())
    os._exit(status)
