"""Marca de revisado: CLI, dashboard y bandeja, con datos ficticios y sin red ni escritorio."""
import importlib.util, json, os, sys, tempfile, unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, patch
from _ruta import CAND as C, TMP
from ai_reset_sentinel import cli, state
gi = ModuleType("gi"); gi.require_version = lambda *_: None
repo = ModuleType("gi.repository"); repo.AyatanaAppIndicator3 = repo.GLib = repo.Gtk = Mock()
spec = importlib.util.spec_from_file_location("tray", C / "tray/ai_reset_sentinel_tray.py")
tray = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"gi": gi, "gi.repository": repo}): spec.loader.exec_module(tray)


class T(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(dir=TMP); self.addCleanup(d.cleanup)
        self.d = Path(d.name); os.chmod(self.d, 0o700)
        p = patch.multiple(tray, STATE_DIR=self.d, LATEST_JSON=self.d/"latest_alerts.json",
                           STATE_JSON=self.d/"state.json", REVIEWED_JSON=self.d/"reviewed_alerts.json")
        p.start(); self.addCleanup(p.stop)

    def feed(self, *rows):
        (self.d/"latest_alerts.json").write_text(json.dumps({"alerts": [
            dict(key=k, provider="codex", title=k, categoria="reinicio_global_inminente",
                 severity="critica", deadline_utc=dl, published_at=f"2026-12-2{i}T00:00:00Z")
            for i, (k, dl) in enumerate(rows)]}))

    def mark(self, *keys):
        return cli.main(["mark-reviewed", "--state-dir", str(self.d)] + [f"--key={k}" for k in keys])

    def icon(self): return tray.compute_status()[0]
    def page(self): return (self.d/"dashboard.html").read_text()

    def test_red_until_all_reviewed_then_new_one_reopens(self):
        self.feed(("a", None), ("b", None)); self.assertEqual(self.icon(), tray.ICON_ALERT)
        self.assertEqual(self.mark("a"), 0); self.assertEqual(self.icon(), tray.ICON_ALERT)
        self.assertIn('card sev-critica', self.page())
        self.mark("b"); self.assertEqual(self.icon(), tray.ICON_CALM)
        self.assertNotIn('card sev-critica', self.page()); self.assertIn("✓ REVISADO", self.page())
        self.feed(("a", None), ("b", None), ("c", None)); self.assertEqual(self.icon(), tray.ICON_ALERT)

    def test_new_deadline_reopens(self):
        self.feed(("a", "2026-12-27T00:00:00Z")); self.mark("a"); self.assertEqual(self.icon(), tray.ICON_CALM)
        self.feed(("a", "2026-12-28T00:00:00Z")); self.assertEqual(self.icon(), tray.ICON_ALERT)

    def test_stale_key_is_rejected(self):
        self.feed(("a", None)); self.assertEqual(self.mark("zzz"), 1)
        self.assertFalse((self.d/"reviewed_alerts.json").exists())

    def test_saved_while_a_check_holds_the_lock(self):
        self.feed(("a", None))
        with state.locked(self.d): self.assertEqual(self.mark("a"), 0)
        self.assertEqual(self.icon(), tray.ICON_CALM)

    def test_corrupt_review_file_stays_red(self):
        self.feed(("a", None)); (self.d/"reviewed_alerts.json").write_text("{x")
        self.assertEqual(self.icon(), tray.ICON_ALERT); self.assertEqual(self.mark("a"), 0)


if __name__ == "__main__":
    unittest.main()
