from collections.abc import Generator

import anthropic

from sonic_bloom.providers import Provider, TurnResult


class AnthropicProvider(Provider):
    def __init__(self, api_key: str, model: str, max_tokens: int = 1024):
        self._client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self._max_tokens = max_tokens

    def stream_turn(
        self, messages: list[dict], system: str, tools: list[dict],
    ) -> Generator[str, None, TurnResult]:
        schemas = [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in tools
        ]
        with self._client.messages.stream(
            model=self.model, max_tokens=self._max_tokens, system=system, tools=schemas, messages=messages,
        ) as stream:
            yield from stream.text_stream
            response = stream.get_final_message()

        content = [block.model_dump(exclude_none=True) for block in response.content]
        return TurnResult(content, response.stop_reason)

    def simple_completion(self, messages: list[dict], system: str | None = None) -> str:
        response = self._client.messages.create(
            model=self.model, max_tokens=self._max_tokens, messages=messages,
            **({"system": system} if system else {}),
        )
        return response.content[0].text
