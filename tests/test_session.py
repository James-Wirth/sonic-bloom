import queue
import unittest
from io import StringIO
from unittest.mock import Mock, patch

from rich.console import Console

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge.events import MusicEvent
from sonic_bloom.cli import SonicBloomCLI
from sonic_bloom.providers import TurnResult
from sonic_bloom.tools import music_search


class SessionTests(unittest.TestCase):
    def test_catalog_reuses_client_and_token_until_closed(self):
        config = Mock(catalog_available=True)
        config.apple_music_key_path.read_text.return_value = "dummy"
        with (
            patch.object(music_search, "_catalog", None),
            patch.object(music_search.Config, "load", return_value=config),
            patch("sonic_bloom.bridge.catalog.httpx.Client") as client,
            patch("sonic_bloom.bridge.catalog.jwt.encode", return_value="dummy") as encode,
        ):
            client.return_value.get.return_value.json.return_value = {}
            music_search.search_catalog("first")
            music_search.search_catalog("second")
            self.assertEqual(client.return_value.get.call_count, 2)
            client.assert_called_once()
            encode.assert_called_once()
            music_search.close_search_clients()
            client.return_value.close.assert_called_once()
            self.assertIsNone(music_search._catalog)

    def test_itunes_client_is_reused_and_closed(self):
        with (
            patch.object(music_search, "_itunes", None),
            patch.object(music_search, "_catalog", None),
            patch("httpx.Client") as client,
        ):
            client.return_value.get.return_value.json.return_value = {"results": []}
            music_search.search_itunes("first")
            music_search.search_itunes("second")
            client.assert_called_once()
            self.assertEqual(client.return_value.get.call_count, 2)
            music_search.close_search_clients()
            client.return_value.close.assert_called_once()
            self.assertIsNone(music_search._itunes)

    def test_history_retains_complete_tool_exchanges(self):
        requests = []

        def stream_turn(messages, **kwargs):
            if isinstance(messages[-1]["content"], str):
                requests.append(messages.copy())
                block = {"type": "tool_use", "id": messages[-1]["content"], "name": "pause", "input": {}}
                return TurnResult([block], "tool_use")
            yield "OK"
            return TurnResult([{"type": "text", "text": "OK"}], "end_turn")

        agent = MusicAgent(Mock(stream_turn=stream_turn))
        with (
            patch("sonic_bloom.agent.MAX_HISTORY_TURNS", 2),
            patch("sonic_bloom.agent.build_system", return_value="test"),
            patch("sonic_bloom.agent.execute", return_value={}),
        ):
            for message in ("a", "b", "c", "d"):
                list(agent.chat(message))
        last = requests[-1]
        self.assertEqual([m["content"] for m in last[::4]], ["b", "c", "d"])
        for i in (0, 4):
            self.assertEqual(last[i + 1]["content"][0]["id"], last[i + 2]["content"][0]["tool_use_id"])

    def test_playback_panel_skips_echo_but_shows_other_tracks_and_resume(self):
        events = queue.Queue()
        cli = SonicBloomCLI(Console(file=StringIO()), Mock(), events, Mock(private=False))
        song = MusicEvent("Playing", "Title", "Artist")

        def playback(*args):
            events.put(song)
            return "OK", {"name": song.name, "artist": song.artist}

        with (
            patch.object(cli.console, "input", side_effect=["play", "quit"]),
            patch("sonic_bloom.cli.stream_response", side_effect=playback),
            patch("sonic_bloom.cli.print_status") as panel,
        ):
            cli.loop()
            panel.assert_called_once()
            events.put(MusicEvent("Paused"))
            cli._drain_events()
            events.put(song)
            cli._drain_events()
            events.put(MusicEvent("Playing", "Another", "Artist"))
            cli._drain_events()
            self.assertEqual(panel.call_count, 3)

    def test_anthropic_uses_final_tool_input_and_keeps_interleaved_text(self):
        from contextlib import nullcontext

        from sonic_bloom.providers.anthropic import AnthropicProvider

        def stream(text, reason, *blocks):
            message = Mock(stop_reason=reason, content=[])
            for block in ({"type": "text", "text": text}, *blocks):
                item = Mock()
                item.model_dump.return_value = block
                message.content.append(item)
            response = Mock(text_stream=iter([text]))
            response.get_final_message.return_value = message
            return nullcontext(response)

        provider = AnthropicProvider.__new__(AnthropicProvider)
        provider.model, provider._max_tokens, provider._client = "test", 100, Mock()
        call = {"type": "tool_use", "name": "set_volume", "id": "1", "input": {"volume": 40}}
        provider._client.messages.stream.side_effect = [
            stream("Checking", "tool_use", call), stream("Done", "end_turn"),
        ]
        with patch("sonic_bloom.agent.build_system", return_value="test"), patch(
            "sonic_bloom.agent.execute", return_value={"volume": 40},
        ) as execute:
            events = list(MusicAgent(provider).chat("volume 40"))
        self.assertEqual([event for event in events if isinstance(event, str)], ["Checking", "Done"])
        execute.assert_called_once_with("set_volume", {"volume": 40})
