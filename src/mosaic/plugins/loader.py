"""Finds the plugins installed under the "mosaic.plugins" entry point group and starts
them. A plugin that fails is skipped, and why is kept for the configuration dialog: a
broken plugin never stops the player."""

import sys
import traceback
from dataclasses import dataclass
from importlib.metadata import entry_points

from .api import API_VERSION

GROUP = "mosaic.plugins"


@dataclass
class PluginInfo:
    name: str  # the entry point's name: what settings and the configuration use
    package: str  # the distribution it comes from, such as "mosaic-bookmarks"
    version: str
    plugin: object = None  # the running plugin
    status: str = "not loaded"  # "loaded", "disabled", or what went wrong


def discover():
    """The installed plugins, as (entry point, PluginInfo), sorted by name."""
    found = []
    for ep in entry_points(group=GROUP):
        dist = ep.dist
        info = PluginInfo(ep.name, dist.name if dist else "?", dist.version if dist else "?")
        found.append((ep, info))
    return sorted(found, key=lambda pair: pair[1].name)


def start(plugin_class, info, context):
    """Makes and sets up one plugin; info gets its status."""
    try:
        if getattr(plugin_class, "api_version", None) != API_VERSION:
            info.status = (
                f"written for plugin API {getattr(plugin_class, 'api_version', '?')}, "
                f"this mosaic has {API_VERSION}"
            )
            return None
        plugin = plugin_class()
        plugin.setup(context)
    except Exception as error:  # noqa: BLE001 — any plugin bug: skip the plugin
        info.status = f"failed: {error}"
        print(f"mosaic: plugin {info.name}: {info.status}", file=sys.stderr)
        traceback.print_exc()
        return None
    info.plugin = plugin
    info.status = "loaded"
    return plugin


def load(context, disabled=(), classes=None):
    """Starts the installed plugins, except those disabled. classes, a {name: class}
    dict, replaces discovery (for tests). Returns every PluginInfo, loaded or not."""
    if classes is not None:
        pairs = [(cls, PluginInfo(name, "", "")) for name, cls in classes.items()]
    else:
        pairs = []
        for ep, info in discover():
            if info.name in disabled:
                info.status = "disabled"
                pairs.append((None, info))
                continue
            try:
                pairs.append((ep.load(), info))
            except Exception as error:  # noqa: BLE001 — a plugin that can't be imported
                info.status = f"failed: {error}"
                print(f"mosaic: plugin {info.name}: {info.status}", file=sys.stderr)
                traceback.print_exc()
                pairs.append((None, info))
    infos = []
    for plugin_class, info in pairs:
        if plugin_class is not None:
            start(plugin_class, info, context)
        infos.append(info)
    return infos
