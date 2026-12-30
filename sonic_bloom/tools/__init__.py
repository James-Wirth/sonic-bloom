from collections.abc import Callable
from inspect import Parameter, signature

from sonic_bloom.bridge.scripting_bridge import REPEAT_MODES
from sonic_bloom.tools import music_control as control
from sonic_bloom.tools import music_search as search

_HANDLERS: dict[str, Callable] = {}
_SCHEMAS = [{
    "name": "ask_user",
    "description": (
        "Ask the user a question and wait for their answer. The only way to ask anything, including follow-ups. "
        "Use only when you can't make a sensible choice yourself. Keep choices short, without emoji or numbering."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "A clear, concise question for the user."},
            "options": {"type": "array", "items": {"type": "string"}, "description": "Omit for free text."},
        },
        "required": ["question"],
    },
}]


def _register(handler: Callable, description: str) -> None:
    name = handler.__name__
    properties = {}
    required = []
    for key, param in signature(handler, eval_str=True).parameters.items():
        field = {"type": {str: "string", int: "integer", bool: "boolean"}[param.annotation]}
        if param.default is Parameter.empty:
            required.append(key)
        elif key == "limit":
            field["description"] = f"Max results (default {param.default})."
        if key == "mode":
            field["enum"] = list(REPEAT_MODES)
        properties[key] = field
    _HANDLERS[name] = handler
    _SCHEMAS.append({
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    })


_register(control.resume, "Resume paused playback. Not needed after starting a track or playlist.")
_register(control.pause, "Pause playback. Only when the user asks.")
_register(control.next_track, "Skip to the next track.")
_register(control.previous_track, "Go back to the previous track.")
_register(control.set_volume, "Set Music.app playback volume (0-100).")
_register(control.set_shuffle, "Enable or disable shuffle.")
_register(control.set_repeat, "Set repeat mode: off, one, or all.")
_register(control.play_track, "Play a track by its persistent ID from search results.")
_register(control.get_current_track, "Get the currently playing track.")
_register(control.get_player_state, "Get the full player state: track, volume, shuffle, repeat.")
_register(control.get_library_stats, "Get library statistics: track count, total hours.")
_register(control.recently_played, "Get recently played tracks.")
_register(search.search_library, "Search the local Music.app library by song, artist or album.")
_register(search.search_catalog, "Search the Apple Music catalog (requires API credentials).")
_register(search.search_itunes, "Search iTunes (no auth needed, broader catalog).")
_register(search.search_and_play, "Play a song directly. Tries library, configured catalog, then iTunes.")
_register(search.play_from_itunes, "Play an iTunes or catalog store ID. Supply name, artist and album for display.")
_register(control.list_playlists, "List all user playlists.")
_register(control.get_playlist_tracks, "Get tracks in a playlist by name.")
_register(control.play_playlist, "Play a playlist by name.")

_PRIVATE_SCHEMAS = [s for s in _SCHEMAS if s["name"] != "recently_played"]


def get_tools(*, private: bool = False) -> list[dict]:
    return _PRIVATE_SCHEMAS if private else _SCHEMAS


def execute(name: str, args: dict) -> dict:
    if name not in _HANDLERS:
        raise ValueError(f"Unknown tool: {name}")
    return _HANDLERS[name](**args)
