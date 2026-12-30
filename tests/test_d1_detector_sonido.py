"""Offline regression tests. No providers, desktop or players required."""
import contextlib
import io
import json
import os
import stat
import subprocess
import unittest
import wave
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import _ruta  # noqa: F401
from ai_reset_sentinel import cli, notifier, quota_bridge as quota
from ai_reset_sentinel.parsers import instant, iso


NOW = instant("2026-12-29T15:00:00Z")
PROVIDERS = ("antigravity", "codex", "claude")


def at(minutes):
    return iso(NOW + timedelta(minutes=minutes)) if minutes is not None else None


def snapshot(provider, *windows, account="1"):
    data = {"version": 1, "accounts": [{
        "id": account, "providerInstanceId": provider, "label": f"Cuenta {account}",
        "windows": [{"id": kind, "kind": kind, "usedPercent": used, "resetsAt": at(minutes)}
                    for kind, used, minutes in windows],
    }]}
    return quota.collect_usage_snapshot(usage_bytes=json.dumps(data).encode(), claude_cache_dir=False)


def detect(before, after, observed=-15):
    latest = quota.update_quota_history({}, before, at(observed))["latest"]
    return quota.detect_quota_resets(latest, after, NOW)


def message(provider, changes, announced=False):
    event = dict(id="local", provider=provider, observed_at=at(0),
                 changes=changes, corroborated=announced)
    return notifier.message(cli._quota_alert_from_event(event), NOW, None, "inicial")


class Detector(unittest.TestCase):
    def test_same_cycle_thresholds_and_fields(self):
        for provider in PROVIDERS:
            for kind, prev, curr, drift in [
                ("weekly", 15, 10, 10), ("weekly", 3, 1, -10),
                ("session", 30, 20, -10), ("session", 5, 1, 10),
            ]:
                with self.subTest(provider=provider, kind=kind, prev=prev):
                    before = snapshot(provider, (kind, prev, 180))
                    after = snapshot(provider, (kind, curr, 180 + drift))
                    change, = detect(before, after)[provider]
                    self.assertEqual(change, dict(
                        anomaly_kind="same_cycle", provider=provider, account_id="1",
                        account_label="Cuenta 1", window_id=kind, window_label=kind, kind=kind,
                        prev_used=prev, curr_used=curr, prev_free=100-prev, curr_free=100-curr,
                        drop=prev-curr, prev_resets_at=at(180), resets_at=at(180 + drift),
                        prev_observed_at=at(-15), observed_at=at(0), slot_key=f"{provider}|1|{kind}"))

    def test_early_reset_moved_or_removed(self):
        for provider in PROVIDERS:
            for kind, minutes in [("weekly", 121), ("session", 31)]:
                for reset, prev, curr in [(minutes + 11, 25, 15), (None, 5, 1), (minutes - 11, 50, 0)]:
                    with self.subTest(provider=provider, kind=kind, reset=reset):
                        before = snapshot(provider, (kind, prev, minutes))
                        after = snapshot(provider, (kind, curr, reset))
                        changes = detect(before, after)[provider]
                        self.assertEqual(changes[0]["anomaly_kind"], "early_reset")
                        self.assertEqual(changes[0]["prev_resets_at"], at(minutes))
                        self.assertEqual(changes[0]["resets_at"], at(reset))
                        title, body = message(provider, changes)
                        self.assertIn(provider.capitalize(), title)
                        self.assertIn("reinicio anticipado", body.lower())

    def test_coupled_wipe_session_first_with_six_days_left(self):
        for provider in PROVIDERS:
            for new_week, new_session in [(8640, None), (10080, 300), (None, 20)]:
                with self.subTest(provider=provider, week=new_week, session=new_session):
                    before = snapshot(provider, ("session", 5, 20), ("weekly", 49, 8640))
                    after = snapshot(provider, ("session", 1, new_session), ("weekly", 0, new_week))
                    changes = detect(before, after)[provider]
                    self.assertEqual(len(changes), 2)
                    session, weekly = changes
                    self.assertEqual(session["anomaly_kind"], "coupled_wipe")
                    self.assertTrue(weekly["coupled_with_session"])
                    self.assertEqual(weekly["anomaly_kind"], "same_cycle" if new_week == 8640 else "early_reset")
                    title, body = message(provider, changes, announced=True)
                    self.assertIn(provider.capitalize(), title)
                    self.assertEqual(body.lower().count("se vaciaron juntas"), 1)
                    self.assertIn("semanal", body)
                    self.assertIn("5 h", body)

    def test_different_accounts_and_normal_session_never_couple(self):
        for provider in PROVIDERS:
            before = snapshot(provider, ("weekly", 30, 8640), ("session", 40, 5))
            after = snapshot(provider, ("weekly", 0, 8640), ("session", 0, 300))
            before["accounts"].extend(snapshot(provider, ("session", 40, 20), account="2")["accounts"])
            after["accounts"].extend(snapshot(provider, ("session", 0, None), account="2")["accounts"])
            change, = detect(before, after)[provider]
            self.assertEqual(change["kind"], "weekly")
            self.assertNotIn("coupled_with_session", change)

    def test_normal_rollovers_and_five_minute_guard(self):
        for provider in PROVIDERS:
            for kind, cycle in [("weekly", 10080), ("session", 300)]:
                for old in (-1, 0, 5):
                    before = snapshot(provider, (kind, 99, old))
                    for new in (old, cycle, None):
                        with self.subTest(provider=provider, kind=kind, old=old, new=new):
                            self.assertEqual(detect(before, snapshot(provider, (kind, 0, new))), {})

    def test_noise_insufficient_lead_and_stale_samples(self):
        for provider in PROVIDERS:
            for kind, limit, threshold in [("weekly", 120, 5), ("session", 30, 10)]:
                for prev, curr, old, new in [
                    (20, 15.01, 200, 200), (20, 20-threshold+0.01, 200, 200),
                    (2.99, 0, 200, 200), (20, 10.01, 200, None), (4.99, 1, 200, None),
                    (99, 0, limit, None), (99, 0, None, 200), (99, 0, 8, 0),
                ]:
                    with self.subTest(provider=provider, kind=kind, prev=prev, old=old):
                        self.assertEqual(detect(snapshot(provider, (kind, prev, old)),
                                                snapshot(provider, (kind, curr, new))), {})
                for observed in (-10081, 1):
                    self.assertEqual(detect(snapshot(provider, (kind, 99, 200)),
                                            snapshot(provider, (kind, 0, 200)), observed), {})

    def test_other_windows_keep_only_legacy_same_cycle_detection(self):
        before = snapshot("codex", ("monthly", 30, 300))
        after = snapshot("codex", ("monthly", 20, 300))
        self.assertEqual(detect(before, after)["codex"][0]["anomaly_kind"], "same_cycle")
        self.assertEqual(detect(before, snapshot("codex", ("monthly", 0, None))), {})

    def test_codex_announcements_omit_balance(self):
        accounts = snapshot("codex", ("weekly", 35, 120))["accounts"]
        for phase, category in [("announce", "reinicio_global_inminente"),
                                ("complete", "reinicio_global_reciente")]:
            alert = dict(provider="codex", categoria=category, phase=phase, source="public",
                         deadline_utc=at(10), quota_changes=[{}])
            _, body = notifier.message(alert, NOW, 35, "inicial", accounts=accounts)
            self.assertNotIn("%", body)
            self.assertNotIn("saldo", body.lower())


