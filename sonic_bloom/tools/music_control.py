from sonic_bloom.bridge import get_music
from sonic_bloom.bridge.scripting_bridge import MusicApp
from sonic_bloom.history import recent_plays


def _playback(music: MusicApp, status: str, **fields: str) -> dict:
    result: dict = {"status": status, **fields}
    if track := music.current_track():
        result["now_playing"] = track.as_dict()
    return result


def resume() -> dict:
    music = get_music()
    return {"state": "playing" if music.is_playing() else music.playpause()}


def pause() -> dict:
    get_music().pause()
    return {"status": "paused"}


def next_track() -> dict:
    music = get_music()
    music.next_track()
    return _playback(music, "skipped")


def previous_track() -> dict:
    music = get_music()
    music.previous_track()
    return _playback(music, "previous")


def set_volume(volume: int) -> dict:
    return {"volume": get_music().set_volume(volume)}


def set_shuffle(enabled: bool) -> dict:
    get_music().set_shuffle(enabled)
    return {"shuffle": enabled}


def set_repeat(mode: str) -> dict:
    get_music().set_repeat(mode)
    return {"repeat": mode}


def play_track(persistent_id: str) -> dict:
    music = get_music()
    music.play_track(persistent_id)
    return _playback(music, "playing")


def get_current_track() -> dict:
    track = get_music().current_track()
    return track.as_dict() if track else {"status": "nothing playing"}


def get_player_state() -> dict:
    state = get_music().player_state()
    result = {"state": state.state, "volume": state.volume, "shuffle": state.shuffle, "repeat": state.repeat}
    if state.current_track:
        result["current_track"] = state.current_track.as_dict()
    return result


def get_library_stats() -> dict:
    return get_music().get_library_stats()


def recently_played(limit: int = 10) -> dict:
    tracks = get_music().recently_played(limit=limit)
    if not tracks and (history := recent_plays(limit)):
        return {"tracks": history, "source": "app_history"}
    return {"tracks": [t.as_dict() for t in tracks]}


def list_playlists() -> dict:
    return {"playlists": get_music().list_playlists()}


def get_playlist_tracks(playlist_name: str, limit: int = 25) -> dict:
    tracks = get_music().get_playlist_tracks(playlist_name, limit=limit)
    return {"playlist": playlist_name, "tracks": [t.as_dict() for t in tracks]}


def play_playlist(playlist_name: str) -> dict:
    music = get_music()
    music.play_playlist(playlist_name)
    return _playback(music, "playing", playlist=playlist_name)
