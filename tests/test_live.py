"""Vigilante en tiempo real: datos sintéticos, relojes inyectados, sin red ni escritorio."""
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from _ruta import CAND, TMP

from ai_reset_sentinel import cli, live, local_quota, notifier, state  # noqa: E402

NOW = datetime(2026, 12, 29, 18, 0, tzinfo=UTC)


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def at(seconds=0):
    return NOW + timedelta(seconds=seconds)


def account(number, used, reset, checked, *, provider="codex", weekly=None, source="test"):
    windows = [{"id": "secondary", "kind": "weekly", "label": "Weekly",
                "used_percent": float(used), "resets_at": iso(reset) if reset else None}]
    if weekly is not None:
        windows.insert(0, {"id": "primary", "kind": "session", "label": "Session",
                           "used_percent": float(weekly), "resets_at": iso(at(3600 * 3))})
    return {"provider": provider, "account_id": f"{provider}-{number}",
            "account_label": f"{provider.title()} · Cuenta {number}", "source": source,
            "checked_at": iso(checked), "windows": windows}


def line(used, reset, stamp, *, limit_id="codex", extra=""):
    primary = secondary = None
    if used is not None:
        primary = {"used_percent": used, "window_minutes": 300,
                   "resets_at": (stamp + timedelta(hours=4)).timestamp()}
        secondary = {"used_percent": used, "window_minutes": 10080, "resets_at": reset.timestamp()}
    return json.dumps({
        "timestamp": iso(stamp), "type": "event_msg", "extra": extra,
        "payload": {"type": "token_count", "rate_limits": {
            "limit_id": limit_id, "primary": primary, "secondary": secondary}},
    }) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TMP)
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.state_dir = self.base / "state"
        self.root = state.directory(self.state_dir)
        self.addCleanup(os.close, self.root)
        self.home = self.base / "codex"
        self.caches = self.base / "caches"
        self.caches.mkdir()
        self.sent = []

        def message(events, now, tz="America/Santiago"):
            return "aviso", " ".join(sorted({c["account_id"] for e in events for c in e["changes"]}))

        def desktop(title, body, *, critical=True, replace_id=None, sound=False):
            self.sent.append((body, replace_id, sound))
            return replace_id or 41

        for name, double in (("round_message", message), ("notify_desktop", desktop)):
            patcher = patch.object(notifier, name, double, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        env = patch.dict(os.environ, {"AI_RESET_SENTINEL_WEBHOOK_URL": ""})
        env.start()
        self.addCleanup(env.stop)

    def step(self, seconds, *accounts):
        return live.quota_step(self.root, {"accounts": list(accounts)}, at(seconds))

    def deliver(self, seconds, **options):
        return live.deliver(self.root, at(seconds), **options)

    def history(self):
        return state.read(self.root, "quota_history.json")

    def used(self, key="codex|codex-1|secondary"):
        return self.history()["latest"][key]["used_percent"]

    def rollout(self, day=NOW, name="rollout-a.jsonl"):
        folder = self.home / "sessions" / day.strftime("%Y/%m/%d")
        folder.mkdir(parents=True, exist_ok=True)
        return folder / name

    def append(self, path, text, when=NOW):
        with path.open("a") as stream:
            stream.write(text)
        os.utime(path, (when.timestamp(), when.timestamp()))


class DetectionTests(Base):
    old, new = at(86400 * 2), at(86400 * 7)

    def test_three_accounts_in_two_minutes_and_late_reading(self):
        self.step(0, *(account(n, 76, self.old, at(0)) for n in (1, 2, 3)))
        first, = self.step(10, account(1, 0, self.new, at(8)))
        self.deliver(10)
        self.assertEqual((first["latency_seconds"], first["first_seen_at"]), (2, iso(at(8))))
        # 51 s later an older cycle reading arrives: ignored, and no second notice afterwards.
        self.assertEqual(self.step(61, account(1, 76, self.old, at(59))), [])
        self.assertEqual(self.used(), 0)
        for seconds, number in ((70, 2), (120, 3)):
            event, = self.step(seconds, account(number, 0, self.new, at(seconds - 1)))
            self.assertEqual(event["round_id"], first["round_id"])
            self.deliver(seconds)
        self.assertEqual(self.step(130, account(1, 0, self.new, at(129))), [])
        self.deliver(130)
        self.assertEqual([(popup, sound) for _, popup, sound in self.sent],
                         [(None, True), (41, False), (41, False)])
        self.assertEqual(self.sent[-1][0], "codex-1 codex-2 codex-3")
        self.assertEqual({e["delivery"]["state"] for e in self.history()["events"]}, {"done"})

    def test_stale_replay_without_reset_time_does_not_repeat(self):
        self.step(0, account(1, 76, self.old, at(0)))
        self.assertEqual(len(self.step(10, account(1, 0, None, at(9)))), 1)
        self.step(20, account(1, 76, self.old, at(19)))
        self.assertEqual(self.step(30, account(1, 0, None, at(29))), [])

    def test_reset_is_compared_when_another_writer_saved_moments_later(self):
        # watch saved at 20 s a reading taken at -1 s; check, whose clock said 0 s, sees the reset.
        self.step(20, account(1, 76, self.old, at(-1)))
        self.assertEqual(len(self.step(0, account(1, 0, self.new, at(25)))), 1)

    def test_history_with_wrong_shapes_does_not_stop_the_watcher(self):
        damaged = [{"latest": []}, {"latest": "x", "events": "y"}, {"latest": {"a": 1}, "events": [None]},
                   {"events": [{"changes": [None]}, {"changes": 3}], "samples": 7, "telemetry": []}]
        for index, content in enumerate(damaged):
            with self.subTest(content=content):
                state.write(self.root, "quota_history.json", content)
                base = index * 100
                self.assertEqual(self.step(base, account(1, 60, self.old, at(base))), [])
                self.assertEqual(len(self.step(base + 10, account(1, 0, self.new, at(base + 9)))), 1)
                self.assertEqual(self.deliver(base + 10), (0, 0))

    def test_history_with_wrong_field_types_or_oversized_does_not_stop_the_watcher(self):
        entry = {"provider": "codex", "account_id": "codex-1", "window_id": "secondary",
                 "account_label": "Codex · Cuenta 1", "kind": "weekly", "used_percent": 5.0}
        pending = {"changes": [], "detected_at": iso(at(0)), "delivery": {"state": "pending"}}
        damaged = [{"latest": {"a": dict(entry, provider=[])}},
                   {"latest": {"a": dict(entry, window_id={})}},
                   {"latest": {"a": dict(entry, account_id=1), "b": dict(entry, account_id="codex-1")}},
                   {"events": [dict(pending, id=[1])]},
                   {"events": [dict(pending, id="e", round_id=[1])]},
                   {"pad": "x" * (state.LIMIT + 1)}]
        for index, content in enumerate(damaged):
            with self.subTest(case=index):
                (self.state_dir / "quota_history.json").write_text(json.dumps(content))
                base = index * 100
                self.assertEqual(self.step(base, account(1, 60, self.old, at(base))), [])
                self.assertEqual(len(self.step(base + 10, account(1, 0, self.new, at(base + 9)))), 1)
                self.assertEqual(self.deliver(base + 10), (0, 0))

    def test_deeply_nested_history_starts_a_new_baseline(self):
        (self.state_dir / "quota_history.json").write_text("[" * 200000)
        (self.state_dir / "quota_history.json").chmod(0o600)
        self.assertEqual(self.step(0, account(1, 60, self.old, at(0))), [])
        self.assertEqual(self.used(), 60)

    def test_history_stays_under_its_limit_with_many_windows(self):
        with patch.object(live, "HISTORY_BYTES", 60_000):
            for turn in range(12):
                self.step(turn * 400, *(account(n, 10 + turn, self.old, at(turn * 400)) for n in range(1, 61)))
            self.assertLessEqual((self.state_dir / "quota_history.json").stat().st_size, 60_000)
        self.assertEqual(len(self.history()["latest"]), 60)

    def test_windows_unseen_for_long_are_forgotten(self):
        self.step(0, account(1, 10, self.old, at(0)), account(2, 10, self.old, at(0)))
        later = 86400 * 46
        self.step(later, account(1, 20, at(later + 86400), at(later)))
        self.assertEqual(list(self.history()["latest"]), ["codex|codex-1|secondary"])

    def test_older_reading_is_not_applied(self):
        self.step(100, account(1, 10, self.old, at(90)))
        self.step(110, account(1, 80, self.old, at(30)))
        self.assertEqual(self.used(), 10)

    def test_reverted_reset_is_accepted_without_notice(self):
        self.step(0, account(1, 76, self.old, at(0)))
        self.step(10, account(1, 0, self.new, at(9)))
        self.assertEqual(self.step(20, account(1, 76, self.old, at(19))), [])
        self.assertEqual(self.step(300, account(1, 76, self.old, at(299))), [])
        self.assertEqual(self.used(), 0)
        self.assertEqual(self.step(700, account(1, 76, self.old, at(699))), [])
        self.assertEqual(self.used(), 76)
        self.assertEqual(len(self.history()["events"]), 1)

    def test_floating_reset_time_at_zero_and_scheduled_expiry_are_silent(self):
        for seconds in (0, 600, 1200):
            self.assertEqual(self.step(seconds, account(1, 0, self.new + timedelta(seconds=seconds),
                                                        at(seconds))), [])
        self.step(1300, account(2, 90, at(1400), at(1300)))
        self.assertEqual(self.step(1500, account(2, 0, self.new, at(1500))), [])

    def test_first_start_and_new_account_set_the_baseline(self):
        self.assertEqual(self.step(0, account(1, 0, self.new, at(0))), [])
        self.assertEqual(self.step(5, account(2, 3, self.new, at(5))), [])

    def test_damaged_history_starts_a_new_baseline(self):
        (self.state_dir / "quota_history.json").write_text("{damaged")
        (self.state_dir / "quota_history.json").chmod(0o600)
        self.assertEqual(self.step(0, account(1, 50, self.old, at(0))), [])
        self.assertEqual(self.used(), 50)

    def test_canonicalize_keeps_existing_identifiers(self):
        latest = {"codex|codex-friend|week": {
            "provider": "codex", "account_id": "codex-friend", "account_label": "Codex · Cuenta 2",
            "window_id": "week", "window_label": "Semanal", "kind": "weekly"}}
        result, = local_quota.canonicalize([account(2, 5, self.new, NOW)], latest)
        self.assertEqual(result["account_id"], "codex-friend")
        self.assertEqual(result["windows"][0]["id"], "week")
        other, = local_quota.canonicalize([account(1, 5, self.new, NOW)], latest)
        self.assertEqual(other["account_id"], "codex-1")

    def test_native_lock_is_used_when_present(self):
        calls = []

        @contextlib.contextmanager
        def locked(root, timeout=5.0):
            calls.append(root)
            yield

        with patch.object(state, "quota_locked", locked, create=True):
            self.step(0, account(1, 5, self.new, NOW))
        self.assertEqual(calls, [self.root])


class DeliveryTests(Base):
    def event(self):
        self.step(0, account(1, 76, at(86400 * 2), at(0)))
        self.assertEqual(len(self.step(10, account(1, 0, at(86400 * 7), at(9)))), 1)

    def test_restart_between_claim_and_delivery(self):
        self.event()

        def dies(*args, **kwargs):
            raise KeyboardInterrupt

        with patch.object(notifier, "notify_desktop", dies, create=True), \
                self.assertRaises(KeyboardInterrupt):
            self.deliver(10)
        self.assertEqual(self.history()["events"][0]["delivery"]["state"], "claimed")
        self.deliver(40)
        self.assertEqual(self.sent, [])
        for seconds in (71, 200, 5000):
            self.deliver(seconds)
        self.assertEqual(len(self.sent), 1)

    def test_failed_notice_is_retried(self):
        self.event()
        with patch.object(notifier, "notify_desktop", lambda *a, **k: None, create=True):
            self.assertEqual(self.deliver(10), (1, 0))
        self.deliver(71)
        self.deliver(140)
        self.assertEqual(len(self.sent), 1)

    def test_concurrent_delivery_notifies_once(self):
        self.event()
        entered, release = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            self.sent.append(args)
            entered.set()
            release.wait(5)
            return 7

        with patch.object(notifier, "notify_desktop", slow, create=True):
            worker = threading.Thread(target=self.deliver, args=(10,))
            worker.start()
            self.assertTrue(entered.wait(5))
            self.deliver(11)
            release.set()
            worker.join(5)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.history()["events"][0]["delivery"]["popup_id"], 7)

    def test_silent_check_leaves_the_notice_pending(self):
        old, new = at(86400 * 2), at(86400 * 7)
        self.step(0, account(1, 60, old, at(0)))
        self.step(10, account(1, 0, new, at(9)))
        with patch.object(cli, "collect", return_value=(["public"], [], {})), \
                patch.object(cli, "datetime") as clock, \
                patch.object(cli.quota_bridge, "collect_usage_snapshot", return_value=None):
            clock.now.return_value = at(12)
            args = cli.arguments(["check", "--no-claude-cache", "--notify", "none"])
            self.assertEqual(cli.run_check(args, [], self.root), 0)
        self.assertEqual(self.history()["events"][0]["delivery"]["state"], "pending")
        self.assertEqual(self.deliver(14), (0, 0))
        self.assertEqual(len(self.sent), 1)

    def test_concurrent_steps_record_one_event(self):
        self.step(0, account(1, 76, at(86400 * 2), at(0)))
        results = []
        workers = [threading.Thread(target=lambda: results.extend(
            self.step(10, account(1, 0, at(86400 * 7), at(9))))) for _ in range(4)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(10)
        self.assertEqual((len(results), len(self.history()["events"])), (1, 1))

    def test_check_and_watch_notify_once(self):
        fixtures = self.base / "fixtures"
        fixtures.mkdir()
        watcher = live.Watcher(self.root, homes={1: self.home}, t3_cache_dir=self.caches,
                               clock=lambda: at(700))
        for seconds, used, reset in ((0, 76, at(86400 * 2)), (600, 0, at(86400 * 7))):
            (fixtures / "now.txt").write_text(iso(at(seconds)))
            (fixtures / "usage.json").write_text(json.dumps({"version": 1, "accounts": [{
                "id": "codex-1", "providerInstanceId": "codex", "label": "Codex · Cuenta 1",
                "windows": [{"id": "secondary", "kind": "weekly", "label": "Weekly",
                             "usedPercent": used, "resetsAt": iso(reset)}]}]}))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                cli.main(["check", "--fixtures-dir", str(fixtures), "--state-dir",
                          str(self.state_dir), "--notify", "stdout", "--no-community"])
        self.assertEqual(out.getvalue().count("codex-1"), 1)
        self.write_cache(0, at(86400 * 7), at(690))
        self.assertEqual(watcher.step(), [])
        self.assertEqual(self.sent, [])
        self.assertEqual(len(self.history()["events"]), 1)
        alerts = json.loads((self.state_dir / "latest_alerts.json").read_text())["alerts"]
        self.assertEqual([a["source"] for a in alerts], ["quota-monitor"])

    def test_check_delivers_with_the_clock_of_its_quota_step(self):
        """check reads the clock before the network; a claim made meanwhile is still in flight."""
        self.event()
        history = self.history()
        history["events"][0]["delivery"].update(state="claimed", claimed_at=iso(at(20)))
        state.write(self.root, "quota_history.json", history)
        clock = [at(15)]

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0]

        def network(*args, **kwargs):
            clock[0] = at(25)
            return ["source"], [], {}

        def offline(*args, **kwargs):
            raise OSError("sin red en las pruebas")

        with patch.object(cli, "datetime", Clock), patch.object(cli, "collect", network), \
                patch.object(cli.net, "fetch", offline), \
                patch.object(cli.quota_bridge, "collect_usage_snapshot", lambda *a, **k: None):
            cli.main(["check", "--state-dir", str(self.state_dir), "--no-claude-cache"])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.history()["events"][0]["delivery"]["claimed_at"], iso(at(20)))

    def write_cache(self, used, reset, checked, name="codex.json", driver="codex"):
        (self.caches / name).write_text(json.dumps({
            "driver": driver, "enabled": True, "usageLimits": {"checkedAt": iso(checked), "windows": [
                {"id": "secondary", "kind": "weekly", "label": "Weekly",
                 "usedPercent": used, "resetsAt": iso(reset)}]}}))


