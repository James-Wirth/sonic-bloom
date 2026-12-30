from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge.events import MusicEvent
from sonic_bloom.cli.layout import Block
from sonic_bloom.history import ListeningHistory
from sonic_bloom.soul.manager import SoulManager

SOUL_UPDATE_INTERVAL = 10


class Preferences:
    def __init__(
        self, console: Console, agent: MusicAgent, *,
        private: bool = False, soul: SoulManager | None = None, history: ListeningHistory | None = None,
    ):
        self.console = console
        self.agent = agent
        self.soul = soul or SoulManager()
        self.history = history or ListeningHistory()
        self.private = private
        self.pending: list[str] = []
        self._displayed: list[tuple[str, str]] | None = None
        self._refresh()

    def _refresh(self) -> None:
        content = None
        if not self.private:
            try:
                content = self.soul.profile()
            except (OSError, ValueError):
                self.console.print("  [yellow]Could not read SOUL.md.[/]")
        self.agent.set_preferences(content, private=self.private)

    def observe(self, event: MusicEvent) -> None:
        if self.private:
            return
        try:
            pattern = self.history.observe(event)
            if pattern:
                self.soul.remember(pattern, "Listening Patterns")
                self._refresh()
        except (OSError, ValueError):
            self.console.print("  [yellow]Could not save listening history.[/]")

    def log(self, prompt: str, response: str) -> None:
        if self.private:
            return
        self.pending.append(f"User: {prompt}\nAssistant: {response}")
        if len(self.pending) >= SOUL_UPDATE_INTERVAL * 2:
            self.pending = self.pending[-SOUL_UPDATE_INTERVAL:]
        if len(self.pending) % SOUL_UPDATE_INTERVAL == 0:
            self.flush()

    def flush(self) -> None:
        if self.private or not self.pending:
            return
        try:
            self.soul.update("\n".join(self.pending), self.agent.provider.simple_completion)
        except Exception:
            self.console.print("  [dim]Could not update preferences. Saved notes are unchanged.[/]\n")
            return
        self.pending.clear()
        self._refresh()

    def command(self, raw: str) -> bool:
        parts = raw.split(None, 1)
        name = parts[0].lower()
        args = parts[1] if len(parts) == 2 else ""
        if name not in ("/private", "/soul", "/remember", "/forget"):
            return False
        try:
            if name == "/private":
                self._private(args.lower())
            elif self.private:
                self.console.print("  [dim]Memory is disabled. Use /private off to enable it.[/]")
            elif name == "/soul":
                self._show()
            elif name == "/remember":
                self.soul.remember(args)
                self._refresh()
                self.console.print("  [green]Preference saved.[/]")
            else:
                if args.isdecimal() and self._displayed is not None and self._displayed != self.soul.entries():
                    raise ValueError("Preferences have changed. Run /soul again before choosing a number.")
                text = self.soul.forget(args)
                self.pending.clear()
                self.agent.reset()
                self._refresh()
                self.console.print(f"  Forgot “{text}”.", markup=False)
        except ValueError as exc:
            self.console.print(f"  {exc}", style="yellow", markup=False)
        except OSError:
            self.console.print("  [red]Could not access SOUL.md.[/]")
        return True

    def _private(self, args: str) -> None:
        if args not in ("", "on", "off"):
            raise ValueError("Use /private on or /private off.")
        if args and self.private != (args == "on"):
            self.private = args == "on"
            self.pending.clear()
            self._displayed = None
            self.history.reset()
            self.agent.reset()
            self._refresh()
        if self.private:
            self.console.print("  [yellow]Private mode on. Learning and local play logging are off.[/]")
        else:
            self.console.print("  [dim]Private mode off. Use /private on to pause learning.[/]")

    def _show(self) -> None:
        entries = self.soul.entries()
        self._displayed = entries
        if not entries:
            self.console.print("  [dim]No saved preferences yet. Try /remember followed by a preference.[/]")
            return
        table = Table.grid(padding=(0, 1), expand=True)
        table.add_column(justify="right", style="dim", no_wrap=True)
        table.add_column(ratio=1)
        previous = None
        for number, (section, text) in enumerate(entries, 1):
            if section != previous:
                if previous is not None:
                    table.add_row("", "")
                table.add_row("", Text(section, style="bold cyan"))
                previous = section
            table.add_row(f"{number}.", Text(text))

        count = len(entries)
        self.console.print(Block(Panel(
            table,
            title="Your music profile",
            title_align="left",
            subtitle=f"{count} preference{'s' if count != 1 else ''}",
            border_style="#8873ce",
            width=76,
        )))
        self.console.print("  [dim]/remember <note> to add  ·  /forget <number> to remove[/]")
