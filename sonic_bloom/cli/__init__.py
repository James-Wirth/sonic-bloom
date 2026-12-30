import os
import queue
import sys

from rich.console import Console
from rich.text import Text

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge.events import MusicEvent
from sonic_bloom.cli.commands import handle_command, print_help
from sonic_bloom.cli.display import print_status, stream_response
from sonic_bloom.cli.layout import Block
from sonic_bloom.cli.preferences import Preferences


class SonicBloomCLI:
    def __init__(
        self, console: Console, agent: MusicAgent, event_queue: queue.SimpleQueue[MusicEvent],
        preferences: Preferences,
    ):
        self.console = console
        self.agent = agent
        self.event_queue = event_queue
        self.preferences = preferences
        self._shown_track: tuple[str, str] | None = None

    def loop(self):
        interactive = self.console.is_terminal and sys.stdin.isatty() and os.getenv("TERM") != "dumb"
        session = None
        while True:
            self._drain_events()
            try:
                if interactive:
                    if session is None:
                        from sonic_bloom.cli.prompt import create_prompt
                        session = create_prompt(self.preferences.private)
                    user_input = session.prompt().strip()
                else:
                    prompt = "[yellow]private[/] " if self.preferences.private else ""
                    user_input = self.console.input(prompt + "[bold cyan]>[/] ").strip()
            except (KeyboardInterrupt, EOFError):
                return

            quitting = user_input.lower() in ("quit", "exit", "q")
            if user_input and not quitting:
                self.console.print()
            self._drain_events(display=not quitting)
            if not user_input:
                continue
            if quitting:
                return
            if user_input.lower() in ("help", "/help", "/"):
                print_help(self.console)
                self.console.print()
                continue
            if user_input.startswith("/"):
                was_private = self.preferences.private
                if not self.preferences.command(user_input):
                    handle_command(self.console, user_input, self.agent)
                elif was_private != self.preferences.private or user_input.split()[0].lower() == "/forget":
                    session = None
                self.console.print()
                continue

            try:
                response_text, playback_track = stream_response(self.console, self.agent, user_input)
            except (KeyboardInterrupt, EOFError):
                self.console.print("  [dim]Cancelled.[/]\n")
                continue
            except Exception as e:
                self.console.print(Block(Text(f"Error: {e}", style="red")))
                self.console.print()
                continue
            self.console.print()
            if playback_track:
                if self._drain_events(display=False) is None:
                    self.preferences.observe(MusicEvent(
                        "Playing", playback_track.get("name"), playback_track.get("artist"),
                        playback_track.get("album"), playback_track.get("duration")
                        or (playback_track.get("duration_ms") or 0) / 1000,
                    ))
                print_status(self.console, track_data=playback_track)
                self._shown_track = (playback_track.get("name", ""), playback_track.get("artist", ""))
                self.console.print()

            self.preferences.log(user_input, response_text)

    def finish(self) -> None:
        self._drain_events(display=False)
        self.preferences.flush()

    def _drain_events(self, *, display: bool = True) -> MusicEvent | None:
        last: MusicEvent | None = None
        while True:
            try:
                last = self.event_queue.get_nowait()
                self.preferences.observe(last)
            except queue.Empty:
                break
        if last is None:
            return
        if last.state != "Playing" or not last.name:
            self._shown_track = None
            return last
        track = (last.name, last.artist or "")
        if display and track != self._shown_track:
            print_status(self.console)
            self.console.print()
            self._shown_track = track
        return last