class LogTests(Base):
    reset = at(86400 * 3)

    def reader(self):
        return local_quota.CodexLogs({1: self.home})

    def values(self, accounts):
        return [a["windows"][-1]["used_percent"] for a in accounts]

    def test_first_poll_gives_only_the_newest_reading_of_the_newest_cycle(self):
        path = self.rollout()
        self.append(path, line(50, self.reset, at(-300)) + line(0, at(86400 * 7), at(-100))
                    + line(76, self.reset, at(-50)))
        self.assertEqual(self.values(self.reader().poll(at(0))), [0])

    def test_first_poll_never_replays_history_left_out_by_the_budget(self):
        newest = self.rollout(name="rollout-b.jsonl")
        older = self.rollout(name="rollout-a.jsonl")
        self.append(older, line(76, self.reset, at(-600)), at(-600))
        self.append(newest, line(0, at(86400 * 7), at(-5)))
        logs = self.reader()
        with patch.object(local_quota, "POLL_BUDGET", 10):
            self.assertEqual(self.values(logs.poll(at(0))), [0])
        for seconds in (2, 4, 20):
            self.assertEqual(logs.poll(at(seconds)), [])
        self.append(older, line(3, at(86400 * 7), at(21)), at(21))
        self.assertEqual(self.values(logs.poll(at(22))), [3])

    def test_incremental_partial_line_and_premium(self):
        path = self.rollout()
        self.append(path, line(10, self.reset, at(-60)))
        logs = self.reader()
        self.assertEqual(self.values(logs.poll(at(0))), [10])
        self.assertEqual(logs.poll(at(2)), [])
        text = line(20, self.reset, at(3))
        self.append(path, text[:40])
        self.assertEqual(logs.poll(at(4)), [])
        self.append(path, text[40:] + line(None, self.reset, at(5), limit_id="premium")
                    + line(99, self.reset, at(5), limit_id="premium")
                    + '{"token_count" "rate_limits" damaged\n')
        result, = logs.poll(at(6))
        self.assertEqual(self.values([result]), [20])
        self.assertEqual((result["account_id"], result["checked_at"]), ("codex-1", iso(at(3))))
        self.assertEqual([w["kind"] for w in result["windows"]], ["session", "weekly"])

    def test_seven_megabyte_line_is_skipped(self):
        path = self.rollout()
        self.append(path, line(10, self.reset, at(-60)))
        logs = self.reader()
        logs.poll(at(0))
        self.append(path, line(99, self.reset, at(1), extra="x" * (7 * 1024 * 1024))
                    + line(30, self.reset, at(2)))
        tracemalloc = __import__("tracemalloc")
        tracemalloc.start()
        values = self.values(logs.poll(at(3)))
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        self.assertEqual(values, [30])
        self.assertLess(peak, 2 * 1024 * 1024)

    def test_line_longer_than_the_poll_budget(self):
        path = self.rollout()
        path.touch()
        logs = self.reader()
        logs.poll(at(0))
        self.append(path, line(99, self.reset, at(1), extra="x" * (9 * 1024 * 1024))
                    + line(30, self.reset, at(2)))
        self.assertEqual(logs.poll(at(2)), [])
        self.assertEqual(self.values(logs.poll(at(4))), [30])

    def test_truncation_and_replacement(self):
        path = self.rollout()
        self.append(path, line(10, self.reset, at(-60)) * 3)
        logs = self.reader()
        logs.poll(at(0))
        path.write_text(line(15, self.reset, at(1)))
        self.assertEqual(self.values(logs.poll(at(2))), [15])
        other = path.with_suffix(".tmp")
        other.write_text(line(17, self.reset, at(3)) * 4)
        other.replace(path)
        self.assertIn(17, self.values(logs.poll(at(4))))

    def test_new_file_after_midnight_and_resumed_old_session(self):
        midnight = datetime(2026, 12, 30, 0, 0, tzinfo=UTC)
        old = self.rollout(NOW - timedelta(days=9), "rollout-old.jsonl")
        self.append(old, line(1, self.reset, at(-86400 * 9)), NOW - timedelta(days=9))
        self.append(self.rollout(), line(10, self.reset, at(-60)))
        logs = self.reader()
        logs.poll(midnight - timedelta(seconds=4))
        new = self.rollout(midnight, "rollout-new.jsonl")
        self.append(new, line(22, self.reset, midnight), midnight)
        self.assertEqual(self.values(logs.poll(midnight + timedelta(seconds=2))), [22])
        # A session from days ago is found by the periodic walk, within 10 s.
        self.append(old, line(33, self.reset, midnight + timedelta(seconds=3)), midnight)
        self.assertEqual(self.values(logs.poll(midnight + timedelta(seconds=10))), [33])

    def test_new_session_is_read_once_the_file_limit_is_reached(self):
        old = NOW - timedelta(days=30)
        for n in range(3):
            self.append(self.rollout(old, f"rollout-old{n}.jsonl"), line(5, self.reset, old), old)
        with patch.object(local_quota, "MAX_FILES", 3):
            logs = self.reader()
            self.assertEqual(logs.poll(at(0)), [])
            self.append(self.rollout(), line(40, self.reset, at(1)), at(1))
            self.assertEqual(self.values(logs.poll(at(2))), [40])
            self.assertEqual(len(logs._logs), 3)

    def test_symlinks_are_not_followed(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "rollout-x.jsonl").write_text(line(5, self.reset, at(0)))
        folder = self.rollout().parent
        (folder / "rollout-link.jsonl").symlink_to(outside / "rollout-x.jsonl")
        (folder.parent / "30").symlink_to(outside)
        self.assertEqual(self.reader().poll(at(0)), [])
        other = self.base / "other"
        other.mkdir()
        (other / "sessions").symlink_to(self.home / "sessions")
        logs = local_quota.CodexLogs({2: other})
        self.assertEqual((logs.poll(at(0)), logs.errors), ([], 1))

    def test_t3_caches_skip_damaged_linked_and_disabled_files(self):
        good = {"driver": "codex", "usageLimits": {"checkedAt": iso(NOW), "windows": [
            {"id": "primary", "kind": "session", "usedPercent": 4, "resetsAt": None}]}}
        (self.caches / "codex-2.json").write_text(json.dumps(good))
        (self.caches / "codex.json").write_text("{damaged")
        (self.caches / "antigravity.json").write_text(json.dumps(dict(good, driver="antigravity",
                                                                      enabled=False)))
        (self.base / "target.json").write_text(json.dumps(dict(good, driver="claudeAgent")))
        (self.caches / "claudeAgent.json").symlink_to(self.base / "target.json")
        rows = local_quota.read_t3_caches(self.caches)
        self.assertEqual([(r["account_id"], r["checked_at"]) for r in rows], [("codex-2", iso(NOW))])


