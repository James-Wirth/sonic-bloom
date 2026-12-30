from collections.abc import Iterator

from prompt_toolkit import PromptSession
from prompt_toolkit.application import get_app
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory, ConditionalAutoSuggest
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Condition, has_completions
from prompt_toolkit.formatted_text import fragment_list_width
from prompt_toolkit.history import DummyHistory, InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import FloatContainer
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.styles import Style

from sonic_bloom.cli.commands import COMMANDS

_STYLE = Style.from_dict({
    "prompt": "bold ansicyan",
    "private": "ansiyellow",
    "completion-menu.completion": "bg:#242137 #e7e3ff",
    "completion-menu.meta.completion": "bg:#242137 #bab6d4",
    "completion-menu.completion.current": "bg:#5b4a9e #ffffff bold",
    "completion-menu.meta.completion.current": "bg:#5b4a9e #ffffff",
})


class CommandCompleter(Completer):
    def get_completions(self, document: Document, complete_event: CompleteEvent) -> Iterator[Completion]:
        text = document.text_before_cursor.lstrip()
        if document.text_after_cursor or not text.startswith("/") or "\n" in text:
            return
        command, space, argument = text[1:].lower().partition(" ")
        if space:
            prefix = argument.lstrip()
            if command not in COMMANDS:
                return
            for choice in COMMANDS[command].choices:
                if choice.startswith(prefix) and choice != prefix:
                    yield Completion(choice, start_position=-len(prefix))
            return

        for name, cmd in COMMANDS.items():
            if name.startswith(command):
                suffix = " " if cmd.usage else ""
                yield Completion(
                    "/" + name + suffix, start_position=-len(text),
                    display="/" + name, display_meta=cmd.hint,
                )


@Condition
def _command_line() -> bool:
    return get_app().current_buffer.text.lstrip().startswith("/")


def _choice(buffer: Buffer) -> Completion | None:
    state = buffer.complete_state
    if state and state.completions:
        return state.current_completion or state.completions[0]
    event = CompleteEvent(completion_requested=True)
    return next(buffer.completer.get_completions(buffer.document, event), None)


def _bindings() -> KeyBindings:
    keys = KeyBindings()

    @keys.add("tab", filter=_command_line)
    def complete(event: KeyPressEvent) -> None:
        buffer = event.current_buffer
        choice = _choice(buffer)
        if choice:
            buffer.apply_completion(choice)

    @keys.add("enter", filter=_command_line)
    def accept(event: KeyPressEvent) -> None:
        buffer = event.current_buffer
        text = buffer.text.lstrip()
        selected = buffer.complete_state and buffer.complete_state.current_completion
        dismissed = event.previous_key_sequence and event.previous_key_sequence[-1].key == Keys.Escape
        partial = text != "/" and not text.endswith(" ") and text[1:].lower() not in COMMANDS
        if selected or (partial and not dismissed):
            choice = _choice(buffer)
            if choice:
                buffer.apply_completion(choice)
                if choice.text.endswith(" "):
                    return
        buffer.validate_and_handle()

    @keys.add("escape", filter=has_completions, eager=True)
    def dismiss(event: KeyPressEvent) -> None:
        event.current_buffer.cancel_completion()

    @keys.add("backspace", filter=_command_line)
    def backspace(event: KeyPressEvent) -> None:
        buffer = event.current_buffer
        buffer.delete_before_cursor()
        buffer.start_completion()

    return keys


def create_prompt(private: bool) -> PromptSession[str]:
    message = [("class:prompt", "> ")]
    if private:
        message.insert(0, ("class:private", "private "))
    session = PromptSession(
        message,
        completer=CommandCompleter(),
        complete_while_typing=_command_line,
        reserve_space_for_menu=8,
        key_bindings=_bindings(),
        history=DummyHistory() if private else InMemoryHistory(),
        auto_suggest=None if private else ConditionalAutoSuggest(AutoSuggestFromHistory(), ~_command_line),
        style=_STYLE,
    )
    for container in session.layout.walk():
        if isinstance(container, FloatContainer):
            for popup in container.floats:
                if isinstance(popup.content, CompletionsMenu):
                    popup.xcursor = False
                    popup.left = fragment_list_width(message) - 1
    return session
