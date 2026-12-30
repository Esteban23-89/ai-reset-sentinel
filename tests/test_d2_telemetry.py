"""Offline regression tests using synthetic bridge records only."""

import json
import unittest
from copy import deepcopy
from datetime import UTC, datetime, timedelta

from unittest.mock import patch

import _ruta  # noqa: F401
from ai_reset_sentinel import quota_bridge, state
from ai_reset_sentinel.telemetry import (
    compute_utilization_report, render_utilization_html, render_utilization_text, update_cycles,
)

NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)
RESET = NOW + timedelta(days=7)
KEY = "codex|a|weekly"


def iso(time):
    return time.isoformat().replace("+00:00", "Z")


def account(used, reset=RESET, kind="weekly", provider="codex", aid="a", label="Cuenta A"):
    return {
        "provider": provider, "account_id": aid, "account_label": label,
        "windows": [{"id": kind, "label": "Semana" if kind == "weekly" else "Sesión",
                     "kind": kind, "used_percent": used,
                     "resets_at": iso(reset) if isinstance(reset, datetime) else reset}],
    }


def snapshot(*accounts):
    return {"accounts": list(accounts)}


def report_for(*accounts):
    telemetry = update_cycles(None, snapshot(*accounts), NOW)
    return compute_utilization_report({"telemetry": telemetry}, NOW)


class Cycles(unittest.TestCase):
    def test_weekly_and_new_peak(self):
        for peak, unused, full in [(100, 0, True), (38, 62, False), (98, 2, True),
                                   (97.99, 2.01, False)]:
            with self.subTest(peak=peak):
                first = update_cycles({}, snapshot(account(peak)), NOW)
                second = update_cycles(first, snapshot(account(peak - 1)), NOW + timedelta(hours=1))
                old = deepcopy(second)
                result = update_cycles(second, snapshot(account(4, RESET + timedelta(days=7))), RESET)
                self.assertEqual(second, old)
                self.assertEqual(second["active_cycles"][KEY]["samples_count"], 2)
                closed, = result["completed_cycles"]
                self.assertEqual(closed["close_reason"], "scheduled_rollover")
                self.assertEqual(closed["started_at"], iso(NOW))
                self.assertEqual(closed["ended_at"], iso(RESET))
                self.assertEqual(closed["cycle_reset_at"], iso(RESET))
                self.assertEqual(closed["peak_used_percent"], peak)
                self.assertEqual(closed["unused_percent"], unused)
                self.assertIs(closed["reached_full"], full)
                new = result["active_cycles"][KEY]
                self.assertEqual((new["peak_used_percent"], new["samples_count"]), (4, 1))
                self.assertEqual(new["started_at"], iso(RESET))

    def test_session_rollover_without_drop(self):
        end = NOW + timedelta(hours=5)
        prev = update_cycles(None, snapshot(account(60, end, "session")), NOW)
        data = update_cycles(prev, snapshot(account(61, end + timedelta(hours=5), "session")), end)
        cycle, = data["completed_cycles"]
        self.assertEqual((cycle["kind"], cycle["unused_percent"]), ("session", 40))
        self.assertEqual(cycle["close_reason"], "scheduled_rollover")

    def test_delta_threshold_and_expired_drop(self):
        prev = update_cycles(None, snapshot(account(42)), NOW)
        for seconds, count in [(600, 0), (601, 1), (-601, 0)]:
            current = snapshot(account(42, RESET + timedelta(seconds=seconds)))
            data = update_cycles(prev, current, NOW + timedelta(minutes=1))
            self.assertEqual(len(data["completed_cycles"]), count)
        data = update_cycles(prev, snapshot(account(41.99)), RESET)
        self.assertEqual(data["completed_cycles"][0]["close_reason"], "scheduled_rollover")

    def test_early_reset_threshold_uses_consecutive_observations(self):
        prev = update_cycles(None, snapshot(account(40)), NOW)
        for minute, used, count in [(1, 35.01, 0), (2, 34.01, 0), (3, 29.01, 1)]:
            prev = update_cycles(prev, snapshot(account(used)), NOW + timedelta(minutes=minute))
            self.assertEqual(len(prev["completed_cycles"]), count)
        closed, = prev["completed_cycles"]
        self.assertEqual(closed["close_reason"], "early_reset")
        self.assertEqual(closed["peak_used_percent"], 40)
        self.assertEqual(prev["active_cycles"][KEY]["peak_used_percent"], 29.01)

    def test_bridge_events_are_per_slot(self):
        before = snapshot(account(4), account(55, aid="b"))
        after = snapshot(account(1), account(56, aid="b"))
        previous = update_cycles({}, before, NOW)
        latest = quota_bridge.update_quota_history({}, before, NOW)["latest"]
        stamp = NOW + timedelta(minutes=15)
        detected = quota_bridge.detect_quota_resets(latest, after, stamp)
        changes = detected["codex"]
        for events in (detected, changes, [{"provider": "codex", "changes": changes}], {KEY}, [KEY]):
            result = update_cycles(previous, after, stamp, events)
            closed, = result["completed_cycles"]
            self.assertEqual((closed["account_id"], closed["close_reason"]), ("a", "early_reset"))
            self.assertEqual(result["active_cycles"]["codex|b|weekly"]["samples_count"], 2)
            self.assertEqual(result, update_cycles(result, after, stamp, events))

    def test_preserve_partial_and_out_of_order_samples(self):
        base = update_cycles(None, snapshot(account(51)), NOW)
        for now in (NOW - timedelta(minutes=1), NOW, "bad"):
            self.assertEqual(update_cycles(base, snapshot(account(0)), now), base)
        self.assertEqual(update_cycles(base, None, RESET), base)
        result = update_cycles(base, snapshot(account(51, None)), NOW + timedelta(hours=1))
        self.assertEqual(result["active_cycles"][KEY]["resets_at"], iso(RESET))

    def test_rolling_bound_preserves_latest_120(self):
        data = None
        for i in range(126):
            now = NOW + timedelta(days=7 * i)
            data = update_cycles(data, snapshot(account(i % 100, now + timedelta(days=7))), now)
        closed = data["completed_cycles"]
        self.assertEqual(len(closed), 120)
        self.assertEqual(closed[0]["peak_used_percent"], 5)
        self.assertEqual(closed[-1]["peak_used_percent"], 24)
        summary, = compute_utilization_report({"telemetry": data}, now)["summary"]
        self.assertEqual(summary["cycles_count"], 120)
        self.assertEqual(summary["last_cycle"], closed[-1])


