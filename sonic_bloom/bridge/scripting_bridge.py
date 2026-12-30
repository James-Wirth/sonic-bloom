import math
import subprocess
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Any


def _f(code: str) -> int:
    return int.from_bytes(code.encode("ascii"))


PLAYER_STATES = {
    _f("kPSP"): "playing", _f("kPSp"): "paused", _f("kPSS"): "stopped",
    _f("kPSF"): "fast_forward", _f("kPSR"): "rewinding",
}

MAX_DATE_LOOKUPS = 64
REPEAT_MODES = {"off": _f("kRpO"), "one": _f("kRp1"), "all": _f("kRpA")}
REPEAT_LABELS = {v: k for k, v in REPEAT_MODES.items()}


class MusicAppError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Track:
    name: str
    artist: str
    album: str
    duration: float
    persistent_id: str

    def as_dict(self) -> dict:
        return {
            "name": self.name, "artist": self.artist, "album": self.album,
            "duration": round(self.duration), "persistent_id": self.persistent_id,
        }


@dataclass(frozen=True, slots=True)
class PlayerState:
    state: str
    volume: int
    shuffle: bool
    repeat: str
    current_track: Track | None


def _read_track(item) -> Track:
    return Track(
        name=str(item.name() or "Unknown"),
        artist=str(item.artist() or "Unknown"),
        album=str(item.album() or ""),
        duration=float(item.duration() or 0),
        persistent_id=str(item.persistentID() or ""),
    )


def _lyrics_text(item) -> str:
    try:
        value = item.lyrics()
    except Exception:
        return ""
    text = value.strip() if isinstance(value, str) else ""
    return "" if text.casefold() == "missing value" else text


def _bulk_values(tracks, selector: bytes) -> Sequence | None:
    try:
        values = tracks.arrayByApplyingSelector_(selector)
        if len(values) == len(tracks):
            return values
    except Exception:
        pass
    return None


def _recent_indices(dates: Sequence, limit: int) -> Iterator[int]:
    from Foundation import NSNull

    if limit > MAX_DATE_LOOKUPS or not hasattr(dates, "mutableCopy"):
        played = (i for i, date in enumerate(dates) if date)
        yield from sorted(played, key=dates.__getitem__, reverse=True)
        return

    ordered = dates.mutableCopy()
    ordered.removeObject_(NSNull.null())
    ordered.sortUsingSelector_(b"compare:")
    previous = None
    start = 0
    count = len(dates)
    for date in reversed(ordered):
        if date != previous:
            start = 0
        index = dates.indexOfObject_inRange_(date, (start, count - start))
        yield index
        previous, start = date, index + 1


def _read_tracks(items, limit: int, *, played_only: bool = False, cache: dict | None = None) -> list[Track]:
    if limit <= 0:
        return []
    tracks = []
    for item in items:
        try:
            if played_only and not item.playedDate():
                continue
            track = _read_track(item)
        except Exception:
            continue
        if cache is not None:
            if not track.persistent_id:
                continue
            cache[track.persistent_id] = item
        tracks.append(track)
        if len(tracks) >= limit:
            break
    return tracks


def _wait_until(ready: Callable[[], bool], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while not ready():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))
    return True


def _confirmed(matches: Callable[[], bool]) -> bool:
    from Foundation import NSDate, NSRunLoop

    loop = NSRunLoop.currentRunLoop()
    previous = False
    for _ in range(5):
        loop.runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.2))
        match = matches()
        if match and previous:
            return True
        previous = match
    return False


def _script_volume(level: int) -> int:
    script = """
    function run(argv) {
        const music = Application("com.apple.Music");
        music.soundVolume = Number(argv[0]);
        delay(0.25);
        return music.soundVolume();
    }
    """
    result = subprocess.run(
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", script, str(level)],
        capture_output=True, text=True, check=True, timeout=4,
    )
    return int(result.stdout.strip())


