"""Pruebas offline de cuota real, historial, Antigravity (caso 28/12) y Claude."""
import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch

from _ruta import CAND

from ai_reset_sentinel import classifier, cli, notifier, quota_bridge, state  # noqa: E402

gi = ModuleType("gi")
gi.require_version = lambda *_: None
repo = ModuleType("gi.repository")
repo.AyatanaAppIndicator3 = repo.GLib = repo.Gtk = Mock()
spec = importlib.util.spec_from_file_location("tray", CAND / "tray/ai_reset_sentinel_tray.py")
tray = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"gi": gi, "gi.repository": repo}):
    spec.loader.exec_module(tray)


def antigravity_usage(c1_weekly, c2_weekly, c1_reset="2027-01-03T21:12:47Z", c2_reset="2027-01-04T13:32:38Z"):
    return {
        "version": 1,
        "accounts": [
            {
                "id": "antigravity-primary",
                "providerInstanceId": "antigravity",
                "label": "Antigravity · Cuenta 1",
                "windows": [
                    {"id": "gemini-5h", "kind": "session", "label": "Gemini · 5-hour",
                     "usedPercent": 20.0, "resetsAt": "2026-12-29T00:00:00Z"},
                    {"id": "gemini-weekly", "kind": "weekly", "label": "Gemini · Weekly",
                     "usedPercent": c1_weekly, "resetsAt": c1_reset},
                    {"id": "3p-weekly", "kind": "weekly", "label": "Claude & GPT · Weekly",
                     "usedPercent": 100.0, "resetsAt": "2026-12-31T14:23:31Z"},
                ],
            },
            {
                "id": "antigravity-secondary",
                "providerInstanceId": "antigravity",
                "label": "Antigravity · Cuenta 2",
                "windows": [
                    {"id": "gemini-5h", "kind": "session", "label": "Gemini · 5-hour",
                     "usedPercent": 10.0, "resetsAt": "2026-12-29T00:00:00Z"},
                    {"id": "gemini-weekly", "kind": "weekly", "label": "Gemini · Weekly",
                     "usedPercent": c2_weekly, "resetsAt": c2_reset},
                    {"id": "3p-weekly", "kind": "weekly", "label": "Claude & GPT · Weekly",
                     "usedPercent": 93.5, "resetsAt": "2027-01-01T22:32:24Z"},
                ],
            },
        ],
    }


def claude_cache_payload(five_hour, seven_day, reset_5h="2026-12-29T20:00:00.000Z",
                         reset_7d="2027-01-05T00:00:00.000Z", enabled=True):
    return {
        "driver": "claudeAgent",
        "enabled": enabled,
        "usageLimits": {
            "checkedAt": "2026-12-29T18:26:28.000Z",
            "windows": [
                {"id": "five_hour", "kind": "session", "label": "Session",
                 "usedPercent": five_hour, "resetsAt": reset_5h},
                {"id": "seven_day", "kind": "weekly", "label": "Weekly",
                 "usedPercent": seven_day, "resetsAt": reset_7d},
            ],
        },
    }


ANTIGRAVITY_DEC28_HTML = """
<a class="reset-row" href="/en/reset/2137657618319728735/">
  <time datetime="2026-12-28T21:11:06Z"></time>
  <strong>Neon/Helium year-end sprint</strong> Back to 100% · All users
</a>
<figure class="hero-quote">
  <blockquote cite="https://x.com/_mohansolo/status/2137657618319728735">
    Resetting Gemini quota again for all Antigravity users without changing weekly refresh time!
  </blockquote>
  <time datetime="2026-12-28T21:11:06Z"></time>
</figure>
"""

ANTIGRAVITY_DEC28_RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
  <item>
    <title>[Reset] Gemini quota reset</title>
    <category>Confirmed reset</category>
    <description>Confirmed reset. Resetting Gemini quota again for all Antigravity users without changing weekly refresh time!</description>
    <pubDate>Mon, 28 Dec 2026 21:11:06 GMT</pubDate>
    <link>https://geminireset.com/history/#e-2026-12-28</link>
    <guid>e-2026-12-28</guid>
  </item>
