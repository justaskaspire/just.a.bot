"""Explicit, ordered plugin loader.

Each imported module registers its Telegram handlers as an import side effect.
Keep this list intentional: avoid wildcard imports and hidden plugin loading.
"""
from importlib import import_module

PLUGIN_MODULES = (
    "plugins.chat",
    "plugins.copy_ch",
    "plugins.message_info",
    "plugins.core",
    "plugins.downloader",
    "plugins.Forward",
    "plugins.tools",
    "plugins.compressor",
    "plugins.stream_compressor",
    "plugins.audio_extractor",
    "plugins.splitter",
    "plugins.screenshot",
    "plugins.cut",
    "plugins.translate",
    "plugins.ffprobe",
    "plugins.social_downloader",
    "plugins.ai",
    "plugins.ai_manager_controls",
    "plugins.advanced_search",
    "utils.jobs",
    "storage_manager",
)


def load_plugins():
    """Import all feature modules once, in a predictable order."""
    for module_name in PLUGIN_MODULES:
        import_module(module_name)
