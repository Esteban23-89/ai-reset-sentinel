"""Packaging: versions, systemd units and the installer against a throwaway HOME."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "sentinel" / "ai_reset_sentinel"
UNITS = ROOT / "sentinel" / "systemd"
VERSION = "0.3.1"
WATCH = "ai-reset-sentinel-watch.service"
CHECK = "ai-reset-sentinel.service"
TIMER = "ai-reset-sentinel.timer"


def text(path):
    return (ROOT / path).read_text(encoding="utf-8")


def directives(name):
    """Unit file as {key: value}; comments and section headers are dropped."""
    lines = (UNITS / name).read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


class VersionTests(unittest.TestCase):
    def test_every_declaration_matches(self):
        self.assertEqual(tomllib.loads(text("sentinel/pyproject.toml"))["project"]["version"], VERSION)
        init = text("sentinel/ai_reset_sentinel/__init__.py")
        self.assertEqual(re.search(r'__version__ = "([^"]+)"', init)[1], VERSION)
        self.assertEqual(re.search(r"\[!\[Versión v([\d.]+)\]", text("README.md"))[1], VERSION)
        self.assertEqual(re.search(r"^## v?([\d.]+)", text("CHANGELOG.md"), re.M)[1], VERSION)
        self.assertIn("| `0.3.x` | Soportada |", text("SECURITY.md"))


class UnitTests(unittest.TestCase):
    def test_watch_unit(self):
        unit = directives(WATCH)
        expected = {
            "Type": "simple", "Restart": "on-failure", "StartLimitBurst": "5",
            "StartLimitIntervalSec": "300", "MemoryMax": "96M", "CPUQuota": "20%",
            "UMask": "0077", "NoNewPrivileges": "yes", "ProtectSystem": "strict",
            "ProtectHome": "read-only", "PrivateTmp": "yes", "StateDirectory": "ai-reset-sentinel",
            "StateDirectoryMode": "0700", "WantedBy": "default.target",
            "EnvironmentFile": "-%E/ai-reset-sentinel/options.env",
        }
        self.assertEqual({key: unit.get(key) for key in expected}, expected)
        self.assertTrue(unit["ExecStart"].endswith(" watch --notify desktop $AI_RESET_SENTINEL_WATCH_OPTS"))
        self.assertIn("AF_UNIX", unit["RestrictAddressFamilies"])
        # The logs and caches must stay readable and D-Bus reachable.
        for key in ("InaccessiblePaths", "PrivateNetwork", "ReadWritePaths"):
            self.assertNotIn(key, unit)

    def test_check_unit_and_timer(self):
        unit = directives(CHECK)
        self.assertEqual((unit["Type"], unit["UMask"], unit["NoNewPrivileges"]), ("oneshot", "0077", "yes"))
        self.assertTrue(unit["ExecStart"].endswith(" check --notify desktop $AI_RESET_SENTINEL_CHECK_OPTS"))
        self.assertEqual(directives(TIMER)["OnUnitActiveSec"], "15min")


class InstallerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.home = base / "home"
        self.home.mkdir()
        fake = base / "bin"
        fake.mkdir()
        self.log = base / "systemctl.log"
        systemctl = fake / "systemctl"
        systemctl.write_text('#!/bin/sh\nprintf \'%s\\n\' "$*" >> "$FAKE_LOG"\n', encoding="utf-8")
        systemctl.chmod(0o755)
        # A clean environment: no XDG_* or session bus from the real user leaks in.
        self.env = {
            "HOME": str(self.home),
            "PATH": os.pathsep.join([str(fake), str(Path(sys.executable).parent), "/usr/bin", "/bin"]),
            "FAKE_LOG": str(self.log),
            "TMPDIR": str(base),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.assertEqual(shutil.which("systemctl", path=self.env["PATH"]), str(systemctl))
        self.units = self.home / ".config/systemd/user"
        self.share = self.home / ".local/share/ai-reset-sentinel"
        self.state = self.home / ".local/state/ai-reset-sentinel"
        self.options = self.home / ".config/ai-reset-sentinel/options.env"

    def install(self, *args):
        self.log.write_text("", encoding="utf-8")
        result = subprocess.run(["bash", str(ROOT / "install.sh"), *args], env=self.env,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text(encoding="utf-8").splitlines()

    def option(self, name):
        return re.search(rf"^{name}=(.*)$", self.options.read_text(encoding="utf-8"), re.M)[1]

    def assert_all_modules_installed(self):
        modules = sorted(p.name for p in PACKAGE.glob("*.py"))
        self.assertIn("cli.py", modules)
        for name in modules:
            installed = self.share / "ai_reset_sentinel" / name
            self.assertEqual(installed.read_bytes(), (PACKAGE / name).read_bytes(), name)

    def test_fresh_install_and_repeat(self):
        calls = self.install()
        self.assert_all_modules_installed()
        for name in (CHECK, TIMER, WATCH):
            self.assertTrue((self.units / name).is_file(), name)
        self.assertIn(f"--user enable --now {TIMER}", calls)
        self.assertIn(f"--user enable {WATCH}", calls)
        self.assertIn(f"--user restart {WATCH}", calls)
        self.assertEqual(self.options.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.option("AI_RESET_SENTINEL_CHECK_OPTS"), "")
        self.assertEqual(self.option("AI_RESET_SENTINEL_WATCH_OPTS"), "")

        mine = "AI_RESET_SENTINEL_WATCH_OPTS=--codex-home 2=/srv/example/codex\n"
        self.options.write_text(mine, encoding="utf-8")
        self.assertIn(f"--user restart {WATCH}", self.install())
        self.assertEqual(self.options.read_text(encoding="utf-8"), mine)
        self.assert_all_modules_installed()

    def test_update_from_0_2_1_keeps_state_and_arguments(self):
        self.units.mkdir(parents=True)
        (self.units / CHECK).write_text(
            "[Service]\nExecStart=%h/.local/bin/ai-reset-sentinel check --notify desktop "
            "--usage-url http://127.0.0.1:8787/usage --no-community\n", encoding="utf-8")
        (self.share / "ai_reset_sentinel").mkdir(parents=True)
        (self.share / "ai_reset_sentinel" / "obsolete.py").write_text("", encoding="utf-8")
        self.state.mkdir(parents=True, mode=0o700)
        (self.state / "state.json").write_text('{"seen_keys": ["k"]}', encoding="utf-8")

        self.install()
        self.assertEqual((self.state / "state.json").read_text(encoding="utf-8"), '{"seen_keys": ["k"]}')
        self.assertEqual(self.option("AI_RESET_SENTINEL_CHECK_OPTS"),
                         "--usage-url http://127.0.0.1:8787/usage --no-community")
        self.assertEqual(self.option("AI_RESET_SENTINEL_WATCH_OPTS"),
                         "--usage-url http://127.0.0.1:8787/usage")
        self.assertFalse((self.share / "ai_reset_sentinel" / "obsolete.py").exists())
        self.assert_all_modules_installed()

    def test_time_zone_of_an_old_unit_also_reaches_the_watcher(self):
        self.units.mkdir(parents=True)
        (self.units / CHECK).write_text(
            "[Service]\nExecStart=%h/.local/bin/ai-reset-sentinel check --notify desktop "
            "--tz Europe/Madrid --no-community --tz=Europe/Lisbon\n", encoding="utf-8")
        self.install()
        self.assertEqual(self.option("AI_RESET_SENTINEL_CHECK_OPTS"),
                         "--tz Europe/Madrid --no-community --tz=Europe/Lisbon")
        self.assertEqual(self.option("AI_RESET_SENTINEL_WATCH_OPTS"),
                         "--tz Europe/Madrid --tz=Europe/Lisbon")

    def test_arguments_from_a_drop_in_are_carried_over(self):
        drop_in = self.units / f"{CHECK}.d"
        drop_in.mkdir(parents=True)
        override = ("[Service]\nExecStart=\nExecStart=%h/.local/bin/ai-reset-sentinel check "
                    "--notify desktop --usage-url=http://127.0.0.1:9000/usage\n")
        (drop_in / "override.conf").write_text(override, encoding="utf-8")
        self.install()
        self.assertEqual(self.option("AI_RESET_SENTINEL_WATCH_OPTS"),
                         "--usage-url=http://127.0.0.1:9000/usage")
        self.assertEqual((drop_in / "override.conf").read_text(encoding="utf-8"), override)

    def test_no_watch(self):
        calls = self.install("--no-watch")
        self.assertFalse((self.units / WATCH).exists())
        self.assertNotIn(f"--user enable {WATCH}", calls)
        self.install()
        calls = self.install("--no-watch")
        self.assertIn(f"--user disable --now {WATCH}", calls)
        self.assertFalse((self.units / WATCH).exists())
        self.assertTrue((self.units / TIMER).is_file())

    def test_no_autostart_does_not_enable(self):
        calls = self.install("--no-autostart")
        self.assertTrue((self.units / WATCH).is_file())
        self.assertFalse([c for c in calls if " enable " in c or " restart " in c])

    def test_uninstall_removes_everything_and_repeats(self):
        self.install()
        (self.state / "state.json").write_text("{}", encoding="utf-8")
        calls = self.install("--uninstall")
        self.assertIn(f"--user disable --now {WATCH}", calls)
        self.assertIn("--user disable --now " + TIMER, calls)
        left = [p for p in self.home.rglob("*")
                if (p.is_file() or p.is_symlink()) and "ai-reset-sentinel" in str(p.relative_to(self.home))]
        self.assertEqual(left, [])
        for folder in (self.share, self.state, self.options.parent):
            self.assertFalse(folder.exists(), folder)
        self.install("--uninstall")


if __name__ == "__main__":
    unittest.main()