class Audio(unittest.TestCase):
    def setUp(self):
        self.players = set()
        self.enterContext(patch.object(notifier.shutil, "which",
                                       side_effect=lambda name: "/bin/" + name if name in self.players else None))
        self.run = self.enterContext(patch.object(notifier.subprocess, "run", return_value=Mock(returncode=0, stdout=b"7\n", stderr=b"")))
        self.exists = self.enterContext(patch.object(Path, "is_file", return_value=False))

    def test_standard_sound_and_clean_environment(self):
        self.players.update(["pw-play", "paplay", "canberra-gtk-play"])
        self.exists.return_value = True
        clean = {k: "value" for k in ("PATH", "HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "PULSE_SERVER")}
        with patch.dict(os.environ, dict(clean, UNRELATED="excluded"), clear=True):
            self.assertTrue(notifier.play_sound())
        self.run.assert_called_once()
        args, kw = self.run.call_args
        self.assertEqual(args[0], ["/bin/pw-play", "/usr/share/sounds/freedesktop/stereo/complete.oga"])
        self.assertEqual(kw["env"], clean)
        self.assertIs(kw["shell"], False)
        self.assertTrue(0 < kw["timeout"] <= 3)

    def test_second_file_and_paplay(self):
        self.players.update(["pw-play", "paplay"])
        self.exists.side_effect = [False, True]
        self.run.side_effect = [OSError(), Mock(returncode=0)]
        self.assertTrue(notifier.play_sound())
        self.assertEqual(self.run.call_args.args[0], ["/bin/paplay", "/usr/share/sounds/freedesktop/stereo/bell.oga"])

    def test_canberra_after_failed_player(self):
        self.players.update(["pw-play", "canberra-gtk-play"])
        self.exists.return_value = True
        self.run.side_effect = [Mock(returncode=1), Mock(returncode=0)]
        self.assertTrue(notifier.play_sound())
        self.assertEqual(self.run.call_args.args[0], ["/bin/canberra-gtk-play", "-i", "complete"])

    def test_private_wave_removed_on_success_and_timeout(self):
        self.players.add("aplay")
        paths = []

        def inspect(cmd, **kwargs):
            self.assertEqual(cmd[0], "/bin/aplay")
            path = Path(cmd[1])
            paths.append(path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            with wave.open(str(path)) as wav:
                self.assertEqual((wav.getnchannels(), wav.getsampwidth()), (1, 2))
                self.assertAlmostEqual(wav.getnframes() / wav.getframerate(), 0.35, places=3)
                self.assertTrue(any(wav.readframes(wav.getnframes())))
            if len(paths) == 2:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            return Mock(returncode=0)

        self.run.side_effect = inspect
        self.assertTrue(notifier.play_sound())
        self.assertFalse(notifier.play_sound())
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(not path.exists() for path in paths))

    def test_no_player_and_unwritable_temp(self):
        self.assertFalse(notifier.play_sound())
        self.players.add("aplay")
        with patch.object(notifier.tempfile, "NamedTemporaryFile", side_effect=PermissionError):
            self.assertFalse(notifier.play_sound())
        self.run.assert_not_called()

    def test_notification_success_independent_of_audio(self):
        self.players.add("notify-send")
        with patch.object(notifier, "play_sound", return_value=False) as play:
            self.assertTrue(notifier.notify("desktop", "a", "b", True, webhook=False))
            with contextlib.redirect_stdout(io.StringIO()):
                for mode in ("stdout", "none"):
                    self.assertTrue(notifier.notify(mode, "a", "b", webhook=False, sound=True))
            play.assert_not_called()
            self.assertTrue(notifier.notify("desktop", "a", "b", True, webhook=False, sound=True))
            play.assert_called_once_with("reset")

    def test_test_sound_without_state_or_audio(self):
        with patch.object(notifier, "play_sound", side_effect=[True, False]) as play, \
                patch.object(cli.state, "locked", side_effect=AssertionError):
            self.assertEqual(cli.main(["test-sound", "--dry-run"]), 0)
            self.assertEqual(cli.main(["test-sound", "--fixtures-dir", "."]), 0)
            play.assert_not_called()
            self.assertEqual(cli.main(["test-sound"]), 0)
            play.assert_called_once_with("reset")
            self.assertEqual(cli.main(["test-sound"]), 1)

    def test_joint_reset_saved_exported_and_sounded_once(self):
        before = snapshot("codex", ("weekly", 70, 8640), ("session", 40, 25))
        after = snapshot("codex", ("weekly", 0, None), ("session", 0, 300))
        files = {"quota_history.json": quota.update_quota_history({}, before, at(-15))}
        args = cli.arguments(["check", "--no-claude-cache"])
        self.players.add("notify-send")
        with patch.object(cli, "datetime") as clock, \
                patch.object(cli, "collect", return_value=(["public"], [], {})), \
                patch.object(quota, "collect_usage_snapshot", return_value=after), \
                patch.object(cli.state, "read", side_effect=lambda root, name="state.json": files.get(name, {})), \
                patch.object(cli.state, "write", side_effect=lambda root, name, val: files.update({name: val})), \
                patch.object(cli.state, "reviewed", return_value=set()), \
                patch.object(cli.live, "quota_lock", return_value=contextlib.nullcontext()), \
                patch.dict(os.environ, {"AI_RESET_SENTINEL_WEBHOOK_URL": ""}), \
                patch.object(notifier, "play_sound", return_value=True) as play:
            # run_check reads the clock at the start and again for the quota step.
            clock.now.side_effect = [NOW, NOW, NOW + timedelta(minutes=15), NOW + timedelta(minutes=15)]
            for _ in range(2):
                self.assertEqual(cli.run_check(args, [], object()), 0)
            play.assert_called_once_with("reset")
        self.run.assert_called_once()
        self.assertIn("→ 0 %", self.run.call_args.args[0][-1])
        event, = files["quota_history.json"]["events"]
        self.assertFalse(event["corroborated"])
        alert, = files["latest_alerts.json"]["alerts"]
        self.assertEqual(alert["quota_changes"], event["changes"])
        self.assertEqual([c["anomaly_kind"] for c in event["changes"]], ["early_reset", "coupled_wipe"])

    def test_check_only_sounds_for_critical_desktop(self):
        for flags, expected in [([], True), (["--no-sound"], False), (["--notify", "stdout"], False),
                                (["--notify", "none"], False), (["--dry-run"], None),
                                (["--fixtures-dir", ".pre-d1/absent"], None)]:
            with self.subTest(flags=flags), patch.object(cli, "collect") as collect, \
                    patch.object(quota, "collect_usage_snapshot", return_value=None), \
                    patch.object(notifier, "notify", return_value=True) as send, \
                    contextlib.redirect_stdout(io.StringIO()):
                def rows(args, sources, seen, now, closed):
                    item = dict(source="public", provider="codex", published_at=iso(now), title="Aviso", url="")
                    return ["public"], [], {
                        "a": dict(item, key="a", text="quota reset", phase="complete"),
                        "b": dict(item, key="b", text="free credits"),
                    }
                collect.side_effect = rows
                self.assertEqual(cli.run_check(cli.arguments(["check", *flags]), [], None), 0)
                if expected is None:
                    send.assert_not_called()
                else:
                    self.assertEqual([c.kwargs["sound"] for c in send.call_args_list], [expected, False])


if __name__ == "__main__":
    unittest.main()
