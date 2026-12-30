import sys
import termios
import tty

from rich.console import Console
from rich.markup import escape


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


def select(console: Console, question: str, options: list[str]) -> str:
    console.print(f"\n  [bold yellow]?[/] [bold]{escape(question)}[/]")
    selected = 0
    n = len(options)

    while True:
        for i, option in enumerate(options):
            if i == selected:
                console.print(f"    › {option}", style="bold cyan", markup=False)
            else:
                console.print(f"      {option}", style="dim", markup=False)
        while True:
            key = read_key()
            if key == "up" and selected > 0:
                selected -= 1
                break
            if key == "down" and selected < n - 1:
                selected += 1
                break
            if key == "enter":
                break
        sys.stdout.write(f"\033[{n}A\033[J")
        sys.stdout.flush()
        if key == "enter":
            console.print(f"    › {options[selected]}\n", style="bold cyan", markup=False)
            return options[selected]
