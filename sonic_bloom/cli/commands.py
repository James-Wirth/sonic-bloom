import re
from collections.abc import Callable, Iterable
from typing import NamedTuple

import httpx
import objc
from rich.console import Console
from rich.markup import escape
from rich.padding import Padding
from rich.table import Table
from rich.text import Text

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge import get_music
from sonic_bloom.bridge.scripting_bridge import REPEAT_MODES, MusicAppError
from sonic_bloom.cli.display import print_status
from sonic_bloom.config import Config
from sonic_bloom.history import recent_plays
from sonic_bloom.tools.music_search import _itunes_search


class Command(NamedTuple):
    hint: str
    handler: Callable[[Console, str], None] | None = None
    usage: str = ""
    choices: tuple[str, ...] = ()


def handle_command(console: Console, raw_input: str, agent: MusicAgent) -> None:
    parts = raw_input[1:].split(None, 1)
    name = parts[0].lower() if parts else ""
    args = parts[1] if len(parts) > 1 else ""

    if name == "model":
        _model(console, args, agent)
        return
    if name == "doctor":
        _doctor(console, args, agent)
        return

    command = COMMANDS.get(name)
    if not command or not command.handler:
        console.print(f"  [red]Unknown command: /{escape(name)}[/]  —  type [bold cyan]/help[/] for available commands")
        return

    try:
        command.handler(console, args)
    except MusicAppError as e:
        console.print(f"  {e}", style="red", markup=False)
    except objc.error:
        console.print("  [red]Music.app couldn't perform this action. Try /doctor.[/]")


def _play(console: Console, _args: str) -> None:
    m = get_music()
    if m.is_playing():
        console.print("  [dim]Already playing[/]")
        return
    m.playpause()
    console.print("  [dim]▶ playing[/]")


def _pause(console: Console, _args: str) -> None:
    get_music().pause()
    console.print("  [dim]⏸ paused[/]")


def _skip(console: Console, *, forward: bool) -> None:
    music = get_music()
    if forward:
        music.next_track()
    else:
        music.previous_track()
    if track := music.current_track():
        icon = "⏭" if forward else "⏮"
        console.print(f"  {icon} {track.name} — {track.artist}", style="dim", markup=False)


def _like(console: Console, args: str) -> None:
    if args.lower() not in ("", "on", "off"):
        console.print("  [red]Use /like or /like off.[/]")
        return
    enabled = args.lower() != "off"
    name = get_music().set_favorite(enabled)
    action = "Added to Favorites" if enabled else "Removed from Favorites"
    console.print(f"  {action} — {name}", markup=False)


def _seek(console: Console, args: str) -> None:
    if not args:
        position = get_music().position()
    elif re.fullmatch(r"[+-]?[0-9]{1,7}(?::[0-5][0-9]){0,2}", args):
        seconds = 0
        for part in args.lstrip("+-").split(":"):
            seconds = seconds * 60 + int(part)
        if args.startswith("-"):
            seconds = -seconds
        position = get_music().seek(seconds, relative=args.startswith(("+", "-")))
    else:
        console.print("  [red]Use /seek 1:30, /seek 90, /seek +15 or /seek -10.[/]")
        return
    minutes, seconds = divmod(int(position), 60)
    console.print(f"  [dim]Position {minutes}:{seconds:02d}[/]")


def _lyrics(console: Console, args: str) -> None:
    if args:
        console.print("  [red]Use /lyrics for the current track.[/]")
        return
    lyrics = get_music().current_lyrics()
    if lyrics:
        console.print(Padding(Text(lyrics), (0, 0, 0, 2), expand=False))
    else:
        console.print("  [dim]Lyrics unavailable in the terminal. Try the Lyrics button in Music.app.[/]")


