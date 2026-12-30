import json
from collections.abc import Generator
from dataclasses import dataclass

from sonic_bloom.providers import Provider
from sonic_bloom.soul.prompts import build_system
from sonic_bloom.tools import execute, get_tools

MAX_TOOL_ITERATIONS = 10
MAX_HISTORY_TURNS = 12


@dataclass(slots=True)
class ToolStart:
    name: str


@dataclass(slots=True)
class ToolEnd:
    result: dict


@dataclass(slots=True)
class AskUser:
    question: str
    options: list[str] | None = None


AgentEvent = str | ToolStart | ToolEnd | AskUser


class MusicAgent:
    def __init__(self, provider: Provider, soul_content: str | None = None):
        self.provider = provider
        self.default_model = provider.model
        self._soul_content = soul_content
        self._private = False
        self._messages: list[dict] = []

    def set_preferences(self, content: str | None, *, private: bool) -> None:
        self._private = private
        self._soul_content = None if private else content

    def chat(self, user_input: str) -> Generator[AgentEvent, str | None, None]:
        start = len(self._messages)
        self._messages.append({"role": "user", "content": user_input})
        try:
            yield from self._run_turn()
        except BaseException:
            del self._messages[start:]
            raise

        for msg in self._messages[start:]:
            if msg["role"] == "assistant":
                msg["content"] = [b for b in msg["content"] if b["type"] not in ("thinking", "redacted_thinking")]

        prompts = [
            i for i, msg in enumerate(self._messages)
            if msg["role"] == "user" and isinstance(msg["content"], str)
        ]
        if len(prompts) > MAX_HISTORY_TURNS:
            del self._messages[:prompts[-MAX_HISTORY_TURNS]]

    def _run_turn(self) -> Generator[AgentEvent, str | None, None]:
        system = build_system(self._soul_content, private=self._private)
        tools = get_tools(private=self._private)
        for _ in range(MAX_TOOL_ITERATIONS):
            result = yield from self.provider.stream_turn(messages=self._messages, system=system, tools=tools)
            self._messages.append({"role": "assistant", "content": result.content})
            if result.stop_reason != "tool_use":
                return

            results = []
            for call in result.content:
                if call["type"] != "tool_use":
                    continue
                name, args = call["name"], call["input"]
                if name == "ask_user":
                    answer = yield AskUser(args.get("question", ""), args.get("options"))
                    content = f"User answered: {answer or '(no answer)'}"
                else:
                    yield ToolStart(name)
                    try:
                        if self._private and name == "recently_played":
                            raise ValueError("Play history is unavailable in private mode")
                        output = execute(name, args)
                    except Exception as exc:
                        output = {"error": str(exc)}
                    yield ToolEnd(output)
                    content = json.dumps(output, default=str)
                results.append({"type": "tool_result", "tool_use_id": call["id"], "content": content})
            self._messages.append({"role": "user", "content": results})

    def reset(self) -> None:
        self._messages.clear()
