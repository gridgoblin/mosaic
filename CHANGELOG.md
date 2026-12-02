# Changelog

- Two time bars across the full width: the whole video, split into touching segments (one per part, with black lines between them and a handle in each), so it shows where every tile is; and below it one part, whose handle moves *n* times faster. The enlarged tile's bar also takes the full width, with its part and times above it.
- README: an animated demo and screenshots (in `docs/`).
- MIT license.
## 0.1.0 (unreleased)

- First version: an installable package split into modules.
- Plugins: the `mosaic.plugins` entry point group, the plugin API (`PluginContext`, API version 1), and loading that skips a failing plugin.
- The tagger is now a plugin, in its own package and repository (`mosaic-tagger`), not installed by default.
- Menu bar (File, View, Playback) and File > Configuration: plugins on or off, and environment values kept in `~/.config/mosaic/mosaic.env`.
- Tests rewritten with pytest, in `tests/`, running in a hidden compositor.
- RUNNING.md: how to install, run and test mosaic and its plugins.
- `.env` files are ignored by git.
- Plugins installed and uninstalled from File > Configuration > Plugins (pip, in the background), and Restart now, which starts mosaic again with the same playlist.
- PLUGINS.md: how to write a plugin, with an example that the tests run.
- `mosaic.testing`: the test fixtures as a pytest plugin, for plugins' own tests.
- `uninstall.sh`: cleans leftovers, or uninstalls mosaic; settings and markers are kept unless asked, and archived before they go.
- Test runs leave nothing behind: Qt's cache goes to their temporary folder, removed once the hidden compositor has quit.
