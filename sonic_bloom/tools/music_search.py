import httpx

from sonic_bloom.bridge import get_music
from sonic_bloom.config import Config

_catalog = None
_itunes: httpx.Client | None = None


def close_search_clients() -> None:
    global _catalog, _itunes
    if _itunes is not None:
        _itunes.close()
        _itunes = None
    if _catalog is not None:
        _catalog.close()
        _catalog = None


def _itunes_search(query: str, limit: int = 5) -> list[dict]:
    global _itunes
    if _itunes is None:
        _itunes = httpx.Client(timeout=10)
    resp = _itunes.get(
        "https://itunes.apple.com/search",
        params={"term": query, "media": "music", "entity": "song", "limit": limit},
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ValueError("Invalid iTunes search response")
    results = []
    for item in data["results"]:
        if not isinstance(item, dict) or not item.get("trackId"):
            continue
        results.append({
            "store_id": str(item.get("trackId", "")),
            "name": str(item.get("trackName") or ""),
            "artist": str(item.get("artistName") or ""),
            "album": str(item.get("collectionName") or ""),
            "duration_ms": item.get("trackTimeMillis", 0),
            "genre": item.get("primaryGenreName", ""),
        })
    return results


def search_library(query: str, limit: int = 10) -> dict:
    tracks = get_music().search_library(query, limit=limit)
    return {"results": [t.as_dict() for t in tracks], "source": "library"}


def search_catalog(query: str, limit: int = 5) -> dict:
    global _catalog
    if _catalog is None:
        config = Config.load()
        if not config.catalog_available:
            return {"error": "Apple Music catalog not configured"}
        from sonic_bloom.bridge.catalog import CatalogClient
        _catalog = CatalogClient(config)
    results = _catalog.search(query, limit=limit)
    return {"results": results, "source": "catalog"}


def search_itunes(query: str, limit: int = 5) -> dict:
    results = _itunes_search(query, limit=limit)
    return {"results": results, "source": "itunes"}


def search_and_play(query: str) -> dict:
    music = get_music()
    if tracks := music.search_library(query, limit=1):
        music.play_track(tracks[0].persistent_id)
        return {"status": "playing", "source": "library", "track": tracks[0].as_dict()}
    for search in (search_catalog, search_itunes):
        response = search(query, limit=1)
        if results := response.get("results"):
            music.play_store_track(results[0]["store_id"])
            return {"status": "playing", "source": response["source"], "track": results[0]}
    return {"error": f"No results found for: {query}"}


def play_from_itunes(store_id: str, name: str = "", artist: str = "", album: str = "") -> dict:
    music = get_music()
    music.play_store_track(store_id)
    track = music.current_track()
    if track:
        return {"status": "playing", "track": track.as_dict()}
    return {"status": "playing", "track": {"name": name, "artist": artist, "album": album}}
