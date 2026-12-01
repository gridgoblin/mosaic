"""Installing and uninstalling plugins from the window (File > Configuration > Plugins).

It runs pip with mosaic's own Python, so a plugin always lands in the virtualenv mosaic
runs from, and in the background (QProcess), so the window keeps playing. Plugins
installed or uninstalled start or stop at the next start: restart() then starts mosaic
again in the same process, with the same playlist.
"""

import importlib
import os
import sys
import sysconfig
from importlib.metadata import PackageNotFoundError, distribution, distributions

from PySide6.QtCore import QObject, QProcess, Signal

from . import loader

PIP = [sys.executable, "-m", "pip", "--disable-pip-version-check", "--no-input"]


def cannot_install():
    """Why plugins can't be installed from the window, or None when they can."""
    if sys.prefix == sys.base_prefix:
        return (
            "mosaic doesn't run from a virtualenv: install plugins with pip yourself, "
            "where mosaic is installed."
        )
    site = sysconfig.get_path("purelib")
    if not os.access(site, os.W_OK):
        return f"mosaic's virtualenv can't be written to ({site})."
    return None


def source_kind(source):
    """What a source is: "folder" (a plugin's source, installed editable), "file" (a
    wheel or source archive), "url" (git+https://…, https://…) or "package" (a name on
    the package index). Raises ValueError for anything else."""
    source = source.strip()
    if not source:
        raise ValueError("Give a folder, a file, a URL or a package name.")
    path = os.path.expanduser(source)
    if os.path.isdir(path):
        if not any(os.path.exists(os.path.join(path, f)) for f in ("pyproject.toml", "setup.py")):
            raise ValueError(f"{source} has no pyproject.toml: it isn't a Python package.")
        return "folder"
    if os.path.isfile(path):
        if not path.endswith((".whl", ".tar.gz", ".zip")):
            raise ValueError(f"{source} isn't a wheel (.whl) or a source archive (.tar.gz, .zip).")
        return "file"
    if "://" in source:
        return "url"
    if source.startswith((".", "/", "~")):
        raise ValueError(f"{source} doesn't exist.")
    if any(c.isspace() for c in source):
        raise ValueError("A package name has no spaces.")
    return "package"


def install_command(source):
    """The pip command that installs this source (see source_kind)."""
    source = source.strip()
    kind = source_kind(source)
    if kind == "folder":
        # Editable: changes to the plugin's code apply at the next start.
        return PIP + ["install", "-e", os.path.abspath(os.path.expanduser(source))]
    if kind == "file":
        return PIP + ["install", os.path.abspath(os.path.expanduser(source))]
    return PIP + ["install", source]


def uninstall_command(package):
    return PIP + ["uninstall", "-y", package]


def dependents(package):
    """The installed packages that need this one (declare it in their dependencies)."""
    wanted = _normal(package)
    found = []
    for dist in distributions():
        for requirement in dist.requires or ():
            name = requirement.split(";")[0]
            for stop in "<>=!~[ (":
                name = name.split(stop)[0]
            if _normal(name) == wanted and "extra ==" not in requirement:
                found.append(dist.metadata["Name"])
    return sorted(set(found))


def is_installed(package):
    importlib.invalidate_caches()
    try:
        distribution(package)
        return True
    except PackageNotFoundError:
        return False


def discover():
    """The plugins installed now, including those installed since mosaic started."""
    importlib.invalidate_caches()
    return loader.discover()


def _normal(name):
    return name.strip().lower().replace("_", "-").replace(".", "-")


class PipRun(QObject):
    """One pip command in the background: output() for each piece of its output, then
    finished(ok)."""

    output = Signal(str)
    finished = Signal(bool)

    def __init__(self, command, parent=None):
        super().__init__(parent)
        self.command = command
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.finished.connect(self._done)
        self.process.errorOccurred.connect(self._error)

    def start(self):
        self.output.emit("$ " + " ".join(self.command) + "\n")
        self.process.start(self.command[0], self.command[1:])

    def running(self):
        return self.process.state() != QProcess.NotRunning

    def kill(self):
        if self.running():
            self.process.kill()

    def _read(self):
        self.output.emit(bytes(self.process.readAllStandardOutput()).decode(errors="replace"))

    def _done(self, code, status):
        self._read()
        self.finished.emit(status == QProcess.NormalExit and code == 0)

    def _error(self, error):
        if error == QProcess.FailedToStart:
            self.output.emit(f"Couldn't start {self.command[0]}\n")
            self.finished.emit(False)


def restart_command(videos):
    """How restart() starts mosaic again: the same Python, the same playlist."""
    return [sys.executable, "-m", "mosaic", *videos]
