from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

CONFIG_DIR = Path.home() / ".sonic-bloom"
CONFIG_FILE = CONFIG_DIR / "config.toml"

PROVIDER_DEFAULTS = {
    "anthropic": {"model": "claude-haiku-4-5-20251001"},
    "openai": {"model": "gpt-4o-mini"},
    "ollama": {"model": "llama3.1", "base_url": "http://localhost:11434/v1"},
}

_API_KEY_ENV = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
}


def save_provider(provider: str, api_key: str | None = None) -> None:
    import tomlkit

    document = tomlkit.document()
    if CONFIG_FILE.exists():
        document = tomlkit.parse(CONFIG_FILE.read_text(encoding="utf-8"))
    document["provider"] = provider
    if api_key:
        if provider not in document:
            document[provider] = tomlkit.table()
        document[provider]["api_key"] = api_key

    content = tomlkit.dumps(document)
    tomllib.loads(content)
    write_private(CONFIG_FILE, content)


def write_private(destination: Path, content: str) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = NamedTemporaryFile(dir=destination.parent, mode="w", encoding="utf-8", delete=False)
    path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(content)
        path.replace(destination)
    finally:
        path.unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class Config:
    provider: str = "anthropic"
    model: str = PROVIDER_DEFAULTS["anthropic"]["model"]
    api_key: str | None = None
    base_url: str | None = None
    apple_music_key_id: str | None = None
    apple_music_team_id: str | None = None
    apple_music_key_path: Path | None = None
    storefront: str = "us"

    @classmethod
    def load(cls) -> Config:
        try:
            with CONFIG_FILE.open("rb") as file:
                settings = tomllib.load(file)
        except FileNotFoundError:
            settings = {}

        provider = os.getenv("SONIC_BLOOM_PROVIDER") or settings.get("provider", "anthropic")
        defaults = PROVIDER_DEFAULTS.get(provider, {})
        section = settings.get(provider, {})
        apple = settings.get("apple_music", {})
        env_key = _API_KEY_ENV.get(provider)
        key_path = os.getenv("APPLE_MUSIC_KEY_PATH") or apple.get("key_path")
        return cls(
            provider=provider,
            model=(
                os.getenv("SONIC_BLOOM_MODEL") or section.get("model") or settings.get("model")
                or defaults.get("model", PROVIDER_DEFAULTS["anthropic"]["model"])
            ),
            api_key=(env_key and os.getenv(env_key)) or section.get("api_key") or settings.get("api_key"),
            base_url=section.get("base_url") or defaults.get("base_url"),
            apple_music_key_id=os.getenv("APPLE_MUSIC_KEY_ID") or apple.get("key_id"),
            apple_music_team_id=os.getenv("APPLE_MUSIC_TEAM_ID") or apple.get("team_id"),
            apple_music_key_path=Path(key_path).expanduser() if key_path else None,
            storefront=os.getenv("APPLE_MUSIC_STOREFRONT") or apple.get("storefront", "us"),
        )

    @property
    def catalog_available(self) -> bool:
        return bool(
            self.apple_music_key_id
            and self.apple_music_team_id
            and self.apple_music_key_path
            and self.apple_music_key_path.exists()
        )
