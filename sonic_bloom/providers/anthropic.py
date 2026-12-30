from collections.abc import Generator

import anthropic

from sonic_bloom.providers import Provider, TurnResult


class AnthropicProvider(Provider):
    def __init__(self, api_key: str, model: str, max_tokens: int = 4096):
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
        types = {block["type"] for block in content}
        if not types & {"text", "tool_use"}:
            raise ValueError("The provider returned an empty response.")
        if "tool_use" in types and response.stop_reason != "tool_use":
            raise ValueError("The provider returned an incomplete tool call.")
        return TurnResult(content, response.stop_reason)

    def simple_completion(self, messages: list[dict], system: str | None = None) -> str:
        response = self._client.messages.create(
            model=self.model, max_tokens=self._max_tokens, messages=messages,
            **({"system": system} if system else {}),
        )
        return "".join(block.text for block in response.content if block.type == "text")
