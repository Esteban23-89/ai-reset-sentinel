"""Aviso por ronda, notify_desktop, candado de cuota, vista y bandeja. Sin red, escritorio ni avisos."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock, Mock, patch

from _ruta import CAND

from ai_reset_sentinel import notifier, state  # noqa: E402

gi = ModuleType("gi")
gi.require_version = lambda *_: None
repo = ModuleType("gi.repository")
repo.AyatanaAppIndicator3 = repo.GLib = repo.Gtk = MagicMock()
spec = importlib.util.spec_from_file_location("tray_round", CAND / "tray/ai_reset_sentinel_tray.py")
tray = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"gi": gi, "gi.repository": repo}):
    spec.loader.exec_module(tray)

NOW = "2026-12-30T01:49:30Z"  # 29/12 22:49:30 en Santiago


def change(number, window="seven_day", prev=59.0, curr=0.0, label=None):
    kind = "weekly" if window == "seven_day" else "session"
    return {"provider": "codex", "account_id": f"codex-{number}",
            "account_label": label or f"Codex · Cuenta {number}",
            "window_id": window, "window_label": "Weekly" if kind == "weekly" else "Session",
            "kind": kind, "prev_used": prev, "curr_used": curr}


def both(number):
    return [change(number, "five_hour", 44.0), change(number)]


def event(*changes, **extra):
    base = {"id": f"e{id(changes)}", "provider": "codex", "observed_at": "2026-12-30T01:49:10Z",
            "first_seen_at": "2026-12-30T01:49:02Z", "detected_at": "2026-12-30T01:49:05Z",
            "latency_seconds": 4.2, "round_id": "r1", "changes": list(changes)}
    base.update(extra)
    return base


class RoundMessageTests(unittest.TestCase):
    def test_three_accounts(self):
        events = [event(*both(3)), event(*both(1)), event(*both(2), first_seen_at="2026-12-30T01:49:20Z")]
        title, body = notifier.round_message(events, NOW)
        self.assertEqual(title, "Codex · 3 cuentas reiniciadas")
        self.assertEqual(body.split("\n"), [
            "Hacia las 22:49",
            "Cuenta 1 · semanal 59 % → 0 % · 5 h 44 % → 0 %",
            "Cuenta 2 · semanal 59 % → 0 % · 5 h 44 % → 0 %",
            "Cuenta 3 · semanal 59 % → 0 % · 5 h 44 % → 0 %",
        ])

    def test_one_account_one_window_and_decimal_comma(self):
        title, body = notifier.round_message([event(change(2, prev=59.5, curr=0.4))], NOW)
        self.assertEqual(title, "Codex · Cuenta 2 reiniciada")
        self.assertEqual(body, "Hacia las 22:49\nCuenta 2 · solo semanal 59,5 % → 0,4 %")

    def test_eight_accounts_fit(self):
        title, body = notifier.round_message([event(*both(n)) for n in range(1, 9)], NOW)
        lines = body.split("\n")
        self.assertEqual(title, "Codex · 8 cuentas reiniciadas")
        self.assertEqual(len(lines), 8)
        self.assertTrue(all(len(line) <= notifier.LINE_WIDTH for line in lines))
        self.assertEqual(lines[-1], "Y 2 cuentas más: Cuenta 7, Cuenta 8")

    def test_seven_single_window_accounts_all_listed(self):
        _, body = notifier.round_message([event(change(n)) for n in range(1, 8)], NOW)
        self.assertEqual(len(body.split("\n")), 8)
        self.assertIn("Cuenta 7 · solo semanal", body)

    def test_repeated_window_merges_and_other_day(self):
        events = [event(change(1, prev=59, curr=3)), event(change(1, prev=3, curr=0))]
        _, body = notifier.round_message(events, "2026-12-30T12:00:00Z")
        self.assertEqual(body, "Hacia las 22:49 del 29/12\nCuenta 1 · solo semanal 59 % → 0 %")

    def test_old_event_without_new_fields(self):
        old = {"id": "old", "provider": "codex", "observed_at": "2026-12-30T01:30:00Z",
               "changes": [change(1)]}
        title, body = notifier.round_message([old], NOW)
        self.assertEqual(title, "Codex · Cuenta 1 reiniciada")
        self.assertTrue(body.startswith("Hacia las 22:30\n"))

    def test_hostile_labels(self):
        for label in ("<b>x</b>\nSegunda\r\nTercera", "a\u202egpj.exe\u2066", "X" * 10000):
            title, body = notifier.round_message([event(change(1, label=label))], NOW)
            self.assertEqual(len(body.split("\n")), 2)
            self.assertLess(len(title), 80)
            self.assertLess(len(body), 120)
            self.assertFalse(any(c in title + body for c in "\r\u202e\u2066"))

    def test_malformed_changes_do_not_break(self):
        title, body = notifier.round_message(
            [event("x", {"prev_used": "alto", "curr_used": None}, first_seen_at="mal")], NOW)
        self.assertEqual(title, "Codex · Cuota reiniciada")
        self.assertEqual(body, "Hacia las 22:49")
        with self.assertRaises(ValueError):
            notifier.round_message([], NOW)


class NotifyDesktopTests(unittest.TestCase):
    def setUp(self):
        for target, name, value in (
                (notifier.shutil, "which", Mock(return_value="notify-send")),
                (notifier.subprocess, "run", Mock()), (notifier, "play_sound", Mock())):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.run_mock = notifier.subprocess.run

    def result(self, code=0, out=b"", err=b""):
        return Mock(returncode=code, stdout=out, stderr=err)

    def test_id_replace_escape_env_and_timeout(self):
        self.run_mock.return_value = self.result(out=b"41\n")
        with patch.dict(os.environ, {"SECRET_TOKEN": "x"}):
            self.assertEqual(notifier.notify_desktop("<b>\u202eT", "a\\074 <i>\x00\n&", replace_id=7), 41)
        cmd = self.run_mock.call_args.args[0]
        kwargs = self.run_mock.call_args.kwargs
        for flag in ("--print-id", "--replace-id=7", "--urgency=critical", "--expire-time=0"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[-3:], ["--", "&lt;b&gt; T", "a＼074 &lt;i&gt;\n&amp;"])
        self.assertFalse(kwargs["shell"])
        self.assertLessEqual(kwargs["timeout"], 4)
        self.assertNotIn("SECRET_TOKEN", kwargs["env"])
        notifier.play_sound.assert_not_called()

    def test_huge_text_is_bounded(self):
        self.run_mock.return_value = self.result(out=b"1")
        notifier.notify_desktop("T" * 10000, "B" * 10000, critical=False)
        cmd = self.run_mock.call_args.args[0]
        self.assertEqual((len(cmd[-2]), len(cmd[-1])), (240, 1800))
        self.assertIn("--urgency=normal", cmd)
        self.assertNotIn("--expire-time=0", cmd)

    def test_missing_binary(self):
        notifier.shutil.which.return_value = None
        self.assertIsNone(notifier.notify_desktop("t", "b", sound=True))
        self.run_mock.assert_not_called()
        notifier.play_sound.assert_not_called()

    def test_without_print_id(self):
        for error in (b"Unknown option --print-id", "Opción desconocida --replace-id=3".encode()):
            self.run_mock.reset_mock()
            self.run_mock.side_effect = [self.result(1, err=error), self.result()]
            self.assertEqual(notifier.notify_desktop("t", "b", replace_id=3, sound=True), 0)
            retry = self.run_mock.call_args.args[0]
            self.assertNotIn("--print-id", retry)
            self.assertFalse(any(a.startswith("--replace-id") for a in retry))

    def test_other_failure_is_not_retried(self):
        self.run_mock.return_value = self.result(1, err=b"no daemon")
        self.assertIsNone(notifier.notify_desktop("t", "b", sound=True))
        self.assertEqual(self.run_mock.call_count, 1)
        notifier.play_sound.assert_not_called()

    def test_non_numeric_output(self):
        for out in (b"", b"abc", b"-3", b"9" * 50):
            self.run_mock.return_value = self.result(out=out)
            self.assertEqual(notifier.notify_desktop("t", "b"), 0)

    def test_timeout_and_os_error(self):
        for error in (subprocess.TimeoutExpired("notify-send", 4), OSError()):
            self.run_mock.side_effect = error
            self.assertIsNone(notifier.notify_desktop("t", "b"))

    def test_sound_after_delivery(self):
        self.run_mock.return_value = self.result(out=b"5")
        self.assertEqual(notifier.notify_desktop("t", "b", sound=True), 5)
        notifier.play_sound.assert_called_once()


HOLDER = """
import sys
sys.path.insert(0, sys.argv[1])
from ai_reset_sentinel import state
with state.quota_locked(sys.argv[2]):
    print("held", flush=True)
    sys.stdin.readline()