class Reports(unittest.TestCase):
    def test_bridge_legacy_fallback_and_sort(self):
        raw = {"version": 1, "accounts": [
            {"id": name, "windows": [{"id": "5h", "usedPercent": 18,
                                      "resetsAt": iso(NOW + timedelta(hours=2))}]}
            for name in ("anthropic", "openai", "gemini")]}
        snap = quota_bridge.parse_usage_snapshot(json.dumps(raw))
        history = quota_bridge.update_quota_history({}, snap, NOW)
        actual = compute_utilization_report(history, "2026-12-29T09:00:00-03:00")
        self.assertEqual(actual["generated_at"], iso(NOW))
        self.assertEqual([r["provider"] for r in actual["active"]], ["antigravity", "codex", "claude"])
        self.assertEqual(actual["summary"], [])
        first = actual["active"][0]
        self.assertEqual(first["hours_left"], 2)
        self.assertEqual(first["elapsed_cycle_percent"], 60)
        self.assertEqual(first["peak_used_percent"], 18)
        self.assertEqual(first["free_percent"], 82)

    def test_status_boundaries(self):
        for used, hours, kind, code, label in [
            (98, 23, "weekly", "full", "Aprovechado al 100 %"),
            (60, 23, "weekly", "waste_risk", "Riesgo de desperdicio"),
            (75, 24, "weekly", "waste_risk", "Riesgo de desperdicio"),
            (50, 48, "weekly", "waste_risk", "Riesgo de desperdicio"),
            (12, 84, "weekly", "underused", "A ritmo bajo"),
            (30, 84, "weekly", "on_track", "Buen ritmo"),
            (0, 1, "session", "on_track", "Buen ritmo"),
            (100, 1, "session", "full", "Aprovechado al 100 %"),
        ]:
            with self.subTest(used=used, hours=hours, kind=kind):
                row, = report_for(account(used, NOW + timedelta(hours=hours), kind))["active"]
                self.assertEqual((row["status_code"], row["status_label"]), (code, label))

    def test_cycle_times_and_subminute_deadline(self):
        for seconds, expected, code in [(0, 100, "waste_risk"), (1, 100, "waste_risk"),
                                        (362880, 40, "underused"), (362881, 40, "on_track"),
                                        (700000, 0, "on_track")]:
            report = report_for(account(19, NOW + timedelta(seconds=seconds)))
            row, = report["active"]
            self.assertEqual(row["elapsed_cycle_percent"], expected)
            self.assertEqual(row["status_code"], code)
            if seconds == 1:
                self.assertIn("1 min", report["recommendations"][0])
            if not seconds:
                self.assertEqual(report["recommendations"], [])

    def test_dashboard_embedding_with_closed_cycles(self):
        data = update_cycles(None, snapshot(account(38)), NOW)
        data = update_cycles(data, snapshot(account(0, RESET + timedelta(days=7))), RESET)
        history = {"telemetry": data}
        report = compute_utilization_report(history, RESET)
        fragment = render_utilization_html(report)
        with patch.object(state, "_render_quota_history", return_value=fragment):
            page = state.dashboard({"alerts": [], "generated_at": iso(RESET)}, {}, history)
        self.assertIn(fragment, page)
        self.assertIn("style-src 'unsafe-inline'", page)
        for view in (page, render_utilization_text(report)):
            self.assertIn("62 %", view)
            self.assertIn("38 %", view)
            self.assertIn("máximo observado", view)
        self.assertLess(len(page.encode()), state.LIMIT)

    def test_recommendations_priority_and_limit(self):
        report = report_for(*(account(used, NOW + timedelta(hours=h), kind, aid=name, label=name)
                              for name, used, h, kind in [
                                  ("Tardía", 0, 14, "weekly"), ("Segunda", 60, 10, "weekly"),
                                  ("Primera", 20, 10, "weekly"), ("Llenísima", 99, 1, "weekly"),
                                  ("Bloque", 0, 1, "session"), ("Vencida", 0, -1, "weekly"),
                                  ("Lejana", 10, 72, "weekly")]))
        tips = report["recommendations"]
        self.assertEqual(len(tips), 4)
        for tip, name in zip(tips, ("Primera", "Segunda", "Tardía", "Lejana")):
            self.assertIn(name, tip)
        self.assertIn("80 %", tips[0])

    def test_summary_grouped_by_kind_and_provider(self):
        prev = update_cycles(None, snapshot(account(100), account(38, aid="b"),
                                            account(75, RESET, "session"),
                                            account(40, provider="claude")), NOW)
        data = update_cycles(prev, snapshot(account(0), account(0, aid="b"),
                                            account(0, RESET, "session"),
                                            account(0, provider="claude")), RESET)
        data["completed_cycles"][0]["unused_percent"] = 100
        weekly, session, claude = compute_utilization_report({"telemetry": data}, RESET)["summary"]
        self.assertEqual((weekly["cycles_count"], weekly["avg_used_percent"],
                          weekly["avg_unused_percent"]), (2, 69, 31))
        self.assertEqual((weekly["full_cycles_count"], weekly["waste_cycles_count"]), (1, 1))
        self.assertEqual((session["kind"], session["waste_cycles_count"]), ("session", 1))
        self.assertEqual(claude["provider"], "claude")

    def test_missing_or_invalid_deadline_is_unknown(self):
        for reset in (None, "today", "2026-01-01", [], {}, "0001-01-01T00:00:00+12:00"):
            report = report_for(account(8, reset))
            row, = report["active"]
            self.assertIsNone(row["hours_left"])
            self.assertIsNone(row["elapsed_cycle_percent"])
            self.assertEqual(report["recommendations"], [])

    def test_malformed_entries_and_unsupported_windows(self):
        bad = [True, None, [], {}, -1, 101, "4", float("nan"), float("inf"), 10**400]
        snap = snapshot(None, {}, {"windows": [None]}, account(5, kind="monthly"),
                        account(5, provider="unknown"), account(5, aid="a|b"),
                        *(account(value) for value in bad))
        for value in bad:
            prev = {"active_cycles": {KEY: value}, "completed_cycles": [value, {"kind": []}]}
            data = update_cycles(prev, snap, NOW, [value, {"changes": [value]}])
            self.assertEqual(data, {"active_cycles": {}, "completed_cycles": []})
            history = {"telemetry": prev, "latest": value}
            report = compute_utilization_report(history, NOW)
            self.assertEqual(report["active"], [])
            self.assertEqual(report["summary"], [])
            json.dumps(report, allow_nan=False)
            for renderer in (render_utilization_text, render_utilization_html):
                self.assertIn("Sin datos", renderer(value))
                self.assertIn("Sin datos", renderer({"active": [value], "summary": [value]}))

    def test_html_and_text(self):
        attack = '<script>alert("x")</script>&'
        acc = account(60, NOW + timedelta(hours=20), label=attack)
        acc["windows"][0]["label"] = attack + "\x1b[31m\n\ud800"
        report = report_for(acc, account(1, NOW + timedelta(hours=84), aid="b"),
                            account(99, kind="session"))
        html = render_utilization_html(report)
        text = render_utilization_text(report)
        for title in ("Semanal", "5 h", "Ciclos cerrados", "Recomendaciones", "40 %"):
            self.assertIn(title, html)
            self.assertIn(title, text)
        for badge in ("badge-critica", "badge-alta", "badge-reviewed"):
            self.assertIn(badge, html)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("<script>", html)
        self.assertGreaterEqual(html.count("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp;"), 3)
        html.encode("utf-8")
        report["active"][0]["status_code"] = '"><script>'
        report["summary"] = [{"provider": attack, "cycles_count": attack}]
        report["recommendations"] = [attack]
        self.assertNotIn("<script>", render_utilization_html(report))


if __name__ == "__main__":
    unittest.main()
