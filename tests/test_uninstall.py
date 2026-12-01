"""uninstall.sh, run on a made-up home and mosaic folder: never on the real ones."""

import os
import subprocess
import tarfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "uninstall.sh"


@pytest.fixture
def place(tmp_path):
    """A mosaic folder with a plugin's repository next to it, and a home with settings,
    markers and caches."""
    root = tmp_path / "dev" / "mosaic"
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "mosaic"\n')
    (root / "src" / "mosaic" / "__pycache__").mkdir(parents=True)
    (root / ".pytest_cache").mkdir()
    plugin = tmp_path / "dev" / "mosaic-demo"
    (plugin / ".git").mkdir(parents=True)
    (plugin / "pyproject.toml").write_text('[project]\nname = "mosaic-demo"\n')
    (plugin / "src" / "mosaic_demo.egg-info").mkdir(parents=True)
    home = tmp_path / "home"
    config = home / ".config" / "mosaic"
    config.mkdir(parents=True)
    (config / "mosaic.conf").write_text("[General]\n")
    (config / "mosaic.env").write_text("DEMO_URL=x\n")
    (config / "notes.txt").write_text("")  # not mosaic's: the user's
    data = home / ".local" / "share" / "mosaic"
    data.mkdir(parents=True)
    (data / "markers.json").write_text('{"videos": {}}')
    (home / ".cache" / "mosaic").mkdir(parents=True)
    temp = tmp_path / "tmp"
    (temp / "mosaic-tests-abc").mkdir(parents=True)
    bin_dir = tmp_path / "bin"  # a pgrep that finds no compositor: real ones are never touched
    bin_dir.mkdir()
    (bin_dir / "pgrep").write_text("#!/bin/sh\nexit 1\n")
    (bin_dir / "pgrep").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
    env.update(HOME=str(home), TMPDIR=str(temp), MOSAIC_ROOT=str(root), PATH=f"{bin_dir}:{env['PATH']}")

    def run(*args, answer=None):
        return subprocess.run(["bash", str(SCRIPT), *args], env=env, input=answer, capture_output=True,
                              text=True, timeout=30)  # fmt: skip

    return root, plugin, home, run


def test_a_dry_run_removes_nothing(place):
    root, plugin, home, run = place
    result = run("--all", "--dry-run")
    assert result.returncode == 0, result.stderr
    assert str(root / ".venv") in result.stdout and "markers" not in result.stdout  # the folder is named
    assert (root / ".venv").exists() and (home / ".local/share/mosaic/markers.json").exists()
    assert not list(home.glob("mosaic-backup-*"))


def test_clean_keeps_the_virtualenv_settings_and_data(place):
    root, plugin, home, run = place
    result = run("clean", "-y")
    assert result.returncode == 0, result.stderr
    assert not (root / "src/mosaic/__pycache__").exists() and not (root / ".pytest_cache").exists()
    assert not (plugin / "src/mosaic_demo.egg-info").exists()  # the plugin's repository too
    assert not (home / ".cache/mosaic").exists() and not (home.parent / "tmp/mosaic-tests-abc").exists()
    assert (root / ".venv").exists() and (root / "pyproject.toml").exists() and (plugin / ".git").exists()
    assert (home / ".config/mosaic/mosaic.conf").exists()
    assert (home / ".local/share/mosaic/markers.json").exists()


def test_uninstalling_keeps_settings_and_markers_and_says_so(place):
    root, plugin, home, run = place
    result = run("-y")
    assert result.returncode == 0, result.stderr
    assert not (root / ".venv").exists() and (root / "pyproject.toml").exists()
    assert "with the markers (--data removes it)" in result.stdout
    assert (home / ".local/share/mosaic/markers.json").exists()
    assert (home / ".config/mosaic/mosaic.env").exists()


def test_everything_is_archived_before_it_goes(place):
    root, plugin, home, run = place
    result = run("--all", "-y")
    assert result.returncode == 0, result.stderr
    assert not (home / ".local/share/mosaic").exists() and (home / ".local/share").exists()
    assert not (home / ".config/mosaic/mosaic.conf").exists()
    assert (home / ".config/mosaic/notes.txt").exists()  # not mosaic's
    (archive,) = home.glob("mosaic-backup-*.tar.gz")
    with tarfile.open(archive) as tar:
        names = tar.getnames()
        assert ".local/share/mosaic/markers.json" in names
        assert {".config/mosaic/mosaic.conf", ".config/mosaic/mosaic.env"} <= set(names)
        assert tar.extractfile(".local/share/mosaic/markers.json").read() == b'{"videos": {}}'


def test_it_asks_first(place):
    root, plugin, home, run = place
    result = run("--data", answer="n\n")
    assert result.returncode == 1 and "Nothing removed" in result.stdout
    assert (root / ".venv").exists() and (home / ".local/share/mosaic").exists()


def test_it_refuses_another_folder(place, tmp_path):
    root, plugin, home, run = place
    (root / "pyproject.toml").write_text('[project]\nname = "something-else"\n')
    result = run("-y")
    assert result.returncode == 1 and "isn't mosaic's folder" in result.stderr
    assert (root / ".venv").exists()