"""


class StateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "state"
        self.root.mkdir(mode=0o700)

    def test_two_processes_compete_for_quota_lock(self):
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", HOLDER, str(CAND), str(self.root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "held")
            with self.assertRaises(BlockingIOError):
                with state.quota_locked(self.root, timeout=0.1):
                    self.fail("el candado estaba tomado")
            # The long check lock is independent from the quota lock.
            with state.locked(self.root):
                pass
            child.stdin.write("\n")
            child.stdin.flush()
            with state.quota_locked(self.root, timeout=5) as fd:
                state.write(fd, "quota_history.json", {"ok": True})
        finally:
            child.communicate(timeout=10)
        self.assertEqual(child.returncode, 0)
        self.assertEqual((self.root / ".quota.lock").stat().st_mode & 0o777, 0o600)

    def test_quota_lock_accepts_open_directory_fd(self):
        with state.locked(self.root) as fd:
            with state.quota_locked(fd) as inner:
                self.assertEqual(inner, fd)
            state.write(fd, "quota_history.json", {})  # fd stays open

    def test_quota_lock_rejects_symlink(self):
        (self.root / ".quota.lock").symlink_to(self.root / "target")
        with self.assertRaises((OSError, ValueError)):
            with state.quota_locked(self.root):
                pass

    def test_dashboard_rounds_and_old_events(self):
        history = {"events": [
            {"id": "old", "provider": "claude", "observed_at": "2026-12-28T12:00:00Z",
             "changes": [dict(change(1), provider="claude", account_label="<img> raro")]},
            event(*both(1)), event(*both(2), latency_seconds=65, delivery={"done": True}),
            "basura",
        ]}
        page = state.dashboard({"alerts": [], "generated_at": NOW}, {}, history)
        section = page.split("Reinicios detectados")[1].split("</section>")[0]
        self.assertIn("<td>29/12 22:49</td><td>Codex</td><td>Cuenta 1, Cuenta 2</td>"
                      "<td>4,2 s a 1 min 5 s</td>", section)
        self.assertIn("<td>28/12 09:00</td><td>Claude</td><td>&lt;img&gt; raro</td><td>Sin dato</td>", section)
        self.assertLess(section.index("Codex"), section.index("Claude"))
        self.assertNotIn("<img>", page)
        self.assertNotIn("Reinicios detectados", state.dashboard({"alerts": []}))


class TrayTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(tmp.cleanup)
        self.latest = Path(tmp.name) / "latest_alerts.json"
        patcher = patch.multiple(tray, LATEST_JSON=self.latest,
                                 STATE_JSON=self.latest.with_name("state.json"),
                                 REVIEWED_JSON=self.latest.with_name("reviewed.json"),
                                 AUTOSTART_FILE=self.latest.with_name("autostart"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_refreshes_only_when_alerts_change(self):
        self.assertEqual(tray.WATCH_SECONDS, 2)
        with patch.object(tray.shutil, "which", return_value=None):
            icon = tray.SentinelTray()
            with patch.object(icon, "refresh") as refresh:
                self.assertTrue(icon.watch_tick())
                refresh.assert_not_called()
                self.latest.write_text(json.dumps({"alerts": []}))
                icon.watch_tick()
                icon.watch_tick()
                refresh.assert_called_once()

    def test_watcher_probe_never_waits(self):
        process = Mock(spec=["poll", "kill"])
        clock = Mock(return_value=100.0)
        with patch.object(tray.shutil, "which", return_value="systemctl"), \
                patch.object(tray.subprocess, "Popen", return_value=process) as popen, \
                patch.object(tray.time, "monotonic", clock):
            probe = tray.WatcherProbe()
            process.poll.return_value = None
            self.assertEqual(probe.poll(), "Vigilante en vivo: sin dato")
            self.assertEqual(popen.call_args.args[0],
                             ["systemctl", "--user", "is-active", "ai-reset-sentinel-watch.service"])
            process.poll.return_value = 0
            clock.return_value = 102.0
            self.assertEqual(probe.poll(), "Vigilante en vivo: activo")
            self.assertEqual(popen.call_count, 1)
            clock.return_value = 111.0
            process.poll.return_value = 3
            probe.poll()
            self.assertEqual(probe.poll(), "Vigilante en vivo: detenido")


if __name__ == "__main__":
    unittest.main()
