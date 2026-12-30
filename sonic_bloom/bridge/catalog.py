import time

import httpx
import jwt

from sonic_bloom.config import Config


class CatalogClient:
    def __init__(self, config: Config):
        self._config = config
        self._url = f"https://api.music.apple.com/v1/catalog/{config.storefront}/search"
        self._token_expiry = 0
        self._client = httpx.Client(timeout=10)

    def close(self) -> None:
        self._client.close()

    def search(self, query: str, limit: int = 5) -> list[dict]:
        now = int(time.time())
        if now >= self._token_expiry:
            config = self._config
            expiry = now + 15777000
            token = jwt.encode(
                {"iss": config.apple_music_team_id, "iat": now, "exp": expiry},
                config.apple_music_key_path.read_text(), algorithm="ES256",
                headers={"kid": config.apple_music_key_id},
            )
            self._client.headers["Authorization"] = f"Bearer {token}"
            self._token_expiry = expiry - 60
        resp = self._client.get(self._url, params={"term": query, "types": "songs", "limit": limit})
        resp.raise_for_status()
        songs = resp.json().get("results", {}).get("songs", {}).get("data", [])
        return [self._parse_song(song) for song in songs]

    @staticmethod
    def _parse_song(song: dict) -> dict:
        attrs = song.get("attributes", {})
        return {
            "store_id": song.get("id", ""),
            "name": attrs.get("name", ""),
            "artist": attrs.get("artistName", ""),
            "album": attrs.get("albumName", ""),
            "duration_ms": attrs.get("durationInMillis", 0),
            "genre": (attrs.get("genreNames") or [""])[0],
            "url": attrs.get("url", ""),
        }
