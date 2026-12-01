# Notes for Claude

- Keep RUNNING.md up to date: any change to installing, running, plugins, configuration or tests must update it in the same change.
- Keep PLUGINS.md up to date with the plugin API: any change to `src/mosaic/plugins/api.py`, the loader or `mosaic.testing` updates it. Its bookmarks example is run by `tests/test_plugin_guide.py`.
- Plugins import only from `mosaic.plugins` (the context and the helpers it exports), and dependencies go one way: mosaic never imports or names a plugin, and a plugin never knows the plugins built on it.
- Commit with this repository's own identity (Anonymous), never the global one, and in UTC (`TZ=UTC git commit`): the repository is public and its author anonymous.
