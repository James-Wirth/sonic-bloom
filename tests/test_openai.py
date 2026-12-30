import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sonic_bloom.agent import MusicAgent
from sonic_bloom.providers.openai import OpenAIProvider


def chunk(*, text=None, arguments=None, finish=None):
    calls = []
    if arguments is not None:
        function = SimpleNamespace(name="set_volume", arguments=arguments)
        calls.append(SimpleNamespace(index=0, id="call-1", function=function))
    delta = SimpleNamespace(content=text, tool_calls=calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish)])


class OpenAIStreamTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sonic_bloom.agent.build_system", return_value="test"))
        provider = OpenAIProvider.__new__(OpenAIProvider)
        provider._client = Mock()
        provider.model = "test"
        provider._max_tokens = 100
        self.create = provider._client.chat.completions.create
        self.agent = MusicAgent(provider)

    def test_trailing_usage_chunk_preserves_tool_call(self):
        self.create.side_effect = [
            [
                chunk(arguments='{"vol'),
                chunk(arguments='ume": 20}'),
                chunk(finish="tool_calls"),
                SimpleNamespace(choices=[]),
            ],
            [chunk(text="Done"), chunk(finish="stop")],
        ]
        with patch("sonic_bloom.agent.execute", return_value={"volume": 20}) as execute:
            events = list(self.agent.chat("volume 20"))
        execute.assert_called_once_with("set_volume", {"volume": 20})
        self.assertEqual(events[-1], "Done")
        messages = self.create.call_args.kwargs["messages"]
        self.assertEqual(messages[-1]["role"], "tool")
        self.assertEqual(messages[-1]["tool_call_id"], "call-1")

    def test_interrupted_tool_stream_never_runs_or_leaks_into_next_turn(self):
        self.create.side_effect = [
            [chunk(arguments='{"volume": 20}'), chunk(finish="length")],
            [chunk(text="OK", finish="stop")],
        ]
        with patch("sonic_bloom.agent.execute") as execute:
            with self.assertRaisesRegex(ValueError, "incomplete tool call"):
                list(self.agent.chat("volume 20"))
            self.assertEqual(list(self.agent.chat("hello")), ["OK"])
            execute.assert_not_called()
        self.assertEqual(self.create.call_args.kwargs["messages"][1:], [
            {"role": "user", "content": "hello"},
        ])

    def test_reasoning_is_disabled_only_for_gpt_6(self):
        for model, effort in (("gpt-6-luna", "none"), ("gpt-4o-mini", None), ("llama3.1", None)):
            with self.subTest(model=model):
                self.agent.provider.model = model
                self.create.return_value = [chunk(text="OK", finish="stop")]
                list(self.agent.chat("hello"))
                request = self.create.call_args.kwargs
                self.assertEqual(request.get("reasoning_effort"), effort)
                self.assertEqual(request["max_completion_tokens"], 100)
                self.assertNotIn("max_tokens", request)

    def test_empty_stream_has_clear_error(self):
        self.create.return_value = []
        with self.assertRaisesRegex(ValueError, "empty response"):
            list(self.agent.chat("hello"))