</channel></rss>
"""

EMPTY_RSS = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'


class QuotaRealTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR"))
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state_dir = self.root / "state"
        self.state_dir.mkdir(mode=0o700)
        self.fixtures = self.root / "fixtures"
        self.fixtures.mkdir()
        self.claude_dir = self.fixtures / "claude_caches"
        self.claude_dir.mkdir()
        p = patch.multiple(
            tray,
            STATE_DIR=self.state_dir,
            LATEST_JSON=self.state_dir / "latest_alerts.json",
            STATE_JSON=self.state_dir / "state.json",
            REVIEWED_JSON=self.state_dir / "reviewed_alerts.json",
        )
        p.start()
        self.addCleanup(p.stop)

    def _run_check(self, notify="stdout"):
        args = [
            "check",
            "--state-dir", str(self.state_dir),
            "--fixtures-dir", str(self.fixtures),
            "--no-community",
            "--no-detail-fetch",
            "--notify", notify,
        ]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(args)
        return rc, buf.getvalue()

    def test_dec28_antigravity_case_announcement_and_real_drop(self):
        """Reproduce el 28/12: 17:19 base -> 18:17 anuncio -> 20:00 caída real 24.4->0 y 9->3."""
        # Paso 1 (17:19 CLST = 20:19 UTC): antes del anuncio, se guarda la cuota base.
        (self.fixtures / "now.txt").write_text("2026-12-28T20:19:00Z")
        (self.fixtures / "geminireset-rss.xml").write_text(EMPTY_RSS)
        (self.fixtures / "usage.json").write_text(json.dumps(antigravity_usage(24.4, 9.0)))
        rc, out1 = self._run_check()
        self.assertEqual(rc, 0)
        self.assertEqual(tray.compute_status()[0], tray.ICON_CALM)
        qhist = json.loads((self.state_dir / "quota_history.json").read_text())
        self.assertEqual(len(qhist["samples"]), 1)
        self.assertEqual(qhist["latest"]["antigravity|antigravity-primary|gemini-weekly"]["used_percent"], 24.4)

        # Paso 2 (18:17 CLST = 21:17 UTC): aparece el anuncio confirmado del 28/12.
        (self.fixtures / "now.txt").write_text("2026-12-28T21:17:20Z")
        (self.fixtures / "airesetalert-antigravity.html").write_text(ANTIGRAVITY_DEC28_HTML)
        (self.fixtures / "geminireset-rss.xml").write_text(ANTIGRAVITY_DEC28_RSS)
        rc, out2 = self._run_check()
        self.assertEqual(rc, 0)
        self.assertIn("Antigravity · Reinicio confirmado", out2)
        self.assertIn("Cuenta 1", out2)
        self.assertIn("Cuenta 2", out2)
        self.assertIn("Qué hacer:", out2)
        # La bandeja DEBE ponerse roja ante un reinicio confirmado sin revisar.
        icon2, label2 = tray.compute_status()
        self.assertEqual(icon2, tray.ICON_ALERT)
        self.assertIn("Antigravity", label2)

        # Paso 3 (20:00 CLST = 23:00 UTC): la cuota cae 24.4->0 en C1 y 9->3 en C2 sin mover resetsAt.
        (self.fixtures / "now.txt").write_text("2026-12-28T23:00:00Z")
        (self.fixtures / "usage.json").write_text(json.dumps(antigravity_usage(0.0, 3.0)))
        rc, out3 = self._run_check()
        self.assertEqual(rc, 0)
        self.assertIn("Antigravity · 2 cuentas reiniciadas", out3)
        self.assertIn("Cuenta 1 · solo Gemini semanal 24,4 % → 0 %", out3)
        self.assertIn("Cuenta 2 · solo Gemini semanal 9 % → 3 %", out3)

        # Historial actualizado con el evento real corroborado.
        qhist3 = json.loads((self.state_dir / "quota_history.json").read_text())
        self.assertEqual(len(qhist3["events"]), 1)
        self.assertTrue(qhist3["events"][0]["corroborated"])
        self.assertEqual(len(qhist3["events"][0]["changes"]), 2)

        # Paso 4 (20:15 CLST): siguiente chequeo sin cambios -> no repite aviso, pero sigue ROJO hasta revisar.
        (self.fixtures / "now.txt").write_text("2026-12-28T23:15:00Z")
        rc, out4 = self._run_check()
        self.assertEqual(rc, 0)
        self.assertNotIn("Reinicio confirmado en tu cuota", out4)
        self.assertEqual(tray.compute_status()[0], tray.ICON_ALERT)

        # Paso 5: el usuario marca todo como revisado -> pasa a calma.
        _, pending = tray.upcoming_alerts()
        self.assertGreaterEqual(len(pending), 1)
        keys = [f"--key={a['key']}" for a in pending]
        self.assertEqual(cli.main(["mark-reviewed", "--state-dir", str(self.state_dir)] + keys), 0)
        self.assertEqual(tray.compute_status()[0], tray.ICON_CALM)
        dash = (self.state_dir / "dashboard.html").read_text()
        self.assertIn("Cuotas vigiladas", dash)
        self.assertIn("Antigravity · Cuenta 1", dash)

    def test_unannounced_antigravity_reset_fires_critical_desktop_alert(self):
        """Sin anuncio público: caída de cuota real genera aviso crítico (--urgency=critical, --expire-time=0)."""
        (self.fixtures / "now.txt").write_text("2026-12-28T18:00:00Z")
        (self.fixtures / "geminireset-rss.xml").write_text(EMPTY_RSS)
        (self.fixtures / "usage.json").write_text(json.dumps(antigravity_usage(42.0, 15.0)))
        self.assertEqual(self._run_check()[0], 0)

        (self.fixtures / "now.txt").write_text("2026-12-28T18:15:00Z")
        (self.fixtures / "usage.json").write_text(json.dumps(antigravity_usage(0.0, 15.0)))
        rc, out = self._run_check()
        self.assertEqual(rc, 0)
        self.assertIn("Antigravity · Cuenta 1 reiniciada", out)
        self.assertIn("Cuenta 1 · solo Gemini semanal 42 % → 0 %", out)
        self.assertNotIn("Cuenta 2", out)

        # Verificar que notify-send recibe --urgency=critical y --expire-time=0 para alertas críticas.
        alert = json.loads((self.state_dir / "latest_alerts.json").read_text())["alerts"][0]
        self.assertTrue(notifier.is_critical(alert))
        with patch.object(notifier.shutil, "which", return_value="notify-send"), \
             patch.object(notifier.subprocess, "run") as run:
            run.return_value = Mock(returncode=0)
            notifier.notify("desktop", "Antigravity · Reinicio", "Detalle",
                            notifier.is_critical(alert), webhook=False, dashboard=True)
            cmd = run.call_args.args[0]
            self.assertIn("--urgency=critical", cmd)
            self.assertIn("--expire-time=0", cmd)

    def test_claude_two_accounts_reset_without_announcement(self):
        """Claude: lectura segura de claudeAgent.json y claudeAgent-2.json y aviso sin anuncio."""
        (self.fixtures / "now.txt").write_text("2026-12-29T18:00:00Z")
        (self.fixtures / "geminireset-rss.xml").write_text(EMPTY_RSS)
        (self.claude_dir / "claudeAgent.json").write_text(json.dumps(claude_cache_payload(65, 30)))
        (self.claude_dir / "claudeAgent-2.json").write_text(json.dumps(claude_cache_payload(52, 33)))
        self.assertEqual(self._run_check()[0], 0)

        (self.fixtures / "now.txt").write_text("2026-12-29T18:15:00Z")
        (self.claude_dir / "claudeAgent.json").write_text(json.dumps(claude_cache_payload(65, 0)))
        (self.claude_dir / "claudeAgent-2.json").write_text(json.dumps(claude_cache_payload(52, 4)))
        rc, out = self._run_check()
        self.assertEqual(rc, 0)
        self.assertIn("Claude · 2 cuentas reiniciadas", out)
        self.assertIn("Cuenta 1 · solo semanal 30 % → 0 %", out)
        self.assertIn("Cuenta 2 · solo semanal 33 % → 4 %", out)
        self.assertEqual(tray.compute_status()[0], tray.ICON_ALERT)
        dash = (self.state_dir / "dashboard.html").read_text()
        self.assertIn("Claude · Cuenta 1", dash)
        self.assertIn("Claude · Cuenta 2", dash)

    def test_normal_scheduled_rollover_does_not_fire_false_positive(self):
        """Un reinicio semanal o de 5h normal (resetsAt avanza) NO debe disparar alerta falsa."""
        (self.fixtures / "now.txt").write_text("2027-01-03T21:00:00Z")
        (self.fixtures / "geminireset-rss.xml").write_text(EMPTY_RSS)
        (self.fixtures / "usage.json").write_text(
            json.dumps(antigravity_usage(85.0, 50.0, c1_reset="2027-01-03T21:12:47Z")))
        self.assertEqual(self._run_check()[0], 0)

        # Pasa la hora del reinicio normal y resetsAt avanza a la semana siguiente.
        (self.fixtures / "now.txt").write_text("2027-01-03T21:15:00Z")
        (self.fixtures / "usage.json").write_text(
            json.dumps(antigravity_usage(0.0, 50.0, c1_reset="2027-01-10T21:12:47Z")))
        rc, out = self._run_check()
        self.assertEqual(rc, 0)
        self.assertNotIn("Reinicio de cuota detectado", out)
        self.assertEqual(tray.compute_status()[0], tray.ICON_CALM)

    def test_claude_cache_security_ignores_symlinks_disabled_and_unrelated_files(self):
        """No sigue symlinks, ignora cuentas deshabilitadas y nunca lee otros archivos."""
        target = self.root / "outside.json"
        target.write_text(json.dumps(claude_cache_payload(10, 10)))
        (self.claude_dir / "claudeAgent-3.json").symlink_to(target)
        (self.claude_dir / "claudeAgent-2.json").write_text(json.dumps(claude_cache_payload(10, 10, enabled=False)))
        (self.claude_dir / "auth.json").write_text('{"secret": "never"}')
        (self.claude_dir / "claudeAgent.json").write_text(json.dumps(claude_cache_payload(20, 15)))
        accounts = quota_bridge.read_claude_caches(self.claude_dir)
        self.assertEqual(len(accounts), 1)
        self.assertEqual(accounts[0]["account_id"], "claude-1")

    def test_antigravity_3p_window_not_confused_with_claude_provider(self):
        """La ventana 'Claude & GPT · Weekly' dentro de Antigravity pertenece a antigravity, no a claude."""
        snap = quota_bridge.parse_usage_snapshot(json.dumps(antigravity_usage(10.0, 20.0)))
        self.assertEqual({a["provider"] for a in snap["accounts"]}, {"antigravity"})

    def test_claude_reset_with_public_announcement_is_corroborated(self):
        """Claude con anuncio público + caída real de cuota se marca corroborado."""
        (self.fixtures / "now.txt").write_text("2026-12-29T18:00:00Z")
        (self.fixtures / "geminireset-rss.xml").write_text(EMPTY_RSS)
        (self.claude_dir / "claudeAgent.json").write_text(json.dumps(claude_cache_payload(40, 55)))
        self.assertEqual(self._run_check()[0], 0)

        claude_html = """
        <a class="reset-row" href="/en/reset/999888777/">
          <time datetime="2026-12-29T18:10:00Z"></time>
          <strong>Claude holiday reset</strong> Back to 100% · All users
        </a>
        """
        (self.fixtures / "now.txt").write_text("2026-12-29T18:15:00Z")
        (self.fixtures / "airesetalert-claude.html").write_text(claude_html)
        (self.claude_dir / "claudeAgent.json").write_text(json.dumps(claude_cache_payload(40, 0)))
        rc, out = self._run_check()
        self.assertEqual(rc, 0)
        self.assertIn("Claude · Cuenta 1 reiniciada", out)
        self.assertIn("Cuenta 1 · solo semanal 55 % → 0 %", out)
        qhist = json.loads((self.state_dir / "quota_history.json").read_text())
        self.assertTrue(qhist["events"][0]["corroborated"])

    def test_damaged_quota_history_does_not_stop_check(self):
        (self.fixtures / "now.txt").write_text("2026-12-28T20:19:00Z")
        (self.fixtures / "geminireset-rss.xml").write_text(EMPTY_RSS)
        (self.fixtures / "usage.json").write_text(json.dumps(antigravity_usage(24.4, 9.0)))
        path = self.state_dir / "quota_history.json"
        for content in ("{broken", "[]", '{"latest": {"a": {"provider": []}}, "events": [1]}'):
            with self.subTest(content=content):
                self.state_dir.mkdir(mode=0o700, exist_ok=True)
                path.write_text(content)
                path.chmod(0o600)
                rc, _ = self._run_check()
                self.assertEqual(rc, 0)
                self.assertTrue(json.loads(path.read_text())["latest"])

    def test_quota_history_bounded_and_deduplicated(self):
        """El historial acota muestras (<= 160) y evita duplicar muestras iguales en < 1 h."""
        snap = quota_bridge.parse_usage_snapshot(json.dumps(antigravity_usage(10.0, 20.0)))
        hist = {}
        hist = quota_bridge.update_quota_history(hist, snap, "2026-12-28T10:00:00Z")
        hist = quota_bridge.update_quota_history(hist, snap, "2026-12-28T10:15:00Z")
        self.assertEqual(len(hist["samples"]), 1)
        hist = quota_bridge.update_quota_history(hist, snap, "2026-12-28T11:05:00Z")
        self.assertEqual(len(hist["samples"]), 2)


if __name__ == "__main__":
    unittest.main()
