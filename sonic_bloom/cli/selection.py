import sys
import termios
import tty

from rich.console import Console, Group
from rich.live import Live
from rich.table import Table
from rich.text import Text

from sonic_bloom.cli.layout import Block


def read_key() -> str:
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch in ("", "\x04"):
            raise EOFError
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            if seq == "[A":
                return "up"
            if seq == "[B":
                return "down"
        if ch in ("\r", "\n"):
            return "enter"
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def print_question(console: Console, question: str) -> None:
    grid = Table.grid(padding=(0, 1))
    grid.add_row(Text("?", style="bold yellow"), Text(question, style="bold"))
    console.print(Block(grid))


def _option(text: str, *, selected: bool) -> Text:
    marker, style = ("›", "bold cyan") if selected else (" ", "dim")
    return Text(f"  {marker} {text}", style=style, no_wrap=True, overflow="ellipsis")


def select(console: Console, question: str, options: list[str]) -> str:
    print_question(console, question)
    selected = 0

    def menu() -> Block:
        return Block(Group(*(_option(option, selected=i == selected) for i, option in enumerate(options))))

    with Live(menu(), console=console, auto_refresh=False, transient=True) as live:
        while (key := read_key()) != "enter":
            if key == "up":
                selected = max(selected - 1, 0)
            elif key == "down":
                selected = min(selected + 1, len(options) - 1)
            live.update(menu(), refresh=True)

    console.print(Block(_option(options[selected], selected=True)))
    console.print()
    return options[selected]
