from rich.console import Console

from sonic_bloom.agent import MusicAgent
from sonic_bloom.bridge import get_music
from sonic_bloom.bridge.events import MusicEventThread
from sonic_bloom.cli import SonicBloomCLI
from sonic_bloom.cli.preferences import Preferences
from sonic_bloom.cli.selection import select
from sonic_bloom.config import _API_KEY_ENV, PROVIDER_DEFAULTS, Config, save_provider
from sonic_bloom.providers import make_provider
from sonic_bloom.tools.music_search import close_search_clients

BANNER = (
    "  ███████╗ ██████╗ ███╗   ██╗██╗ ██████╗\n"
    "  ██╔════╝██╔═══██╗████╗  ██║██║██╔════╝\n"
    "  ███████╗██║   ██║██╔██╗ ██║██║██║     \n"
    "  ╚════██║██║   ██║██║╚██╗██║██║██║     \n"
    "  ███████║╚██████╔╝██║ ╚████║██║╚██████╗\n"
    "  ╚══════╝ ╚═════╝ ╚═╝  ╚═══╝╚═╝ ╚═════╝\n"
    "  ██████╗ ██╗      ██████╗  ██████╗ ███╗   ███╗\n"
    "  ██╔══██╗██║     ██╔═══██╗██╔═══██╗████╗ ████║\n"
    "  ██████╔╝██║     ██║   ██║██║   ██║██╔████╔██║\n"
    "  ██╔══██╗██║     ██║   ██║██║   ██║██║╚██╔╝██║\n"
    "  ██████╔╝███████╗╚██████╔╝╚██████╔╝██║ ╚═╝ ██║\n"
    "  ╚═════╝ ╚══════╝ ╚═════╝  ╚═════╝ ╚═╝     ╚═╝"
)
BANNER_WIDTH = max(map(len, BANNER.splitlines()))


class SonicBloom:
    def __init__(self):
        self.console = Console()
        self.config = Config.load()

    def run(self, *, private: bool = False) -> None:
        self.console.print()
        self.console.print(f"[bold #5b4a9e]{BANNER if self.console.width >= BANNER_WIDTH else '  Sonic Bloom'}[/]")
        self.console.print("  [dim]AI music assistant for Apple Music[/]")
        self.console.print()

        self._check_music_app()

        provider = self._make_provider()
        if not provider:
            return
        agent = MusicAgent(provider)
        preferences = Preferences(self.console, agent, private=private)
        if private:
            preferences.command("/private")

        event_thread = MusicEventThread()
        event_thread.start()

        cli = SonicBloomCLI(self.console, agent, event_thread.queue, preferences)
        try:
            cli.loop()
        except (KeyboardInterrupt, EOFError):
            pass
        finally:
            event_thread.stop()
            close_search_clients()
            cli.finish()
            self.console.print("\n  [dim]Goodbye.[/]\n")

    def _check_music_app(self):
        try:
            m = get_music()
            if not m.is_running:
                self.console.print("  [yellow]Music.app is not running. Starting it...[/]\n")
                m.activate()
        except Exception:
            self.console.print("  [yellow]Could not check Music.app status.[/]\n")

    def _make_provider(self):
        if not self.config.api_key and self.config.provider != "ollama":
            if not self._setup():
                return None
        if self.config.provider == "ollama" and not self._check_ollama():
            return None
        try:
            return make_provider(self.config)
        except Exception as e:
            self.console.print(f"  [red]Could not initialize {self.config.provider}: {e}[/]")
            return None

    def _setup(self) -> bool:
        self.console.print("  [bold]First-run setup[/]\n")

        try:
            provider = select(self.console, "Choose a provider:", list(PROVIDER_DEFAULTS))
            key = None
            if provider != "ollama":
                env_var = _API_KEY_ENV[provider]
                self.console.print(f"  [dim]You can also set [bold]{env_var}[/] instead.[/]\n")
                key = self.console.input("  API key: ", password=True).strip()
                if not key:
                    self.console.print("  [red]No API key provided.[/]\n")
                    return False
            save_provider(provider, key)
            self.config = Config.load()
        except (KeyboardInterrupt, EOFError):
            self.console.print()
            return False
        except (OSError, ValueError):
            self.console.print("  [red]Could not save settings. Check ~/.sonic-bloom/config.toml.[/]")
            return False
        self.console.print("  [green]Config saved.[/]\n")
        return True

    def _check_ollama(self) -> bool:
        import httpx
        base = (self.config.base_url or PROVIDER_DEFAULTS["ollama"]["base_url"]).rstrip("/")
        base = base.removesuffix("/v1")
        try:
            response = httpx.get(f"{base}/api/tags", timeout=3)
            response.raise_for_status()
            data = response.json()
            if isinstance(data, dict) and isinstance(data.get("models"), list):
                return True
        except (httpx.HTTPError, httpx.InvalidURL, ValueError):
            pass
        self.console.print("  [red]Could not retrieve models from Ollama.[/]")
        self.console.print("  [dim]Check the base URL or start Ollama with: ollama serve[/]\n")
        return False
