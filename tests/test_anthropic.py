import unittest
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from anthropic.types import TextBlock, ThinkingBlock, ToolUseBlock

from sonic_bloom.agent import MusicAgent
from sonic_bloom.providers.anthropic import AnthropicProvider

THINKING = ThinkingBlock(type="thinking", thinking="", signature="signed")
CALL = ToolUseBlock(type="tool_use", id="1", name="pause", input={})


def text(value):
    return TextBlock(type="text", text=value)


class AnthropicTests(unittest.TestCase):
    def setUp(self):
        self.provider = AnthropicProvider("dummy", "test")
        self.provider._client = Mock()
        self.provider._client.messages.stream.side_effect = self.stream
        self.agent = MusicAgent(self.provider)
        self.requests = []
        self.replies = []
        self.enterContext(patch("sonic_bloom.agent.execute", return_value={}))
        self.build = self.enterContext(patch("sonic_bloom.agent.build_system", return_value="first"))

    def stream(self, **request):
        self.requests.append(deepcopy(request))
        reason, *blocks = self.replies.pop(0)
        message = SimpleNamespace(content=blocks, stop_reason=reason)
        return nullcontext(Mock(text_stream=iter(()), get_final_message=lambda: message))

    def sent_types(self):
        return [
            [block["type"] for block in msg["content"]]
            for msg in self.requests[-1]["messages"] if msg["role"] == "assistant"
        ]

    def test_thinking_is_kept_during_a_turn_and_dropped_before_the_next(self):
        self.replies = [
            ("tool_use", THINKING, CALL), ("end_turn", THINKING, text("Done")), ("end_turn", text("OK")),
        ]
        list(self.agent.chat("pause"))
        self.assertEqual(self.sent_types(), [["thinking", "tool_use"]])
        self.assertEqual(self.requests[0]["system"], self.requests[1]["system"])
        self.build.return_value = "second"
        list(self.agent.chat("thanks"))
        self.assertEqual(self.sent_types(), [["tool_use"], ["text"]])

    def test_truncated_responses_do_not_leak_into_next_turn(self):
        for blocks, error in (((THINKING,), "empty response"), ((THINKING, CALL), "incomplete tool call")):
            with self.subTest(error=error):
                self.replies = [("max_tokens", *blocks), ("end_turn", text("OK"))]
                with self.assertRaisesRegex(ValueError, error):
                    list(self.agent.chat("pause"))
                list(self.agent.chat("hello"))
                self.assertEqual(self.requests[-1]["messages"], [{"role": "user", "content": "hello"}])
                self.agent.reset()

    def test_simple_completion_skips_thinking(self):
        self.provider._client.messages.create.return_value = SimpleNamespace(content=[THINKING, text("{}")])
        self.assertEqual(self.provider.simple_completion([]), "{}")
