# Running mosaic

How to install, run and test mosaic and its plugins. Keep this file up to date whenever any of that changes. To write a plugin, see [PLUGINS.md](PLUGINS.md).

## Layout

```
~/dev/
├── mosaic/                 this repository: the player, and the plugin API
├── mosaic-tagger/          mosaic-tagger, a separate repository: markers and tags
└── mosaic-stash/           mosaic-stash, a separate repository: Stash scenes by performers and tags, and the playing video's info
```

mosaic starts every plugin installed in its virtualenv. **None is installed by default**, not even the tagger: mosaic alone is a player.

## Requirements

- Python 3.11 or newer
- libmpv: `sudo dnf install mpv-libs` on Fedora
- ffprobe and ffmpeg on your `PATH` (ffmpeg for the frame previews and the tests)
- Optional, beside an NVIDIA card: the VA-API driver of the processor's own graphics, so that they decode the tiles the card can't in time. For Intel on Fedora, RPM Fusion's `sudo dnf swap libva-intel-media-driver intel-media-driver --allowerasing` (Fedora's own leaves out H.264 and HEVC). mosaic finds it by itself.
- For the tests: `mutter` and `dbus-run-session`

## Install

From `~/dev/mosaic`:

```sh
python3 -m venv .venv
.venv/bin/pip install -e .                    # the player alone
```

Then the plugins, either from the window or with pip.

**From the window:** File > Configuration… (Ctrl+,) > Plugins > **Install…**. Give a plugin's folder (such as `../mosaic-tagger` or `../mosaic-stash`), a wheel or source archive, a URL (`git+https://…`), or a package name; the dialog shows the pip command before running it, and pip's output while it runs. Then **Restart now**: mosaic closes and starts again with the same playlist, with the new plugin. This works when mosaic runs from a virtualenv you can write to, as here.

**With pip:**

```sh
.venv/bin/pip install -e ../mosaic-tagger     # the tagger
.venv/bin/pip install -e ../mosaic-stash      # Stash (needs the tagger; setup in its README)
```

A folder is installed editable (`-e`), from the window too: code changes apply at the next start, without installing again. If a Python upgrade breaks the virtualenv, delete `.venv` and install again.

## Run

```sh
.venv/bin/mosaic video.mkv
.venv/bin/mosaic a.mkv b.mp4 ~/Videos/Series   # files and folders
.venv/bin/mosaic --grid 3x5 video.mkv          # 15 parts: 3 rows of 5
```

## Turning plugins off

- **For a while:** File > Configuration… (Ctrl+,) > Plugins, uncheck it. It applies at the next start. The plugin stays installed, and its markers and settings are kept.
- **For good:** select it in the same tab and click **Uninstall** (or `.venv/bin/pip uninstall mosaic-tagger`), then **Restart now**. Its data stays in `~/.local/share/mosaic/`. The dialog warns when another plugin needs it (mosaic-stash needs mosaic-tagger).

A plugin that fails to load is skipped, and the Plugins tab says why: it never stops the player.

## Configuration

File > Configuration… > Environment holds the values plugins read from the environment, such as a server's address or an API key (each plugin's README says which). They are saved in `~/.config/mosaic/mosaic.env`, readable only by you, never in a repository; a variable set in the shell wins for one run.

| What | Where |
| --- | --- |
| Settings (grid, volume, disabled plugins) | `~/.config/mosaic/mosaic.conf` |
| Environment values | `~/.config/mosaic/mosaic.env` |
| Markers (tagger) | `~/.local/share/mosaic/markers.json` |

## Tests

```sh
.venv/bin/pip install -e ".[test]"
.venv/bin/pytest                  # mosaic's (about a minute)
.venv/bin/pytest -m "not gui"     # only the tests without a window, in a second
```

A plugin runs its tests with mosaic's virtualenv, from its own folder (see [PLUGINS.md](PLUGINS.md#testing-a-plugin)):

```sh
cd ../mosaic-tagger && ../mosaic/.venv/bin/pytest
```

The window tests run in a hidden compositor that they start and stop: nothing on your screen, no sound, and settings and markers in a temporary folder. The tests of deleting files delete only copies they make in a temporary folder, through a fake trash: never your files. A plugin's tests are skipped when it isn't installed.

## Cleaning up and uninstalling

`uninstall.sh`, in this folder. It lists what it will remove and asks first; `-n` (`--dry-run`) only lists, `-y` doesn't ask.

```sh
./uninstall.sh clean          # leftovers only: Python caches, build files, Qt's shader cache,
                              # what interrupted test runs left (also in the plugins' repositories next to this one)
./uninstall.sh                # clean, and remove .venv: mosaic and every plugin installed in it
./uninstall.sh --settings     # also the settings and the .env file
./uninstall.sh --data         # also the data: the markers, and what plugins keep there
./uninstall.sh --all          # both
```

- **Settings and markers are kept** unless `--settings` or `--data` is given. Without them, installing again (see Install) finds everything as it was.
- With `--settings` or `--data`, everything removed is first saved in one archive, `~/mosaic-backup-<date>.tar.gz`; if that fails, nothing is removed. To restore it: `tar xzf ~/mosaic-backup-<date>.tar.gz -C ~`.
- Source folders (this repository, the plugins' repositories) are never removed: delete them yourself if you want.
- Uninstalling one plugin only: File > Configuration > Plugins > Uninstall (see Turning plugins off).