def _volume(console: Console, args: str) -> None:
    if args:
        try:
            level = int(args)
        except ValueError:
            console.print("  [red]Usage: /volume <0-100>[/]")
            return
        if not 0 <= level <= 100:
            console.print("  [red]Volume must be 0-100[/]")
            return
        level = get_music().set_volume(level)
    else:
        level = get_music().volume()
    console.print(f"  [dim]Music.app volume: {level}[/]")


def _shuffle(console: Console, args: str) -> None:
    if args and args.lower() not in ON_OFF:
        console.print(r"  [red]Usage: /shuffle \[on|off][/]")
        return
    music = get_music()
    enabled = args.lower() == "on" if args else not music.shuffle()
    music.set_shuffle(enabled)
    console.print(f"  [dim]Shuffle {'on' if enabled else 'off'}[/]")


def _repeat(console: Console, args: str) -> None:
    mode = args.lower()
    if not mode:
        mode = get_music().repeat()
    elif mode in REPEAT_MODES:
        get_music().set_repeat(mode)
    else:
        console.print(r"  [red]Usage: /repeat \[off|one|all][/]")
        return
    console.print(f"  [dim]Repeat: {mode}[/]")


def _table(console: Console, rows: Iterable[tuple[str, ...]]) -> None:
    table = Table(show_header=False, box=None, padding=(0, 2))
    for row in rows:
        table.add_row(*(Text(cell) for cell in row))
    table.columns[0].style = "bold"
    table.columns[-1].style = "dim"
    console.print(Padding(table, (0, 0, 0, 2)))


def _history(console: Console, args: str) -> None:
    try:
        entries = recent_plays(int(args or "10"))
    except ValueError:
        console.print(r"  [red]Usage: /history \[count][/]")
        return
    if entries:
        _table(console, ((e["name"], e.get("artist") or "") for e in entries))
    else:
        console.print("  [dim]No play history yet[/]")


def _playlist(console: Console, args: str) -> None:
    if args:
        get_music().play_playlist(args)
        console.print(f"  [dim]▶ Playing playlist: {escape(args)}[/]")
        print_status(console)
    elif playlists := get_music().list_playlists():
        _table(console, ((p["name"], f"{p['track_count']} tracks") for p in playlists))
    else:
        console.print("  [dim]No playlists found[/]")


def _search(console: Console, args: str) -> None:
    if not args:
        console.print("  [red]Usage: /search <query>[/]")
        return
    if tracks := get_music().search_library(args, limit=10):
        console.print("  [dim]Source: library[/]")
        _table(console, ((t.name, t.artist, t.album) for t in tracks))
        return
    try:
        results = _itunes_search(args, limit=10)
    except (httpx.HTTPError, ValueError):
        console.print("  [red]No library matches. iTunes search failed. Try again later.[/]")
        return
    if results:
        console.print("  [dim]Source: itunes[/]")
        _table(console, ((t["name"], t["artist"], t["album"]) for t in results))
    else:
        console.print(f"  [dim]No results for: {escape(args)}[/]")


def _model(console: Console, args: str, agent: MusicAgent) -> None:
    provider = agent.provider
    if not args:
        console.print(f"  Current model: {provider.model}", markup=False)
        console.print("  [dim]Use /model list, /model <id> or /model reset.[/]")
        return
    if args.lower() == "list":
        try:
            models = provider.list_models()
        except Exception:
            console.print("  [red]Could not list models. Try /doctor.[/]")
            return
        if not models:
            console.print("  [dim]The provider returned no models.[/]")
        for model in models:
            marker = "•" if model == provider.model else " "
            console.print(f"  {marker} {model}", markup=False)
        return
    if not args.isprintable() or any(ch.isspace() for ch in args):
        console.print("  [red]Use /model followed by a single model ID.[/]")
        return
    provider.model = agent.default_model if args.lower() == "reset" else args
    console.print(f"  Session model: {provider.model}", markup=False)
    console.print("  [dim]Use /model reset to restore your startup model.[/]")


