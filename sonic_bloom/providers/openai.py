import json
from collections.abc import Generator

from sonic_bloom.providers import Provider, TurnResult


def _to_openai_messages(messages: list[dict], system: str | None) -> list[dict]:
    out = [{"role": "system", "content": system}] if system else []
    for msg in messages:
        content = msg["content"]
        if isinstance(content, str):
            out.append(msg)
        elif msg["role"] == "user":
            out.extend(
                {"role": "tool", "tool_call_id": b["tool_use_id"], "content": b["content"]}
                for b in content
            )
        else:
            text = "\n".join(b["text"] for b in content if b["type"] == "text")
            assistant = {"role": "assistant", "content": text or None}
            calls = [
                {
                    "id": b["id"], "type": "function",
                    "function": {"name": b["name"], "arguments": json.dumps(b["input"])},
                }
                for b in content if b["type"] == "tool_use"
            ]
            if calls:
                assistant["tool_calls"] = calls
            out.append(assistant)
    return out


class OpenAIProvider(Provider):
    def __init__(self, api_key: str, model: str, max_tokens: int = 1024, base_url: str | None = None):
        try:
            from openai import OpenAI
        except ImportError:
            raise ImportError("Install the OpenAI provider with: pip install 'sonic-bloom[openai]'") from None
        self._client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model
        self._max_tokens = max_tokens

    def _reasoning(self) -> dict[str, str]:
        return {"reasoning_effort": "none"} if self.model.startswith("gpt-6") else {}

    def stream_turn(
        self, messages: list[dict], system: str, tools: list[dict],
    ) -> Generator[str, None, TurnResult]:
        stream = self._client.chat.completions.create(
            model=self.model, max_completion_tokens=self._max_tokens, stream=True,
            messages=_to_openai_messages(messages, system),
            tools=[{"type": "function", "function": tool} for tool in tools],
            **self._reasoning(),
        )
        text = []
        pending = {}
        finish = None
        for chunk in stream:
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            finish = choice.finish_reason or finish
            delta = choice.delta
            if not delta:
                continue
            if delta.content:
                text.append(delta.content)
                yield delta.content
            for part in delta.tool_calls or ():
                if part.index not in pending:
                    pending[part.index] = {"id": "", "name": "", "arguments": []}
                entry = pending[part.index]
                if part.id:
                    entry["id"] = part.id
                if fn := part.function:
                    if fn.name:
                        entry["name"] = fn.name
                    if fn.arguments:
                        entry["arguments"].append(fn.arguments)

        if not text and not pending:
            raise ValueError("The provider returned an empty response.")
        if pending and finish not in ("tool_calls", "stop"):
            raise ValueError("The provider returned an incomplete tool call.")

        content = [{"type": "text", "text": "".join(text)}] if text else []
        for _, entry in sorted(pending.items()):
            args = json.loads("".join(entry["arguments"]) or "{}")
            content.append({"type": "tool_use", "id": entry["id"], "name": entry["name"], "input": args})
        return TurnResult(content, "tool_use" if pending else "end_turn")

    def simple_completion(self, messages: list[dict], system: str | None = None) -> str:
        response = self._client.chat.completions.create(
            model=self.model, max_completion_tokens=self._max_tokens,
            messages=_to_openai_messages(messages, system), **self._reasoning(),
        )
        return response.choices[0].message.content or ""
