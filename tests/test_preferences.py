import json
import queue
import unittest
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from rich.console import Console

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge.events import MusicEvent
from sonic_bloom.cli import SonicBloomCLI
from sonic_bloom.cli.preferences import Preferences
from sonic_bloom.history import ListeningHistory
from sonic_bloom.providers import TurnResult
from sonic_bloom.soul.manager import SoulManager


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.soul = SoulManager(self.root / "SOUL.md")
        self.history = ListeningHistory(self.root / "history.json")
        self.output = StringIO()
        self.console = Console(file=self.output, width=100)
        self.provider = Mock()
        self.provider.simple_completion.return_value = "{}"
        self.agent = MusicAgent(self.provider)
        self.events = queue.Queue()
        self.prefs = Preferences(
            self.console, self.agent,
            soul=self.soul, history=self.history,
        )
        self.cli = SonicBloomCLI(self.console, self.agent, self.events, self.prefs)
        self.enterContext(patch("sonic_bloom.soul.prompts._player_context", return_value="track"))
        self.requests = []

        def stream_turn(messages, system, tools):
            self.requests.append((messages.copy(), system, {t["name"] for t in tools}))
            yield "OK"
            return TurnResult([{"type": "text", "text": "OK"}], "end_turn")

        self.provider.stream_turn.side_effect = stream_turn

    def run_cli(self, *inputs):
        with patch.object(self.console, "input", side_effect=[*inputs, "quit"]):
            self.cli.loop()
            self.cli.finish()

    def test_remember_is_immediate_and_survives_restart(self):
        self.run_cli("/remember Quiet jazz [live]", "/remember quiet jazz [live]", "/soul", "suggest")
        self.assertIn("1. Quiet jazz [live]", self.output.getvalue())
        self.assertIn("Quiet jazz [live]", self.requests[0][1])
        self.assertEqual(SoulManager(self.root / "SOUL.md").entries(), [
            ("Remembered", "Quiet jazz [live]"),
        ])
        self.assertEqual((self.root / "SOUL.md").stat().st_mode & 0o777, 0o600)

    def test_forget_clears_previous_context_and_pending_learning(self):
        self.run_cli("/remember ambient", "I love ambient", "/soul", "/forget 1", "suggest")
        self.assertEqual(self.soul.entries(), [])
        self.assertNotIn("ambient", str(self.requests[-1]))
        self.assertNotIn("ambient", str(self.provider.simple_completion.call_args))

    def test_ambiguous_forget_does_not_delete_notes(self):
        self.run_cli("/remember morning jazz", "/remember evening jazz", "/forget jazz", "/forget 0")
        self.assertEqual(len(self.soul.entries()), 2)
        self.run_cli("/forget morning")
        self.assertEqual(self.soul.entries(), [("Remembered", "evening jazz")])

    def test_periodic_learning_updates_live_prompt_and_flushes_remainder(self):
        self.provider.simple_completion.side_effect = ['{"Favorite Genres":["Folk"]}', '{}']
        self.run_cli(*["I like folk"] * 10, "what next?")
        self.assertEqual(self.provider.simple_completion.call_count, 2)
        self.assertIn("Folk", self.requests[-1][1])
        self.assertNotIn("User: I like folk", self.provider.simple_completion.call_args.args[0][0]["content"])

    def test_explicit_note_promotes_existing_inference(self):
        self.soul.remember("Indie", "Favorite Genres")
        self.soul.remember("indie")
        self.assertEqual(self.soul.entries(), [("Remembered", "indie")])

    def test_changed_numbers_do_not_remove_an_unseen_note(self):
        self.run_cli("/remember First", "/soul", "/remember Second", "/forget 1")
        self.assertEqual(len(self.soul.entries()), 2)
        self.assertIn("Run /soul again", self.output.getvalue())

    def test_concurrent_manual_edit_survives_provider_response(self):
        def editing_provider(*args):
            self.soul.remember("Manual edit")
            return '{"Notes":["automatic observation"]}'

        with self.assertRaises(ValueError):
            self.soul.update("example", editing_provider)
        self.assertEqual(self.soul.entries(), [("Remembered", "Manual edit")])

    def test_pinned_notes_survive_provider_edits(self):
        self.soul.remember("Indie")
        self.soul.remember("Piano", "Favorite Genres")
        self.provider.simple_completion.return_value = '{"remove":["Indie","Piano"],"Notes":["Guitar"]}'
        self.soul.update("new", self.provider.simple_completion)
        self.assertCountEqual(self.soul.entries(), [("Remembered", "Indie"), ("Notes", "Guitar")])

    def test_invalid_updates_do_not_overwrite_existing_markdown(self):
        path = self.root / "SOUL.md"
        original = "# Soul\n\n## Favorite Artists\n- Example\n"
        path.write_text(original)
        for bad in ("", "invalid", "[]", '{"Notes":"error"}', '{"Remembered":["example"]}'):
            with self.subTest(bad=bad):
                self.provider.simple_completion.return_value = bad
                self.prefs.log("one", "two")
                self.prefs.flush()
                self.assertEqual(path.read_text(), original)

    def test_private_session_never_loads_or_writes_personal_data(self):
        with patch.object(self.soul, "read", side_effect=AssertionError):
            private = Preferences(
                self.console, self.agent, private=True,
                soul=self.soul, history=self.history,
            )
            self.cli = SonicBloomCLI(self.console, self.agent, self.events, private)
            self.events.put(MusicEvent("Playing", "song", "artist"))
            with patch("sonic_bloom.cli.print_status"):
                self.run_cli("/remember secret", "/soul", "suggest")
        self.provider.simple_completion.assert_not_called()
        self.assertNotIn("recently_played", self.requests[-1][2])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_private_toggle_isolates_context_and_learning(self):
        self.run_cli("/remember jazz", "public", "/private on", "secret", "/private off", "later")
        self.assertNotIn("jazz", self.requests[1][1])
        self.assertNotIn("public", str(self.requests[1][0]))
        self.assertIn("jazz", self.requests[2][1])
        self.assertNotIn("secret", str(self.requests[2]))
        self.assertNotIn("secret", str(self.provider.simple_completion.call_args_list))

    def event(self, seconds, name, state="Playing", duration=100):
        start = datetime(2026, 1, 5, 8, 0)
        return MusicEvent(state, name, "Artist", duration=duration, at=start + timedelta(seconds=seconds))

    def test_queued_plays_preserve_timestamps_and_learn_only_after_repetition(self):
        for event in [self.event(0, "One"), self.event(5, "One"), self.event(100, "Two")]:
            self.events.put(event)
        self.cli._drain_events(display=False)
        self.assertIsNone(self.soul.read())
        self.events.put(self.event(200, "Three"))
        self.cli.finish()
        history = json.loads(self.history.path.read_text())
        self.assertEqual([t["name"] for t in history], ["One", "Two", "Three"])
        self.assertEqual(history[0]["outcome"], "completed")
        self.assertEqual(history[1]["played_at"], self.event(100, "Two").at.isoformat())
        self.assertIn("morning", self.soul.read())
        self.provider.simple_completion.assert_not_called()

    def test_pauses_and_repeated_early_changes(self):
        self.prefs.observe(self.event(0, "One"))
        self.prefs.observe(self.event(5, "One", "Paused"))
        self.prefs.observe(self.event(200, "One"))
        self.prefs.observe(self.event(202, "Two"))
        self.assertIsNone(self.soul.read())
        self.prefs.observe(self.event(302, "One"))
        self.prefs.observe(self.event(305, "Three"))
        entries = json.loads(self.history.path.read_text())
        self.assertEqual(len(entries), 4)
        self.assertEqual(entries[0]["outcome"], "early_change")
        self.assertIn("One by Artist", self.soul.read())

    def test_unknown_duration_and_stopping_early_do_not_infer_skips(self):
        self.prefs.observe(self.event(0, "One", duration=0))
        self.prefs.observe(self.event(5, "Two"))
        self.prefs.observe(self.event(10, None, "Stopped"))
        self.assertTrue(all("outcome" not in t for t in json.loads(self.history.path.read_text())))

    def test_missing_notification_falls_back_to_tool_without_double_counting(self):
        playback = ("ok", {"name": "One", "artist": "Artist", "duration_ms": 100000})
        with patch("sonic_bloom.cli.stream_response", return_value=playback), patch("sonic_bloom.cli.print_status"):
            self.run_cli("play")
        self.prefs.observe(MusicEvent("Playing", "One", "Artist"))
        entries = json.loads(self.history.path.read_text())
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["duration"], 100)

    def test_soul_ignores_markdown_separators_and_keeps_numbers_consistent(self):
        original = (
            "---\n# Soul\n\n## Favorite Genres\n- Jazz\n\n## Dislikes\n"
            "## Notes\n- Prefers multiple recommendations\n---\n"
        )
        path = self.root / "SOUL.md"
        path.write_text(original)
        self.prefs.command("/soul")
        output = self.output.getvalue()
        self.assertIn("1. Jazz", output)
        self.assertIn("2. Prefers multiple recommendations", output)
        self.assertNotIn("---", output)
        self.assertNotIn("Dislikes", output)
        self.assertNotIn("---", self.soul.profile())
        self.assertEqual(path.read_text(), original)
        self.prefs.command("/forget 2")
        self.assertEqual(self.soul.entries(), [("Favorite Genres", "Jazz")])
        self.assertIn("---", path.read_text())

    def test_grouped_entries_still_edit_the_correct_source_line(self):
        (self.root / "SOUL.md").write_text(
            "```markdown\n## Notes\n- A\n***\n## Favorite Artists\n- B\n## Notes\n- C\n___\n```\n"
        )
        self.assertEqual(self.soul.entries(), [("Notes", "A"), ("Notes", "C"), ("Favorite Artists", "B")])
        self.assertEqual(self.soul.forget("2"), "C")
        self.assertEqual(self.soul.entries(), [("Notes", "A"), ("Favorite Artists", "B")])

    def test_no_decorations_from_automatic_learning_or_manual_entries(self):
        with self.assertRaises(ValueError):
            self.soul.remember("---")
        self.soul.update("test", Mock(return_value='{"Notes":["---","* * *","Jazz"]}'))
        self.assertEqual(self.soul.entries(), [("Notes", "Jazz")])
        self.assertNotIn("---", self.soul.read())
