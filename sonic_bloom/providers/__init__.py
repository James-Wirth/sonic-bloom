from collections.abc import Generator
from dataclasses import dataclass
from typing import Any, Protocol

from sonic_bloom.config import PROVIDER_DEFAULTS, Config


@dataclass(slots=True)
class TurnResult:
    content: list[dict]
    stop_reason: str


class Provider(Protocol):
    model: str
    _client: Any

    def list_models(self) -> list[str]:
        client = self._client.with_options(timeout=5, max_retries=0)
        return sorted(item.id for item in client.models.list())

    def stream_turn(
        self, messages: list[dict], system: str, tools: list[dict],
    ) -> Generator[str, None, TurnResult]: ...

    def simple_completion(self, messages: list[dict], system: str | None = None) -> str: ...


def make_provider(config: Config) -> Provider:
    if config.provider == "anthropic":
        from sonic_bloom.providers.anthropic import AnthropicProvider
        return AnthropicProvider(config.api_key, config.model)
    if config.provider in ("openai", "ollama"):
        from sonic_bloom.providers.openai import OpenAIProvider
        key = "ollama" if config.provider == "ollama" else config.api_key
        url = config.base_url or PROVIDER_DEFAULTS[config.provider].get("base_url")
        return OpenAIProvider(key, config.model, base_url=url)
    raise ValueError(f"Unknown provider: {config.provider!r}")
