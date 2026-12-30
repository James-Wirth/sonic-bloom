from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from sonic_bloom.config import CONFIG_DIR, write_private

if TYPE_CHECKING:
    from sonic_bloom.bridge.events import MusicEvent

HISTORY_FILE = CONFIG_DIR / "history.json"
MAX_ENTRIES = 200


def _load(path: Path) -> list[dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(data, list) or not all(isinstance(e, dict) and e.get("name") for e in data):
        raise ValueError("Invalid play history")
    return data


def recent_plays(limit: int = 10) -> list[dict]:
    try:
        return _load(HISTORY_FILE)[::-1][:max(0, limit)]
    except (OSError, ValueError):
        return []


def _period(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def _pattern(entries: list[dict]) -> str | None:
    last = entries[-1]
    artist = last["artist"]
    if not artist or not last.get("outcome"):
        return None
    matches = [
        e for e in entries
        if e.get("artist") == artist and e.get("outcome") == last["outcome"]
    ]
    if last["outcome"] == "completed":
        period = last["period"]
        if sum(e.get("period") == period for e in matches) == 2:
            return f"Often listens through {artist} tracks during the {period}."
    elif sum(e["name"] == last["name"] for e in matches) == 2:
        return f"Changed away from {last['name']} by {artist} early twice. Prefer alternatives."
    return None


class ListeningHistory:
    def __init__(self, path: Path = HISTORY_FILE):
        self.path = path
        self.reset()

    def reset(self) -> None:
        self.current: dict | None = None
        self.started: datetime | None = None
        self.elapsed = 0.0

    def observe(self, event: MusicEvent) -> str | None:
        if event.state not in ("Playing", "Paused", "Stopped"):
            return None
        if self.started:
            self.elapsed += max(0, (event.at - self.started).total_seconds())
            self.started = None
        if event.state == "Paused":
            return None

        playing = event.state == "Playing"
        if playing:
            self.started = event.at
            if not event.name:
                return None
            if self.current and (event.name, event.artist or "") == (
                self.current["name"], self.current["artist"]
            ):
                if event.duration:
                    self.current["duration"] = event.duration
                return None
        elif not self.current:
            return None

        entries = _load(self.path)
        pattern = None
        if self.current and entries and entries[-1].get("played_at") == self.current["played_at"]:
            duration = self.current["duration"]
            if duration > 0 and self.elapsed >= duration * 0.9:
                self.current["outcome"] = "completed"
            elif playing and duration > 0 and self.elapsed < min(30, duration * 0.25):
                self.current["outcome"] = "early_change"
            entries[-1] = self.current
            pattern = _pattern(entries)

        self.elapsed = 0
        self.current = None
        if playing:
            self.current = {
                "name": event.name,
                "artist": event.artist or "",
                "album": event.album or "",
                "played_at": event.at.isoformat(),
                "period": _period(event.at.hour),
                "duration": event.duration,
            }
            entries.append(self.current)
        write_private(self.path, json.dumps(entries[-MAX_ENTRIES:], ensure_ascii=False))
        return pattern