def _doctor(console: Console, args: str, agent: MusicAgent) -> None:
    if args:
        console.print("  [red]Use /doctor without arguments.[/]")
        return
    console.print("  [bold]Sonic Bloom diagnostics[/]")
    try:
        config = Config.load()
        console.print(f"  Provider: {config.provider}", markup=False)
        if config.provider != "ollama":
            console.print("  API key: " + ("configured" if config.api_key else "missing"))
        catalog = "configured" if config.catalog_available else "optional, unavailable"
        console.print(f"  Apple Music catalog: {catalog}")
    except (OSError, ValueError):
        console.print("  [red]Could not read ~/.sonic-bloom/config.toml.[/]")
    try:
        music = get_music()
        if not music.is_running:
            console.print("  [yellow]Music.app is closed. Open it and run /doctor again.[/]")
        elif music.player_state(include_track=False).state == "unknown":
            console.print("  [yellow]Music.app returned no player state. Check Automation permissions.[/]")
        else:
            console.print("  [green]Music.app responds to playback queries.[/]")
    except Exception:
        console.print("  [red]Music.app unavailable. Check System Settings → Privacy & Security → Automation.[/]")
    console.print(f"  Session model: {agent.provider.model}", markup=False)
    try:
        models = agent.provider.list_models()
    except Exception as exc:
        status = getattr(exc, "status_code", None)
        if status in (401, 403):
            console.print("  [red]Model list access denied. Check the API key and permissions.[/]")
        else:
            console.print("  [yellow]Could not list models. Check the connection and provider URL.[/]")
        return
    if agent.provider.model in models:
        console.print("  [green]Provider reachable. Session model is listed.[/]")
    else:
        console.print("  [yellow]Provider reachable. Session model absent from /model list. Check its ID.[/]")


ON_OFF = ("on", "off")
COMMANDS = {
    "play": Command("Resume playback", _play),
    "pause": Command("Pause playback", _pause),
    "next": Command("Skip to the next track", lambda c, _: _skip(c, forward=True)),
    "prev": Command("Go to the previous track", lambda c, _: _skip(c, forward=False)),
    "status": Command("Show what's playing", lambda c, _: print_status(c)),
    "like": Command("Favorite the track · off to undo", _like, "[off]", ON_OFF),
    "seek": Command("Show position or jump · 1:30, +15, -10", _seek, "[time]"),
    "volume": Command("Show or set Music volume · 0–100", _volume, "[0-100]"),
    "shuffle": Command("Toggle shuffle · on, off", _shuffle, "[on|off]", ON_OFF),
    "repeat": Command("Repeat mode · off, one, all", _repeat, "[off|one|all]", tuple(REPEAT_MODES)),
    "history": Command("Show recent plays · optional count", _history, "[count]"),
    "search": Command("Find a song, artist or album", _search, "<query>"),
    "playlist": Command("List playlists or play one by name", _playlist, "[name]"),
    "lyrics": Command("Show available lyrics", _lyrics),
    "soul": Command("View your music profile"),
    "remember": Command("Save a preference", usage="<note>"),
    "forget": Command("Remove a preference by number or phrase", usage="<number or phrase>"),
    "private": Command("Check private mode · on, off", usage="on|off", choices=ON_OFF),
    "model": Command("Show or switch models · list, ID, reset", usage="[list|id|reset]", choices=("list", "reset")),
    "doctor": Command("Check Music and your provider"),
    "help": Command("Show all commands"),
}


def print_help(console: Console) -> None:
    console.print("\n  [bold]Sonic Bloom[/] -- AI music assistant for Apple Music\n")
    rows = [(f"/{name} {cmd.usage}".rstrip(), cmd.hint) for name, cmd in COMMANDS.items()]
    _table(console, [*rows, ("quit", "Exit · also exit, q or Ctrl-C")])
    console.print("\n  [dim]/ for commands · ↑/↓ to select · Enter to pick · Tab to fill · Esc to dismiss[/]")
    console.print("  Anything else is sent to the AI assistant.\n")
