import queue
import subprocess
import unittest
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from rich.console import Console

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge.scripting_bridge import MusicApp, MusicAppError
from sonic_bloom.cli import SonicBloomCLI
from sonic_bloom.config import Config
from sonic_bloom.providers.anthropic import AnthropicProvider
from sonic_bloom.providers.openai import OpenAIProvider
from sonic_bloom.tools import music_control, music_search
from tests.test_bridge import track


class PlaybackCommandTests(unittest.TestCase):
    def setUp(self):
        self.output = StringIO()
        self.provider = Mock(model="startup")
        self.preferences = Mock(private=False)
        self.preferences.command.return_value = False
        self.console = Console(file=self.output, width=100)
        self.cli = SonicBloomCLI(
            self.console, MusicAgent(self.provider), queue.Queue(), self.preferences,
        )
        with patch("ScriptingBridge.SBApplication"):
            self.music = MusicApp()
        self.enterContext(patch("Foundation.NSRunLoop"))
        self.script = self.enterContext(patch("sonic_bloom.bridge.scripting_bridge.subprocess.run"))
        self.app = self.music._app
        self.app.isRunning.return_value = True
        self.song = track("abc")
        self.app.currentTrack.return_value = self.song
        self.enterContext(patch("sonic_bloom.cli.commands.get_music", return_value=self.music))

    def run_cli(self, *inputs):
        with patch.object(self.console, "input", side_effect=[*inputs, "quit"]):
            self.cli.loop()
        self.provider.stream_turn.assert_not_called()
        self.provider.simple_completion.assert_not_called()
        self.preferences.log.assert_not_called()
        return self.output.getvalue()

    def test_like_and_undo_are_idempotent(self):
        self.song.favorited.return_value = False
        self.song.setFavorited_.side_effect = lambda enabled: setattr(self.song.favorited, "return_value", enabled)
        result = self.run_cli("/like", "/like", "/like off")
        self.assertEqual(self.song.setFavorited_.call_args_list, [call(True), call(False)])
        self.assertIn("Removed from Favorites", result)

    def test_legacy_favorite_and_unconfirmed_write(self):
        self.song.favorited = None
        self.song.loved.return_value = False
        with patch("sonic_bloom.bridge.scripting_bridge._wait_until", return_value=False):
            result = self.run_cli("/like")
        self.song.setLoved_.assert_called_once_with(True)
        self.assertIn("could not confirm", result)
        self.assertNotIn("Added to Favorites", result)

    def test_absolute_and_relative_times(self):
        self.app.setPlayerPosition_.side_effect = lambda pos: setattr(self.app.playerPosition, "return_value", pos)
        result = self.run_cli("/seek 1:30", "/seek +15", "/seek -0:10", "/seek -120", "/seek 75")
        self.assertEqual(self.app.setPlayerPosition_.call_args_list, [
            call(90), call(105), call(95), call(0), call(75),
        ])
        self.assertIn("Position 1:45", result)

    def start_stream(self):
        player = Mock()
        player.nowPlayingItem.return_value.playbackDuration.return_value = 200
        with (
            patch.object(music_search, "get_music", return_value=self.music),
            patch("sonic_bloom.bridge.scripting_bridge._start_store_player", return_value=player),
        ):
            music_search.play_from_itunes("123")
        return player

    def test_streamed_seek_and_position_use_controller_even_without_scriptable_track(self):
        player = self.start_stream()
        self.app.currentTrack.return_value = None
        player.currentPlaybackTime.side_effect = [90.1, 90.3, 91, 91, 106.1, 106.3]
        result = self.run_cli("/seek 1:30", "/seek", "/seek +15")
        self.assertEqual(player.setCurrentPlaybackTime_.call_args_list, [call(90), call(106)])
        self.app.setPlayerPosition_.assert_not_called()
        self.assertIn("Position 1:31", result)
        self.assertIn("Position 1:46", result)

    def test_transient_seek_echo_cannot_claim_success(self):
        player = self.start_stream()
        player.currentPlaybackTime.side_effect = [90, 10, 11, 11, 11, 90, 12, 12, 13, 13]
        self.app.playerPosition.return_value = 90
        result = self.run_cli("/seek 1:30")
        self.assertNotIn("Position 1:30", result)
        self.assertIn("did not hold", result)

    def test_relative_seek_retries_same_absolute_target(self):
        player = self.start_stream()
        player.currentPlaybackTime.side_effect = [20, 35, 35.2]
        player.setCurrentPlaybackTime_.side_effect = RuntimeError("unsupported")
        result = self.run_cli("/seek +15")
        self.app.setPlayerPosition_.assert_called_once_with(35)
        self.assertIn("Position 0:35", result)

    def test_local_playback_clears_stream_controller(self):
        player = self.start_stream()
        self.music.next_track()
        self.app.playerPosition.return_value = 25
        self.assertIn("Position 0:25", self.run_cli("/seek"))
        player.currentPlaybackTime.assert_not_called()

    def test_volume_from_stream_uses_only_music_app(self):
        player = self.start_stream()
        self.script.return_value.stdout = "40\n"
        self.app.soundVolume.return_value = 40
        result = self.run_cli("/volume 40", "/volume")
        self.assertEqual(result.count("Music.app volume: 40"), 2)
        args = self.script.call_args.args[0]
        self.assertEqual(args[0], "/usr/bin/osascript")
        self.assertIn('Application("com.apple.Music")', args[-2])
        self.assertEqual(args[-1], "40")
        player.setVolume_.assert_not_called()
        self.app.setSoundVolume_.assert_not_called()

    def test_automation_timeout_falls_back_to_verified_volume(self):
        self.start_stream()
        self.script.side_effect = subprocess.TimeoutExpired("osascript", 4)
        self.app.soundVolume.side_effect = [70, 40, 40]
        self.assertIn("Music.app volume: 40", self.run_cli("/volume 40"))
        self.app.setSoundVolume_.assert_called_once_with(40)

    def test_ignored_volume_is_reported_to_cli_and_agent(self):
        self.app.soundVolume.side_effect = [40, 70, 70, 70, 70, 70]
        result = self.run_cli("/volume 40")
        self.assertIn("Music.app reports 70", result)
        self.assertNotIn("Music.app volume: 40", result)
        self.app.soundVolume.side_effect = None
        self.app.soundVolume.return_value = 70
        with patch.object(music_control, "get_music", return_value=self.music):
            with self.assertRaises(MusicAppError):
                music_control.set_volume(40)

    def test_invalid_input_and_out_of_range_positions_do_not_write(self):
        result = self.run_cli("/like maybe", "/seek 1:60", "/seek 180", "/seek nan", "/seek +")
        self.app.setPlayerPosition_.assert_not_called()
        self.song.setFavorited_.assert_not_called()
        self.assertIn("past the end", result)

    def test_no_current_track(self):
        self.app.currentTrack.return_value = None
        result = self.run_cli("/like", "/seek 20", "/lyrics", "/help")
        self.assertEqual(result.count("No track is selected"), 3)
        self.assertIn("/lyrics", result)

    def test_lyrics_preserve_brackets_and_handle_missing_text(self):
        self.song.lyrics.side_effect = ["[test]\nExample", None]
        result = self.run_cli("/lyrics", "/lyrics")
        self.assertIn("[test]", result)
        self.assertIn("Lyrics button in Music.app", result)

    def test_stream_lyrics_fall_back_to_matching_media_item(self):
        item = self.start_stream().nowPlayingItem.return_value
        item.title.return_value = self.song.name()
        item.artist.return_value = self.song.artist()
        item.lyrics.return_value = "  [item] Example  "
        self.song.lyrics.side_effect = [None, "  ", "missing value", AttributeError()]
        result = self.run_cli("/lyrics", "/lyrics", "/lyrics", "/lyrics")
        self.assertEqual(result.count("[item] Example"), 4)
        self.script.assert_not_called()

    def test_stream_can_supply_lyrics_without_a_scriptable_track(self):
        item = self.start_stream().nowPlayingItem.return_value
        self.app.currentTrack.side_effect = [None, RuntimeError("unavailable")]
        item.lyrics.return_value = "Local stream metadata"
        self.assertEqual(self.run_cli("/lyrics", "/lyrics").count("Local stream metadata"), 2)

    def test_lyrics_ignore_stale_stream_metadata(self):
        item = self.start_stream().nowPlayingItem.return_value
        item.title.return_value = self.song.name()
        item.artist.return_value = "Other artist"
        self.song.lyrics.return_value = None
        self.assertIn("Lyrics button in Music.app", self.run_cli("/lyrics"))
        item.lyrics.assert_not_called()

    def test_lyrics_prefer_track_metadata_and_handle_missing_stream_item(self):
        player = self.start_stream()
        player.nowPlayingItem.return_value = None
        self.song.lyrics.side_effect = ["Track text", None]
        result = self.run_cli("/lyrics", "/lyrics")
        self.assertIn("Track text", result)
        self.assertIn("Lyrics button in Music.app", result)
        player.nowPlayingItem.assert_called_once()

    def test_model_is_session_only(self):
        self.provider.list_models.return_value = ["startup", "another"]
        with patch("sonic_bloom.config.save_provider") as save:
            output = self.run_cli("/model", "/model list", "/model another", "/model invalid name")
            self.assertIn("Current model: startup", output)
            self.assertEqual(self.provider.model, "another")
            self.run_cli("/model reset")
            self.assertEqual(self.provider.model, "startup")
            save.assert_not_called()

    def test_doctor_no_secrets_even_on_provider_errors(self):
        config = Config(api_key="sensitive-test-value")
        error = RuntimeError(config.api_key)
        error.status_code = 401
        self.provider.list_models.side_effect = [["startup"], error]
        self.app.playerState.return_value = int.from_bytes(b"kPSp")
        self.app.soundVolume.return_value = 35
        with patch.object(Config, "load", return_value=config):
            result = self.run_cli("/doctor", "/doctor")
        self.assertIn("Provider reachable", result)
        self.assertIn("access denied", result)
        self.assertNotIn(config.api_key, result)
        self.app.currentTrack.assert_not_called()

    def test_doctor_does_not_launch_music(self):
        self.app.isRunning.return_value = False
        self.provider.list_models.side_effect = TimeoutError
        with patch.object(Config, "load", return_value=Config(provider="ollama")):
            result = self.run_cli("/doctor", "/model list", "/help")
        self.assertIn("Music.app is closed", result)
        self.assertIn("Could not list models", result)
        self.app.activate.assert_not_called()

    def test_model_listing_uses_sdk_without_chat(self):
        for backend in (AnthropicProvider, OpenAIProvider):
            provider = backend.__new__(backend)
            provider._client = Mock()
            client = provider._client.with_options.return_value
            client.models.list.return_value = [SimpleNamespace(id="b"), SimpleNamespace(id="a")]
            self.assertEqual(provider.list_models(), ["a", "b"])
            provider._client.with_options.assert_called_once_with(timeout=5, max_retries=0)

    def test_play_shuffle_repeat_only_read_the_requested_settings(self):
        self.app.playerState.return_value = int.from_bytes(b"kPSP")
        self.app.shuffleEnabled.return_value = False
        self.app.songRepeat.return_value = int.from_bytes(b"kRp1")
        output = self.run_cli("/play", "/shuffle", "/repeat")
        self.assertIn("Already playing", output)
        self.assertIn("Repeat: one", output)
        self.app.playpause.assert_not_called()
        self.app.setShuffleEnabled_.assert_called_once_with(True)
        self.app.playerState.assert_called_once()
        self.app.songRepeat.assert_called_once()
        self.app.shuffleEnabled.assert_called_once()
        self.app.soundVolume.assert_not_called()
        self.app.currentTrack.assert_not_called()
