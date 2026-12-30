import queue
import unittest
from io import StringIO
from unittest.mock import Mock, patch

import httpx
from rich.console import Console

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge.scripting_bridge import Track
from sonic_bloom.cli import SonicBloomCLI
from sonic_bloom.providers import TurnResult
from sonic_bloom.tools import music_search


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.itunes = self.enterContext(patch.object(music_search, "_itunes"))
        self.output = StringIO()
        self.console = Console(file=self.output, width=100)
        preferences = Mock(private=False)
        preferences.command.return_value = False
        self.cli = SonicBloomCLI(self.console, MusicAgent(Mock()), queue.Queue(), preferences)

    def run_cli(self, *inputs):
        with patch.object(self.console, "input", side_effect=[*inputs, "quit"]):
            self.cli.loop()
        return self.output.getvalue()

    def test_search_errors_leave_cli_usable(self):
        request = httpx.Request("GET", "https://itunes.apple.com/search")
        music = self.enterContext(patch("sonic_bloom.cli.commands.get_music")).return_value
        music.search_library.return_value = []
        failures = [
            httpx.ConnectError("offline"),
            httpx.ReadTimeout("timeout"),
            httpx.Response(503, request=request),
            httpx.Response(200, text="invalid", request=request),
            httpx.Response(200, json={"results": None}, request=request),
        ]
        self.itunes.get.side_effect = failures
        output = self.run_cli(*(["/search test"] * len(failures)), "/help")
        self.assertEqual(output.count("iTunes search failed"), len(failures))
        self.assertIn("/playlist", output)

    def test_search_uses_itunes_only_after_library_miss(self):
        music = self.enterContext(patch("sonic_bloom.cli.commands.get_music")).return_value
        music.search_library.side_effect = [[Track("Local [live]", "Artist", "", 0, "1")], []]
        response = httpx.Response(
            200,
            request=httpx.Request("GET", "https://itunes.apple.com/search"),
            json={"results": [{"trackId": 123, "trackName": "Remote [edit]"}]},
        )
        self.itunes.get.return_value = response
        output = self.run_cli("/search local", "/search remote")
        self.itunes.get.assert_called_once()
        self.assertEqual(self.itunes.get.call_args.kwargs["params"]["term"], "remote")
        self.assertIn("Local [live]", output)
        self.assertIn("Remote [edit]", output)

    def test_help_and_usage_render_bracketed_arguments(self):
        with patch("sonic_bloom.cli.commands.get_music"):
            output = self.run_cli("/help", "/repeat bad", "/shuffle bad", "/history bad")
        self.assertIn("[name]", output)
        for argument in ("[count]", "[off|one|all]", "[on|off]"):
            self.assertEqual(output.count(argument), 2)

    def test_cancelled_question_aborts_turn_and_keeps_prior_history(self):
        blocks = [
            {"type": "tool_use", "id": "ask", "name": "ask_user",
             "input": {"question": "Which?", "options": ["A", "B"]}},
            {"type": "tool_use", "id": "play", "name": "play_track", "input": {"persistent_id": "A"}},
        ]
        messages_seen = []

        def stream_turn(messages, **kwargs):
            messages_seen.append(messages.copy())
            if messages[-1]["content"] == "choose":
                return TurnResult(blocks, "tool_use")
            yield "OK"
            return TurnResult([{"type": "text", "text": "OK"}], "end_turn")

        self.cli.agent = MusicAgent(Mock(stream_turn=stream_turn))
        with (
            patch("sonic_bloom.agent.build_system", return_value="test"),
            patch("sonic_bloom.cli.selection.read_key", side_effect=KeyboardInterrupt),
            patch("sonic_bloom.agent.execute") as execute,
        ):
            output = self.run_cli("hello", "choose", "again")
        execute.assert_not_called()
        self.assertIn("Cancelled", output)
        self.assertEqual(len(messages_seen), 3)
        self.assertEqual([m["content"] for m in messages_seen[-1]], [
            "hello", [{"type": "text", "text": "OK"}], "again",
        ])

    def test_stream_renders_by_frame_and_keeps_final_playback_result(self):
        from rich.markdown import Markdown

        from sonic_bloom.agent import ToolEnd, ToolStart
        from sonic_bloom.cli.display import stream_response

        track = {"name": "Title", "artist": "Artist"}

        def chat(_):
            yield ToolStart("play_track")
            yield ToolEnd({"now_playing": track})
            yield from ["**song** "] * 100

        with patch("sonic_bloom.cli.display.Markdown", wraps=Markdown) as markdown:
            response = stream_response(self.console, Mock(chat=chat), "play")
        self.assertEqual(response, ("**song** " * 100, track))
        self.assertIn("song", self.output.getvalue())
        self.assertLess(markdown.call_count, 10)