class WatcherTests(Base):
    reset = at(86400 * 2)

    def test_log_reset_notifies_publishes_and_survives_broken_sources(self):
        now = [at(0)]
        path = self.rollout()
        self.append(path, line(76, self.reset, at(-5)))
        published = []

        def publish(moment):
            published.append(moment)
            return cli.publish_quota(self.state_dir, moment)

        watcher = live.Watcher(self.root, homes={1: self.home, 2: self.base / "missing"},
                               t3_cache_dir=self.caches, clock=lambda: now[0], publish=publish)
        with patch.object(local_quota, "read_t3_caches", side_effect=RuntimeError("boom")), \
                contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(watcher.step(), [])
            now[0] = at(4)
            self.append(path, line(0, at(86400 * 7), at(3)))
            with state.locked(self.state_dir):  # a running check holds the panel lock
                event, = watcher.step()
            self.assertFalse((self.state_dir / "latest_alerts.json").exists())
            now[0] = at(6)
            watcher.step()
        self.assertEqual(errors.getvalue().count("RuntimeError"), 1)
        self.assertEqual((event["latency_seconds"], len(self.sent), len(published)), (1, 1, 2))
        alert, = json.loads((self.state_dir / "latest_alerts.json").read_text())["alerts"]
        self.assertEqual(alert["categoria"], "reinicio_cuota_detectado")
        self.assertIn("Codex · Cuenta 1", (self.state_dir / "dashboard.html").read_text())

    def test_routine_growth_is_saved_every_half_minute_but_a_reset_at_once(self):
        clock = [at(0)]
        watcher = live.Watcher(self.root, homes={1: self.home}, t3_cache_dir=self.caches,
                               clock=lambda: clock[0])
        path, old, new = self.rollout(), at(86400 * 2), at(86400 * 7)
        self.append(path, line(50, old, at(0)))
        watcher.step()
        with patch.object(live, "quota_step", wraps=live.quota_step) as write:
            for second in range(2, 28, 2):
                clock[0] = at(second)
                self.append(path, line(50 + second / 2, old, at(second)), at(second))
                self.assertEqual(watcher.step(), [])
            write.assert_not_called()
            clock[0] = at(28)
            self.append(path, line(0, new, at(28)), at(28))
            event, = watcher.step()
            write.assert_called_once()
        # The drop is measured from the last reading, not from the last one saved.
        self.assertEqual({c["prev_used"] for c in event["changes"]}, {63.0})
        self.assertEqual(event["latency_seconds"], 0)

    def test_busy_history_lock_keeps_the_reading(self):
        path = self.rollout()
        self.append(path, line(10, self.reset, at(-5)))
        watcher = live.Watcher(self.root, homes={1: self.home}, t3_cache_dir=self.caches,
                               clock=lambda: at(0))
        with patch.object(live, "quota_step", side_effect=BlockingIOError):
            watcher.step()
        watcher.step()
        self.assertEqual(self.used(), 10)

    def test_usage_follows_health_and_refreshes_once_per_round(self):
        now, calls = [at(0)], []
        data = {"age": 1.0, "used": 76, "reset": self.reset}

        def fetch(url, **options):
            self.assertTrue(options["local"])
            calls.append(url.split("47891")[1])
            if url.endswith("/health"):
                return json.dumps({"providers": {"codex": {"cacheAgeSeconds": data["age"]}}}).encode()
            return json.dumps({"version": 1, "accounts": [{
                "id": "codex-a", "providerInstanceId": "codex", "label": "Codex · Cuenta 1",
                "windows": [{"id": "secondary", "kind": "weekly", "usedPercent": data["used"],
                             "resetsAt": iso(data["reset"])}]}]}).encode()

        watcher = live.Watcher(self.root, homes={1: self.home}, t3_cache_dir=self.caches,
                               usage_url="http://127.0.0.1:47891/usage", clock=lambda: now[0],
                               fetch=fetch)
        with contextlib.redirect_stderr(io.StringIO()):  # no Codex profile here
            watcher.step()
            now[0], data["age"] = at(2), 3.0
            watcher.step()
            self.assertEqual(calls.count("/usage"), 1)
            now[0], data["age"] = at(30), 1.0
            data.update(used=0, reset=at(86400 * 7))
            self.assertEqual(len(watcher.step()), 1)
            now[0], data["age"] = at(32), 3.0
            watcher.step()
        self.assertEqual((calls.count("/usage"), calls.count("/usage?refresh=1")), (2, 1))

    def test_usage_without_health_is_polled_every_five_minutes(self):
        now, calls = [at(0)], []

        def fetch(url, **options):
            calls.append(url)
            if url.endswith("/health"):
                raise OSError("down")
            return b'{"version": 1, "accounts": []}'

        watcher = live.Watcher(self.root, homes={}, t3_cache_dir=self.caches,
                               usage_url="http://127.0.0.1:47891/usage", clock=lambda: now[0],
                               fetch=fetch)
        for seconds in (0, 2, 200, 301):
            now[0] = at(seconds)
            watcher.step()
        self.assertEqual(sum(url.endswith("/usage") for url in calls), 2)

    def test_watch_stops_cleanly_on_signals(self):
        env = dict(os.environ, PYTHONPATH=str(CAND), HOME=str(self.base), CODEX_HOME=str(self.home),
                   PYTHONDONTWRITEBYTECODE="1")
        for number in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(number=number):
                process = subprocess.Popen(
                    [sys.executable, "-B", "-m", "ai_reset_sentinel", "watch", "--notify", "none",
                     "--state-dir", str(self.state_dir), "--t3-cache-dir", str(self.caches),
                     "--interval", "30"],
                    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                time.sleep(1)
                process.send_signal(number)
                _, errors = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, errors)
                self.assertNotIn(b"Traceback", errors)

    def test_watch_once_and_argument_validation(self):
        args = ["watch", "--once", "--notify", "none", "--state-dir", str(self.state_dir),
                "--t3-cache-dir", str(self.caches), "--codex-home", f"3={self.home}"]
        self.append(self.rollout(), line(10, self.reset, datetime.now(UTC)), datetime.now(UTC))
        self.assertEqual(cli.main(args), 0)
        self.assertIn("codex|codex-3|secondary", self.history()["latest"])
        for bad in (["--codex-home", "x=/a"], ["--interval", "0"], ["--usage-url", "http://example.org"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cli.arguments(["watch", *bad])


if __name__ == "__main__":
    unittest.main()