class MusicApp:
    def __init__(self):
        from ScriptingBridge import SBApplication
        self._app = SBApplication.applicationWithBundleIdentifier_("com.apple.Music")
        if self._app is None:
            raise MusicAppError("Cannot connect to Music.app. Open it and try again.")
        self._search_results: dict[str, Any] = {}
        self._stream_player = None

    @property
    def is_running(self) -> bool:
        return bool(self._app.isRunning())

    def activate(self):
        self._stream_player = None
        self._app.activate()
        self._search_results.clear()
        _wait_until(lambda: self.is_running, timeout=2)

    def _ensure_running(self):
        if not self.is_running:
            self.activate()
            if not self.is_running:
                raise MusicAppError("Music.app is not running and could not be started.")

    def current_track(self) -> Track | None:
        self._ensure_running()
        return self._current_track()

    def _current_track(self) -> Track | None:
        with suppress(Exception):
            if item := self._app.currentTrack():
                track = _read_track(item)
                return track if track.persistent_id else None
        return None

    def player_state(self, *, include_track: bool = True) -> PlayerState:
        self._ensure_running()
        return PlayerState(
            state=PLAYER_STATES.get(self._app.playerState(), "unknown"),
            volume=int(self._app.soundVolume()),
            shuffle=bool(self._app.shuffleEnabled()),
            repeat=REPEAT_LABELS.get(self._app.songRepeat(), "off"),
            current_track=self._current_track() if include_track else None,
        )

    def is_playing(self) -> bool:
        self._ensure_running()
        return self._app.playerState() == _f("kPSP")

    def shuffle(self) -> bool:
        self._ensure_running()
        return bool(self._app.shuffleEnabled())

    def repeat(self) -> str:
        self._ensure_running()
        return REPEAT_LABELS.get(self._app.songRepeat(), "off")

    def playpause(self) -> str:
        self._ensure_running()
        previous = self._app.playerState()
        self._app.playpause()
        _wait_until(lambda: self._app.playerState() != previous, timeout=0.5)
        return PLAYER_STATES.get(self._app.playerState(), "unknown")

    def pause(self):
        self._ensure_running()
        self._app.pause()

    def stop(self):
        self._ensure_running()
        self._app.stop()
        self._stream_player = None

    def next_track(self):
        self._ensure_running()
        self._app.nextTrack()
        self._stream_player = None

    def previous_track(self):
        self._ensure_running()
        self._app.previousTrack()
        self._stream_player = None

    def _active_track(self) -> tuple[Any, str]:
        track = self._app.currentTrack()
        if not track or not (name := track.name()):
            raise MusicAppError("No track is selected in Music.app.")
        return track, str(name)

    def set_favorite(self, enabled: bool) -> str:
        self._ensure_running()
        track, name = self._active_track()
        for prop in ("favorited", "loved"):
            read = getattr(track, prop, None)
            write = getattr(track, f"set{prop.title()}_", None)
            if read is None or write is None:
                continue
            if read() != enabled:
                write(enabled)
            if _wait_until(lambda read=read: read() == enabled, timeout=1):
                return name
            break
        raise MusicAppError("Music.app could not confirm the favorite change for this track.")

    def play_store_track(self, store_id: str) -> None:
        with suppress(MusicAppError):
            self.stop()
        self._stream_player = _start_store_player(store_id)

    def position(self) -> float:
        self._ensure_running()
        if self._stream_player is not None:
            with suppress(Exception):
                position = float(self._stream_player.currentPlaybackTime())
                if math.isfinite(position) and position >= 0:
                    return position
        try:
            position = float(self._app.playerPosition())
            if not math.isfinite(position) or position < 0:
                raise ValueError("Unavailable playback position")
            return position
        except Exception as exc:
            raise MusicAppError("Could not read the playback position.") from exc

    def seek(self, seconds: int, *, relative: bool = False) -> float:
        self._ensure_running()
        player = self._stream_player
        duration = 0
        if player is not None:
            with suppress(Exception):
                if item := player.nowPlayingItem():
                    duration = float(item.playbackDuration() or 0)
        if not math.isfinite(duration) or duration <= 0:
            track, _ = self._active_track()
            duration = float(track.duration() or 0)
        if not math.isfinite(duration) or duration <= 0:
            raise MusicAppError("This track has no known duration. Seeking is unavailable.")
        target = max(0.0, (self.position() if relative else 0) + seconds)
        if target >= duration:
            raise MusicAppError("Position is past the end of this track.")

        def at_target() -> bool:
            return abs(self.position() - target) < 1.5

        if player is not None:
            with suppress(Exception):
                player.setCurrentPlaybackTime_(target)
                if _confirmed(at_target):
                    return target
        try:
            self._app.setPlayerPosition_(target)
            if _confirmed(at_target):
                return target
        except Exception as exc:
            raise MusicAppError("Music.app could not seek on this track.") from exc
        raise MusicAppError("The player did not hold the requested position. Check /seek.")

    def current_lyrics(self) -> str:
        self._ensure_running()
        try:
            track = self._app.currentTrack()
            title = track.name() if track else None
        except Exception as exc:
            if self._stream_player is None:
                raise MusicAppError("Could not read the current track from Music.app.") from exc
            title = None

        if title and (text := _lyrics_text(track)):
            return text

        if self._stream_player is not None:
            try:
                item = self._stream_player.nowPlayingItem()
                if item:
                    if title and (item.title() != title or item.artist() != track.artist()):
                        return ""
                    return _lyrics_text(item)
            except Exception:
                return ""
        if not title:
            raise MusicAppError("No track is selected in Music.app.")
        return ""

    def volume(self) -> int:
        self._ensure_running()
        try:
            return int(self._app.soundVolume())
        except Exception as exc:
            raise MusicAppError("Could not read Music.app volume.") from exc

    def set_volume(self, volume: int) -> int:
        self._ensure_running()
        level = max(0, min(100, int(volume)))
        if self._stream_player is not None:
            try:
                actual = _script_volume(level)
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
            else:
                if actual == level and self.volume() == actual:
                    return actual
        try:
            self._app.setSoundVolume_(level)
            if _confirmed(lambda: self.volume() == level):
                return level
        except Exception as exc:
            raise MusicAppError("Music.app rejected the volume change.") from exc
        raise MusicAppError(f"Requested volume {level}, but Music.app reports {self.volume()}.")

    def set_shuffle(self, enabled: bool):
        self._ensure_running()
        self._app.setShuffleEnabled_(enabled)

    def set_repeat(self, mode: str):
        self._ensure_running()
        code = REPEAT_MODES.get(mode)
        if code is None:
            raise MusicAppError(f"Invalid repeat mode: {mode!r}. Use 'off', 'one', or 'all'.")
        self._app.setSongRepeat_(code)

    def play_track(self, persistent_id: str):
        self._ensure_running()
        self._play(self._find_track(persistent_id), persistent_id, "track")

    def play_playlist(self, playlist_name: str) -> None:
        self._ensure_running()
        playlist = self._find_playlist(playlist_name)
        self._play(playlist, str(playlist.persistentID()), "playlist")

    def _play(self, item, persistent_id: str, kind: str) -> None:
        item.playOnce_(False)
        self._stream_player = None
        current = self._app.currentTrack if kind == "track" else self._app.currentPlaylist

        def started() -> bool:
            try:
                if PLAYER_STATES.get(self._app.playerState()) != "playing":
                    return False
                item = current()
                return bool(item and str(item.persistentID()) == persistent_id)
            except Exception:
                return False

        if not _wait_until(started, timeout=2):
            raise MusicAppError(f"Could not confirm playback of the requested {kind}.")

    def search_library(self, query: str, limit: int = 10) -> list[Track]:
        self._ensure_running()
        self._search_results.clear()
        library = self._library_playlist()
        if library is None:
            return []
        return _read_tracks(library.searchFor_only_(query, 0) or (), limit, cache=self._search_results)

    def recently_played(self, limit: int = 10) -> list[Track]:
        self._ensure_running()
        try:
            tracks = self._library_playlist().tracks()
            dates = _bulk_values(tracks, b"playedDate")
            if dates is not None:
                return _read_tracks((tracks[i] for i in _recent_indices(dates, limit)), limit)
            from Foundation import NSSortDescriptor
            sort = NSSortDescriptor.sortDescriptorWithKey_ascending_("playedDate", False)
            return _read_tracks(tracks.sortedArrayUsingDescriptors_([sort]), limit, played_only=True)
        except Exception:
            return []

    def get_library_stats(self) -> dict:
        self._ensure_running()
        lib = self._library_playlist()
        if lib is None:
            return {"error": "No library found"}
        tracks = lib.tracks()
        count = len(tracks) if tracks is not None else 0
        try:
            total_time = float(lib.duration()) if count else 0
        except Exception:
            total_time = 0
        if count and total_time <= 0:
            durations = _bulk_values(tracks, b"duration")
            if durations is None:
                total_time = sum(float(t.duration() or 0) for t in tracks)
            else:
                total_time = sum(filter(None, durations))
        return {
            "track_count": count,
            "total_hours": round(total_time / 3600, 1),
        }

    def list_playlists(self) -> list[dict]:
        self._ensure_running()
        playlists = []
        for playlist in self._app.sources()[0].userPlaylists():
            try:
                tracks = playlist.tracks()
                playlists.append({"name": str(playlist.name()), "track_count": len(tracks) if tracks is not None else 0})
            except Exception:
                continue
        return playlists

    def get_playlist_tracks(self, playlist_name: str, limit: int = 25) -> list[Track]:
        self._ensure_running()
        return _read_tracks(self._find_playlist(playlist_name).tracks(), limit)

    def _find_track(self, persistent_id: str):
        cached = self._search_results.get(persistent_id)
        if cached is not None:
            with suppress(Exception):
                if str(cached.persistentID()) == persistent_id:
                    return cached
            del self._search_results[persistent_id]

        lib = self._library_playlist()
        if lib is None:
            raise MusicAppError("No library found")
        tracks = lib.tracks()
        ids = _bulk_values(tracks, b"persistentID")
        if ids is not None:
            try:
                index = ids.index(persistent_id)
            except ValueError:
                raise MusicAppError(f"Track not found: {persistent_id}") from None
            with suppress(Exception):
                candidate = tracks[index]
                if str(candidate.persistentID()) == persistent_id:
                    return candidate

        for track in tracks:
            with suppress(Exception):
                if str(track.persistentID()) == persistent_id:
                    return track
        raise MusicAppError(f"Track not found: {persistent_id}")

    def _find_playlist(self, name: str):
        playlists = self._app.sources()[0].userPlaylists()
        target = name.lower()
        with suppress(Exception):
            match = playlists.objectWithName_(name)
            if match and str(match.name()).lower() == target:
                return match
        for playlist in playlists:
            with suppress(Exception):
                if str(playlist.name()).lower() == target:
                    return playlist
        raise MusicAppError(f"Playlist not found: {name!r}")

    def _library_playlist(self):
        try:
            return self._app.sources()[0].libraryPlaylists()[0]
        except Exception:
            return None


def _start_store_player(store_id: str):
    import MediaPlayer as MP
    from Foundation import NSDate, NSRunLoop

    player = MP.MPMusicPlayerController.systemMusicPlayer()
    descriptor = MP.MPMusicPlayerStoreQueueDescriptor.alloc().initWithStoreIDs_([store_id])
    player.setQueueWithDescriptor_(descriptor)
    player.prepareToPlay()

    loop = NSRunLoop.currentRunLoop()
    deadline = time.monotonic() + 5
    prepared = getattr(player, "isPreparedToPlay", None)
    while time.monotonic() < deadline:
        loop.runMode_beforeDate_("NSDefaultRunLoopMode", NSDate.dateWithTimeIntervalSinceNow_(0.05))
        if player.playbackState() == MP.MPMusicPlaybackStatePlaying:
            return player
        if prepared and prepared():
            break

    player.play()
    deadline = time.monotonic() + 1
    while player.playbackState() != MP.MPMusicPlaybackStatePlaying:
        if time.monotonic() >= deadline:
            raise MusicAppError(f"Could not play store track {store_id}. Check Apple Music permissions.")
        loop.runMode_beforeDate_("NSDefaultRunLoopMode", NSDate.dateWithTimeIntervalSinceNow_(0.05))
    return player
