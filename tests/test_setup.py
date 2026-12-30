import os
import stat
import tomllib
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from rich.console import Console

from sonic_bloom.app import SonicBloom
from sonic_bloom.config import Config, save_provider


class SetupTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "config.toml"
        self.enterContext(patch("sonic_bloom.config.CONFIG_FILE", self.path))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.app = SonicBloom()
        self.app.console = Console(file=StringIO())

    def test_setup_preserves_sections_comments_and_escaped_key(self):
        self.path.write_text(
            'provider = "anthropic"\n'
            '[apple_music]\nstorefront = "gb"  # keep me\n'
            '[openai]\nmodel = "custom"\napi_key = "old"\n'
        )
        self.path.chmod(0o644)
        key = r'new"key\example'
        with patch("sonic_bloom.app.select", return_value="openai"), patch.object(
            self.app.console, "input", return_value=key
        ):
            self.assertTrue(self.app._setup())
        self.assertEqual(self.app.config.provider, "openai")
        self.assertEqual(self.app.config.api_key, key)
        self.assertEqual(self.app.config.model, "custom")
        self.assertEqual(self.app.config.storefront, "gb")
        self.assertIn("# keep me", self.path.read_text())
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_new_file_and_switch_to_ollama(self):
        save_provider("anthropic", "dummy")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        save_provider("ollama")
        self.assertEqual(Config.load().provider, "ollama")
        self.assertEqual(tomllib.loads(self.path.read_text())["anthropic"]["api_key"], "dummy")

    def test_provider_remains_at_root_when_only_apple_music_exists(self):
        self.path.write_text('[apple_music]\nstorefront = "gb"\n')
        save_provider("openai", "dummy")
        self.assertEqual(Config.load().provider, "openai")
        self.assertEqual(Config.load().storefront, "gb")

    def test_replace_failure_leaves_only_original_file(self):
        original = 'provider = "ollama"\n'
        self.path.write_text(original)
        with patch.object(Path, "replace", side_effect=OSError), self.assertRaises(OSError):
            save_provider("openai", "dummy")
        self.assertEqual(self.path.read_text(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_cancelling_provider_selection_never_prompts_for_a_key(self):
        with patch("sonic_bloom.cli.selection.read_key", side_effect=KeyboardInterrupt), patch.object(
            self.app.console, "input"
        ) as prompt:
            self.assertFalse(self.app._setup())
            prompt.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_ollama_checks_native_endpoint(self):
        for base, expected in [
            (None, "http://localhost:11434/api/tags"),
            ("http://host/proxy/v1/", "http://host/proxy/api/tags"),
            ("http://host/", "http://host/api/tags"),
        ]:
            self.app.config = Config(provider="ollama", base_url=base)
            response = httpx.Response(200, json={"models": []}, request=httpx.Request("GET", expected))
            with self.subTest(base=base), patch("httpx.get", return_value=response) as get:
                self.assertTrue(self.app._check_ollama())
                get.assert_called_once_with(expected, timeout=3)

    def test_ollama_rejects_errors_and_unrelated_servers(self):
        self.app.config = Config(provider="ollama")
        request = httpx.Request("GET", "http://localhost:11434/api/tags")
        for result in [
            httpx.Response(404, request=request),
            httpx.Response(200, text="HTML", request=request),
            httpx.Response(200, json={}, request=request),
            httpx.ReadTimeout("timeout"),
            httpx.ConnectError("offline"),
        ]:
            with self.subTest(result=result), patch("httpx.get", side_effect=[result]):
                self.assertFalse(self.app._check_ollama())
