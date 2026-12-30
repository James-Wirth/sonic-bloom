import queue
import re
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

    def test_wrapped_questions_keep_their_indent(self):
        from sonic_bloom.cli.selection import print_question

        self.console.width = 30
        print_question(self.console, "Which of these [live] songs should I play?")
        self.assertEqual(self.output.getvalue().splitlines(), ["  ? Which of these [live]", "    songs should I play?"])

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

    def test_blocks_are_separated_by_exactly_one_blank_line(self):
        from sonic_bloom.agent import AskUser, ToolEnd, ToolStart
        from sonic_bloom.bridge.events import MusicEvent

        track = {"name": "Title", "artist": "Artist"}

        def chat(_):
            yield "Let me check."
            yield AskUser("Which one?", ["A", "B"])
            yield ToolStart("play_track")
            yield ToolEnd({"now_playing": track})
            yield "Now playing."

        self.cli.agent = Mock(chat=chat)
        self.cli.event_queue.put(MusicEvent("Playing", "Earlier", "Artist"))
        with (
            patch("sonic_bloom.cli.selection.read_key", return_value="enter"),
            patch("sonic_bloom.cli.display.get_music") as music,
            patch("sonic_bloom.cli.commands.get_music"),
        ):
            state = music.return_value.player_state.return_value
            state.current_track.as_dict.return_value = track
            inputs = iter(["play", "/pause", "/help", "/unknown", "quit"])

            def typed(_):
                text = next(inputs)
                self.output.write(f"> {text}\n")
                return text

            with patch.object(self.console, "input", side_effect=typed):
                self.cli.loop()
        output = self.output.getvalue()
        self.assertNotIn("\n\n\n", output)
        self.assertEqual([line for line in output.splitlines() if line != line.rstrip()], [])
        for text in ("Let me check.", "? Which one?", "Now playing.", "paused"):
            self.assertRegex(output, rf"\n\n[^\n]*{re.escape(text)}")

    def test_output_fits_narrow_and_wide_terminals(self):
        from sonic_bloom.cli.layout import MAX_WIDTH, Block

        for width in (24, 80, 200):
            with self.subTest(width=width):
                output = StringIO()
                Console(file=output, width=width).print(Block("word " * 60))
                lines = output.getvalue().splitlines()
                self.assertTrue(all(line.startswith("  ") and line == line.rstrip() for line in lines))
                self.assertLessEqual(max(map(len, lines)), min(width, MAX_WIDTH))

    def test_resume_never_pauses(self):
        from sonic_bloom.tools import music_control

        with patch.object(music_control, "get_music") as music:
            music.return_value.is_playing.return_value = True
            self.assertEqual(music_control.resume(), {"state": "playing"})
            music.return_value.playpause.assert_not_called()
