import asyncio
import os
import queue
import unittest
from io import StringIO
from unittest.mock import Mock, patch

from prompt_toolkit.application import create_app_session
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from sonic_bloom.cli import SonicBloomCLI
from sonic_bloom.cli.commands import COMMANDS
from sonic_bloom.cli.prompt import CommandCompleter, create_prompt


class CompletionTests(unittest.TestCase):
    def suggestions(self, text, cursor=None):
        return list(CommandCompleter().get_completions(Document(text, cursor), CompleteEvent()))

    def test_all_commands_have_descriptions(self):
        expected = set(COMMANDS) | {"model", "doctor", "soul", "remember", "forget", "private", "help"}
        menu = self.suggestions("/")
        self.assertEqual({c.display_text for c in menu}, {"/" + name for name in expected})
        self.assertTrue(all(c.display_meta_text for c in menu))

    def test_command_and_argument_prefixes(self):
        self.assertEqual([c.text for c in self.suggestions("/RE")], ["/repeat ", "/remember "])
        self.assertEqual([c.text for c in self.suggestions("/repeat o")], ["off", "one"])
        self.assertEqual([c.text for c in self.suggestions("/private ")], ["on", "off"])
        self.assertEqual([c.text for c in self.suggestions("/model r")], ["reset"])
        self.assertEqual(self.suggestions("/shuffle of")[0].start_position, -2)

    def test_does_not_replace_free_text_or_the_middle_of_a_line(self):
        for text in ("", "play jazz", "/search /s", "/remember jazz", "/queue", "/volume 4"):
            self.assertEqual(self.suggestions(text), [])
        self.assertEqual(self.suggestions("/volume", cursor=4), [])

    def test_interactive_session_resets_after_privacy_and_forget_commands(self):
        console = Console(file=StringIO(), force_terminal=True)
        preferences = Mock(private=False)

        def command(text):
            if text.startswith("/private "):
                preferences.private = text.endswith("on")
            return True

        preferences.command.side_effect = command
        cli = SonicBloomCLI(console, Mock(), queue.Queue(), preferences)
        with (
            patch.dict(os.environ, {"TERM": "xterm"}),
            patch("sonic_bloom.cli.sys.stdin.isatty", return_value=True),
            patch("sonic_bloom.cli.prompt.create_prompt") as create,
        ):
            create.return_value.prompt.side_effect = ["/private on", "/private off", "/forget 1", "quit"]
            cli.loop()
        self.assertEqual([c.args[0] for c in create.call_args_list], [False, True, False, False])


class KeyboardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.dict(os.environ, {"TERM": "xterm-256color"}))
        self.input = self.enterContext(create_pipe_input())
        self.enterContext(create_app_session(input=self.input, output=DummyOutput()))

    async def read(self, session, keys):
        self.input.send_text(keys)
        return await asyncio.wait_for(session.prompt_async(), timeout=2)

    def test_prompt_has_no_startup_hint(self):
        for private in (False, True):
            self.assertIsNone(create_prompt(private).placeholder)

    async def test_tab_completion_keeps_arguments_editable(self):
        prompt = create_prompt(False)
        self.assertEqual(await self.read(prompt, "/vo\t40\r"), "/volume 40")
        self.assertEqual(await self.read(prompt, "/rep\ton\t\r"), "/repeat one")
        self.assertEqual(await self.read(prompt, "/sea\tmorning jazz\r"), "/search morning jazz")

    async def test_enter_chooses_first_match_even_before_menu_renders(self):
        prompt = create_prompt(False)
        self.assertEqual(await self.read(prompt, "/s\r"), "/status")
        self.assertEqual(await self.read(prompt, "/sou\r"), "/soul")
        self.assertEqual(await self.read(prompt, "/vo\r40\r"), "/volume 40")
        self.assertEqual(await self.read(prompt, "/rep\ron\r"), "/repeat one")

    async def test_enter_leaves_complete_or_unmatched_input_alone(self):
        prompt = create_prompt(False)
        for text in ("/", "/play", "/volume", "/private ", "/repeat off", "/search jazz", "/xyz"):
            self.assertEqual(await self.read(prompt, text + "\r"), text)

    async def test_menu_aligns_with_first_input_character(self):
        for private, column in ((False, 2), (True, 10)):
            with self.subTest(private=private):
                await self.check_menu_alignment(private, column)

    async def check_menu_alignment(self, private, column):
        prompt = create_prompt(private)
        rendered = {text: asyncio.Event() for text in ("/rep", "/repeat on")}

        def on_render(app):
            screen = app.renderer.last_rendered_screen
            text = prompt.default_buffer.text
            if not screen or text not in rendered:
                return
            expected = "/" if text == "/rep" else "o"
            if screen.data_buffer[0][column].char == "/" and screen.data_buffer[1][column].char == expected:
                rendered[text].set()

        prompt.app.after_render += on_render
        task = asyncio.create_task(prompt.prompt_async())
        self.input.send_text("/rep")
        await asyncio.wait_for(rendered["/rep"].wait(), timeout=2)
        self.input.send_text("\ron")
        await asyncio.wait_for(rendered["/repeat on"].wait(), timeout=2)
        self.input.send_text("\r")
        self.assertEqual(await asyncio.wait_for(task, timeout=2), "/repeat one")

    async def test_live_menu_arrow_selection_and_escape(self):
        prompt = create_prompt(False)
        buffer = prompt.default_buffer
        ready = asyncio.Event()

        def on_change(_):
            if buffer.complete_state and buffer.complete_state.completions:
                ready.set()

        buffer.on_completions_changed += on_change
        task = asyncio.create_task(prompt.prompt_async())
        self.input.send_text("/s")
        await asyncio.wait_for(ready.wait(), timeout=2)
        self.assertGreater(len(buffer.complete_state.completions), 1)
        self.input.send_text("\x1b[B\x1b[B\r1:30\r")
        self.assertEqual(await asyncio.wait_for(task, timeout=2), "/seek 1:30")

        ready.clear()
        task = asyncio.create_task(prompt.prompt_async())
        self.input.send_text("/s")
        await asyncio.wait_for(ready.wait(), timeout=2)
        self.input.send_text("\x1b[B\x1boul\r")
        self.assertEqual(await asyncio.wait_for(task, timeout=2), "/soul")

        ready.clear()
        task = asyncio.create_task(prompt.prompt_async())
        self.input.send_text("/s")
        await asyncio.wait_for(ready.wait(), timeout=2)
        self.input.send_text("\x1b\r")
        self.assertEqual(await asyncio.wait_for(task, timeout=2), "/s")

    async def test_right_arrow_accepts_an_earlier_request(self):
        prompt = create_prompt(False)
        await self.read(prompt, "play jazz\r")
        ready = asyncio.Event()
        prompt.default_buffer.on_suggestion_set += lambda _: ready.set()
        task = asyncio.create_task(prompt.prompt_async())
        self.input.send_text("play")
        await asyncio.wait_for(ready.wait(), timeout=2)
        self.input.send_text("\x1b[C\r")
        self.assertEqual(await asyncio.wait_for(task, timeout=2), "play jazz")

    async def test_private_prompts_never_record_history(self):
        public = create_prompt(False)
        await self.read(public, "play jazz\r")
        self.assertEqual(await self.read(public, "\x1b[A\r"), "play jazz")
        private = create_prompt(True)
        self.assertEqual(await self.read(private, "private request\r"), "private request")
        self.assertEqual(private.history.get_strings(), [])
        self.assertEqual(await self.read(private, "/priv\tof\t\r"), "/private off")
