"""The plugin API. Plugins import from here, and only from here:

    from mosaic.plugins import API_VERSION, Plugin, PluginContext
    from mosaic.plugins import clock, clock_precise, oshash, parse_clock  # helpers
    from mosaic.plugins import expand, is_video, natural_key  # finding videos

The helpers are part of the API: changing what they do raises API_VERSION.
"""

from ..media import clock, clock_precise, expand, is_video, natural_key, oshash, parse_clock
from .api import API_VERSION, Plugin, PluginContext

__all__ = [
    "API_VERSION", "Plugin", "PluginContext",
    "clock", "clock_precise", "expand", "is_video", "natural_key", "oshash", "parse_clock",
]  # fmt: skip
