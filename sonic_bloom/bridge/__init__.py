from sonic_bloom.bridge.scripting_bridge import MusicApp

_music: MusicApp | None = None


def get_music() -> MusicApp:
    global _music
    if _music is None or not _music.is_running:
        _music = MusicApp()
    return _music
