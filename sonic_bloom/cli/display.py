from contextlib import closing
from functools import lru_cache

from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.markup import escape
from rich.padding import Padding
from rich.panel import Panel
from rich.spinner import Spinner
from rich.text import Text

from sonic_bloom.agent import AskUser, MusicAgent, ToolEnd, ToolStart
from sonic_bloom.bridge import get_music
from sonic_bloom.bridge.scripting_bridge import MusicAppError
from sonic_bloom.cli.selection import select

_INDENT = (0, 0, 0, 2)

_TOOL_LABELS = {
    "search_library": "Searching library",
    "search_catalog": "Searching catalog",
    "search_itunes": "Searching iTunes",
    "search_and_play": "Searching and playing",
    "play_from_itunes": "Playing from iTunes",
    "play_playlist": "Playing playlist",
    "get_current_track": "Checking current track",
    "get_player_state": "Getting player state",
    "get_library_stats": "Getting library stats",
    "recently_played": "Checking recently played",
    "play_track": "Playing track",
    "list_playlists": "Listing playlists",
    "get_playlist_tracks": "Getting playlist tracks",
}


def stream_response(console: Console, agent: MusicAgent, user_input: str) -> tuple[str, dict | None]:
    parts = []
    used_tool = False
    playback_track = None
    thinking = Spinner("dots", text="[dim]Thinking...[/]")
    spinner = thinking

    @lru_cache(maxsize=1)
    def formatted(text: str, markdown: bool) -> Padding:
        return Padding(Markdown(text) if markdown else Text(text, style="dim italic"), _INDENT)

    def render() -> Padding:
        text = "".join(parts)
        return formatted(text, used_tool) if text else Padding(spinner, _INDENT)

    with closing(agent.chat(user_input)) as gen, Live(
        get_renderable=render, console=console, refresh_per_second=12, transient=True,
    ) as live:
        answer = None
        while True:
            try:
                event = gen.send(answer)
            except StopIteration:
                break
            answer = None
            match event:
                case str() as text:
                    parts.append(text)
                case ToolStart(name):
                    if parts:
                        console.print(Padding(Text("".join(parts).strip(), style="dim italic"), _INDENT))
                        parts.clear()
                    used_tool = True
                    label = _TOOL_LABELS.get(name, name.replace("_", " ").title())
                    spinner = Spinner("dots", text=f"[dim]{label}...[/]")
                case ToolEnd(result):
                    playback_track = result.get("track") or result.get("now_playing") or playback_track
                    spinner = thinking
                case AskUser(question, options):
                    live.stop()
                    if options:
                        answer = select(console, question, options)
                    else:
                        console.print(f"\n  [bold yellow]?[/] [bold]{question}[/]")
                        answer = console.input("    [bold cyan]›[/] ").strip()
                        console.print()
                    spinner = thinking
                    live.start()

    text = "".join(parts)
    if text:
        if used_tool:
            console.print()
        console.print(formatted(text, True))
    return text, playback_track


def print_status(console: Console, track_data: dict | None = None):
    try:
        state = get_music().player_state(include_track=not track_data)
        if not track_data and state.current_track:
            track_data = state.current_track.as_dict()
        if not track_data:
            console.print("  [dim]No track playing[/]")
            return
        name = track_data.get("name", "Unknown")
        artist = track_data.get("artist", "Unknown")
        album = track_data.get("album", "")
        icon = "▶" if state.state == "playing" else "⏸" if state.state == "paused" else "⏹"
        lines = [f"[bold]{escape(name)}[/] — {escape(artist)}"]
        if album:
            lines.append(f"[dim]{escape(album)}[/]")
        details = [
            f"vol {state.volume}",
            f"shuffle {'on' if state.shuffle else 'off'}",
            f"repeat {state.repeat}",
        ]
        lines.append(f"[dim]{' · '.join(details)}[/]")
        panel = Panel(
            "\n".join(lines),
            title=f"{icon} Now Playing",
            title_align="left",
            border_style="cyan",
            padding=(0, 1),
            expand=False,
        )
        console.print(Padding(panel, _INDENT))
    except MusicAppError as e:
        console.print(f"  [red]{e}[/]")
