# Changelog

## 0.1.0 (unreleased)

- The grid's rows and columns boxes are now a button that opens a 6×6 picker: hover to see the grid, click to take it. Grids wider than 6 come from `--grid`.
- The window opens at the size it had when it was closed (maximized too); closed in full screen, it keeps the size before.
- `mosaic.plugins` also exports `expand`, `is_video` and `natural_key`: plugins find videos the way mosaic does. They only add to the API, so `API_VERSION` stays 1.
- Grids too large for the machine: before a video opens or the grid grows, mosaic estimates the video memory and RAM the tiles need (from the video's frame size) and, if they don't fit, offers the largest grid that does. While playing, it stops the tiles before the RAM runs out, or when tiles fall back to decoding on the processor, and pauses when they drop most of their frames, then asks the same. Before, a 4K video at 5×5 filled the RAM until the system froze.
- MIT license.
- Two time bars across the full width: the whole video, split into touching segments (one per part, with black lines between them and a handle in each), so it shows where every tile is; and below it one part, whose handle moves *n* times faster. The enlarged tile's bar also takes the full width, with its part and times above it.
- README: an animated demo and screenshots (in `docs/`).
- Deleting files: Ctrl+Delete moves the selected videos to a Deleted list under the playlist (Delete or Restore there puts them back), and its red Delete button moves their files to the trash after asking. The list isn't remembered between sessions. Delete alone, and the Remove button, still only take videos out of the playlist.
- Each tile shows its time in the video at its top right.
- Several videos opened at once (at launch, or added to an empty window) open paused; a single video still plays at once.
- Next and previous (N, P) keep the video paused when it was.
- A tile grows from its place in the grid when enlarged, and shrinks back to it, in half a second. While a tile is enlarged, the grid's time (the lower time bar) goes on while it plays; the other tiles only pause to save power, and catch up when the grid comes back.
- ← at the start of an enlarged part goes on near the end of the previous part, and → at its end goes on in the next.
- While a tile is enlarged, its handle on the bar of parts follows it as it plays or seeks; the other parts' handles show the grid's time.
- In the menus, ticking a checkbox entry (such as a panel in View) leaves the menu open, to toggle several at once.
- Panels (the playlist and plugins' docks) can be dragged by their title to the left or right side, or onto another panel to share its place as tabs. The layout is remembered.
- Plugin API: `add_videos(paths)` and `play_video(path)`, for plugins that find videos (such as mosaic-stash).
- Plugin API: `add_playlist_style(handler)` and `restyle_playlist()`, to tint the playlist's entries (such as the videos that have markers); and the `arrowsSeekAtEdges` property, for text fields where ← at the start and → at the end seek as outside the field.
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
