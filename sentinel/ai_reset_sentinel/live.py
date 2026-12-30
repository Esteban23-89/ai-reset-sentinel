"""Near real time quota watcher: the single writer of the quota history.

``quota_step`` records readings and detects resets, ``deliver`` notifies each event
once, and ``Watcher`` repeats both every couple of seconds.
"""
import json
import os
import select
import signal
import sys
import time
from datetime import UTC, datetime, timedelta

from . import local_quota, net, notifier, quota_bridge, state
from .parsers import instant, iso

STALE_SLACK = timedelta(minutes=10)
STALE_ACCEPT = timedelta(minutes=10)
REPEAT_WINDOW = timedelta(minutes=60)
ROUND_WINDOW = timedelta(minutes=10)
CLAIM_TIMEOUT = 60
DELIVERY_MAX_AGE = 86400
REFRESH_SAME = timedelta(hours=1)
USAGE_FALLBACK_SECONDS = 300
RETRY_SECONDS = 15
FLUSH_SECONDS = 30
FORGET_AFTER = timedelta(days=45)
HISTORY_BYTES = 1_000_000


def quota_lock(root, timeout=5.0):
    return state.quota_locked(root, timeout)


def load_history(root):
    try:
        data = state.read(root, "quota_history.json")
    except (ValueError, RecursionError):
        data = {}  # damaged or oversized content: start a new baseline, without notices
    if not isinstance(data, dict):
        return {}
    latest, events, samples = (data.get(k) for k in ("latest", "events", "samples"))
    data["latest"] = ({k: v for k, v in latest.items() if isinstance(v, dict)
                       and all(isinstance(v.get(f), str) for f in ("provider", "account_id", "window_id"))}
                      if isinstance(latest, dict) else {})
    data["events"] = ([e for e in events if isinstance(e, dict) and isinstance(e.get("id"), str)
                       and isinstance(e.get("round_id") or "", str)
                       and isinstance(e.get("changes") or [], list)
                       and all(isinstance(c, dict) for c in e.get("changes") or [])]
                      if isinstance(events, list) else [])
    data["samples"] = [s for s in samples if isinstance(s, dict)] if isinstance(samples, list) else []
    if not isinstance(data.get("telemetry") or {}, dict):
        del data["telemetry"]
    return data


def _save(root, history, now):
    """Write the history, dropping windows long gone and old samples before the size limit."""
    history["latest"] = {k: v for k, v in history["latest"].items()
                         if now - (_when(v.get("observed_at")) or now) <= FORGET_AFTER}
    while (len(history["samples"]) > 1
           and len(json.dumps(history, ensure_ascii=False).encode()) > HISTORY_BYTES):
        history["samples"] = history["samples"][len(history["samples"]) // 2:]
    state.write(root, "quota_history.json", history)


def _when(value):
    try:
        return instant(value) if value else None
    except (TypeError, ValueError, OverflowError):
        return None


def _went_back(previous, window, now):
    """A reading from an older cycle than the accepted one, which has not expired."""
    accepted, incoming = _when(previous.get("resets_at")), _when(window.get("resets_at"))
    if not accepted or not incoming or accepted <= now or accepted - incoming <= STALE_SLACK:
        return False
    # At 0 % the reset time floats; with nothing spent there is nothing to protect.
    used = previous.get("used_percent")
    return not (type(used) in (int, float) and used <= 0 and window.get("used_percent", 100) <= 1)


def _repeated(change, events, now):
    """True when this account already got a notice for the same wiped cycle."""
    for event in reversed(events):
        at = _when(event.get("observed_at"))
        if not at or now - at >= REPEAT_WINDOW:
            continue
        for old in event.get("changes") or []:
            if old.get("slot_key") != change["slot_key"]:
                continue
            a, b = _when(old.get("prev_resets_at")), _when(change.get("prev_resets_at"))
            if a == b or (a and b and abs(a - b) <= STALE_SLACK):
                return True
    return False


def _round_for(provider, events, now, fallback):
    starts = {}
    for event in events:
        rid, at = event.get("round_id"), _when(event.get("detected_at"))
        if rid and at and event.get("provider") == provider:
            starts[rid] = min(at, starts.get(rid, at))
    open_rounds = [(at, rid) for rid, at in starts.items() if timedelta(0) <= now - at <= ROUND_WINDOW]
    return max(open_rounds)[1] if open_rounds else fallback


def announced_providers(alerts, now):
    """Providers with a public reset announcement in the last 24 hours."""
    found = set()
    for alert in alerts or []:
        try:
            if (alert["categoria"] in ("reinicio_global_inminente", "reinicio_global_reciente")
                    and alert["urgencia"] in ("critica", "alta")
                    and abs((now - instant(alert["published_at"])).total_seconds()) < 86400):
                found.add(alert["provider"])
        except (KeyError, TypeError, ValueError):
            continue
    return found


def quota_step(root, snapshot, now, announced=None):
    """Apply readings to quota_history.json and return the events they produced."""
    now = instant(now).replace(microsecond=0)
    accounts = (snapshot or {}).get("accounts") or []
    if announced is None:
        try:
            announced = announced_providers(state.read(root, "latest_alerts.json").get("alerts"), now)
        except (OSError, ValueError, AttributeError):
            announced = set()

    def checked_of(account):
        at = _when(account.get("checked_at"))
        return min(at, now) if at else None

    with quota_lock(root):
        history = load_history(root)
        latest = dict(history.get("latest") or {})
        old_events = list(history.get("events") or [])
        merged, checked_at, stale, found, first_seen = {}, {}, {}, {}, {}
        dirty = False
        for raw in sorted(accounts, key=lambda a: checked_of(a) or now):
            if raw.get("provider") not in quota_bridge.TRACKED_PROVIDERS:
                continue
            account = local_quota.canonicalize([raw], latest)[0]
            provider, checked = account["provider"], checked_of(account)
            applied, comparable = [], []
            for window in account["windows"]:
                key = quota_bridge.slot_key(provider, account["account_id"], window["id"])
                previous = latest.get(key)
                if not isinstance(previous, dict):
                    applied.append(window)
                    continue
                stored = _when(previous["checked_at"] if "checked_at" in previous
                               else previous.get("observed_at"))
                if checked and stored and checked < stored:
                    continue
                if _went_back(previous, window, now):
                    since = _when(previous.get("stale_since"))
                    if not since:
                        since, dirty = now, True
                    if now - since < STALE_ACCEPT:
                        stale[key] = iso(since)
                        latest[key] = dict(previous, stale_since=iso(since))
                        continue
                    applied.append(window)  # reverted reset: accept it silently
                    continue
                applied.append(window)
                comparable.append(window)
            if not applied:
                continue

            detected = quota_bridge.detect_quota_resets(
                latest, {"accounts": [dict(account, windows=comparable)]}, now)
            for change in detected.get(provider, []):
                if not _repeated(change, old_events, now):
                    found.setdefault(provider, []).append(change)
                    seen_at = checked or now
                    first_seen[provider] = min(seen_at, first_seen.get(provider, seen_at))

            for window in applied:
                key = quota_bridge.slot_key(provider, account["account_id"], window["id"])
                previous = latest.get(key) if isinstance(latest.get(key), dict) else {}
                stamp = iso(checked) if checked else previous.get("checked_at")
                observed = _when(previous.get("observed_at"))
                if (not previous or previous.get("stale_since")
                        or previous.get("used_percent") != window["used_percent"]
                        or previous.get("resets_at") != window.get("resets_at")
                        or previous.get("checked_at") != stamp
                        or not observed or now - observed >= REFRESH_SAME):
                    dirty = True
                checked_at[key] = stamp
                latest[key] = {
                    "provider": provider, "account_id": account["account_id"],
                    "account_label": account["account_label"], "window_id": window["id"],
                    "window_label": window["label"], "kind": window["kind"],
                    "used_percent": window["used_percent"], "resets_at": window.get("resets_at"),
                    "observed_at": iso(now), "checked_at": stamp,
                }
                entry = merged.setdefault((provider, account["account_id"]),
                                          dict(account, windows={}))
                entry["windows"][window["id"]] = window

        events = []
        for provider, changes in found.items():
            event_id = quota_bridge.quota_event_key(provider, changes)
            if any(e.get("id") == event_id for e in old_events):
                continue
            seen_at = first_seen[provider]
            events.append({
                "id": event_id, "observed_at": iso(now), "provider": provider,
                "corroborated": provider in announced, "changes": changes,
                "detected_at": iso(now), "first_seen_at": iso(seen_at),
                "latency_seconds": max(0, int((now - seen_at).total_seconds())),
                "round_id": _round_for(provider, old_events, now, event_id),
                "delivery": {"state": "pending", "claimed_at": None, "popup_id": None},
            })

        if dirty or events:
            updated = quota_bridge.update_quota_history(
                history,
                {"accounts": [dict(a, windows=list(a["windows"].values())) for a in merged.values()]},
                now, events=events)
            for key, stamp in checked_at.items():
                updated["latest"][key]["checked_at"] = stamp
            for key, since in stale.items():
                if key in updated["latest"]:
                    updated["latest"][key] = dict(updated["latest"][key], stale_since=since)
            _save(root, updated, now)
    return events


def deliver(root, now, *, mode="desktop", sound=True, webhook=True, tz="America/Santiago",
            to_stderr=False):
    """Claim pending events under the lock, notify outside it.

    Returns (failed rounds, rounds waiting for a delivery already in flight).
    """
    now = instant(now).replace(microsecond=0)
    with quota_lock(root):
        history = load_history(root)
        events = [e for e in history.get("events") or [] if isinstance(e.get("delivery"), dict)]
        rounds, busy, changed = {}, set(), False
        for event in events:
            delivery, rid = event["delivery"], event.get("round_id") or event.get("id")
            if delivery.get("state") == "done":
                continue
            claimed = _when(delivery.get("claimed_at"))
            if (delivery.get("state") == "claimed" and claimed
                    and 0 <= (now - claimed).total_seconds() <= CLAIM_TIMEOUT):
                if not delivery.get("failed"):
                    busy.add(rid)  # its popup id is not known yet
                continue
            detected = _when(event.get("detected_at"))
            if not detected or (now - detected).total_seconds() >= DELIVERY_MAX_AGE:
                delivery["state"], changed = "done", True
                continue
            rounds.setdefault(rid, []).append(event)
        jobs = []
        for rid, claim in rounds.items():
            if rid in busy:
                continue
            for event in claim:
                event["delivery"] = dict(event["delivery"], state="claimed", claimed_at=iso(now),
                                         failed=False)
            members = [e for e in history["events"] if e.get("round_id") == rid] or claim
            done = [e["delivery"] for e in members
                    if isinstance(e.get("delivery"), dict) and e["delivery"].get("state") == "done"]
            popup = next((d["popup_id"] for d in reversed(done) if d.get("popup_id")), None)
            jobs.append(({e["id"] for e in claim}, members, popup, not done))
            changed = True
        if changed:
            _save(root, history, now)

    failures = 0
    for ids, members, popup, first in jobs:
        result = None
        try:
            if mode == "none":
                result = 0
            else:
                title, body = notifier.round_message(members, now, tz)
                if mode == "stdout":
                    print(title, body, sep="\n", file=sys.stderr if to_stderr else sys.stdout,
                          flush=True)
                    result = 0
                else:
                    result = notifier.notify_desktop(
                        title, body, critical=True, replace_id=popup, sound=sound and first)
                if webhook and os.environ.get("AI_RESET_SENTINEL_WEBHOOK_URL"):
                    if notifier.notify("webhook", title, body, True) and result is None:
                        result = 0
        except Exception:
            result = None
        # Already shown: wait longer for a slow writer rather than showing it twice.
        with quota_lock(root, 30.0):
            history = load_history(root)
            for event in history.get("events") or []:
                delivery = event.get("delivery")
                if (event.get("id") in ids and isinstance(delivery, dict)
                        and delivery.get("state") == "claimed" and delivery.get("claimed_at") == iso(now)):
                    if result is None:
                        delivery["failed"] = True  # retried once the claim expires
                    else:
                        delivery.update(state="done", popup_id=result or popup)
            _save(root, history, now)
        failures += result is None
    return failures, len(busy & rounds.keys())


def usage_variants(url):
    """(health url, forced refresh url) for a loopback /usage url."""
    parts = net.validate_url(url, local=True)
    health = parts._replace(path=parts.path.rsplit("/", 1)[0] + "/health", query="").geturl()
    refresh = parts._replace(query="&".join(filter(None, (parts.query, "refresh=1")))).geturl()
    return health, refresh


class Watcher:
    def __init__(self, root, *, homes, t3_cache_dir=None, usage_url=None, mode="desktop",
                 sound=True, tz="America/Santiago", claude=True, publish=None,
                 clock=lambda: datetime.now(UTC), fetch=net.fetch):
        self.root, self.t3_cache_dir, self.usage_url = root, t3_cache_dir, usage_url
        self.mode, self.sound, self.tz, self.claude = mode, sound, tz, claude
        self.publish, self.clock, self.fetch = publish, clock, fetch
        self.logs = local_quota.CodexLogs(homes)
        self._backlog, self._seen, self._broken = [], {}, set()
        self._known, self._flushed_at = {}, None
        self._rounds, self._ages = set(), {}
        self._usage_at = self._retry_at = None
        self._unpublished = False

    def _guard(self, name, action, default=None):
        """Run one stage; a broken one is reported once and never stops the others."""
        try:
            result = action()
        except BlockingIOError:
            return default
        except Exception as error:
            if name not in self._broken:
                self._broken.add(name)
                print(f"Vigilante: falla {name} ({type(error).__name__}).", file=sys.stderr, flush=True)
            return default
        self._broken.discard(name)
        return result

    def _usage(self, url, ages, now, timeout):
        snapshot = quota_bridge.parse_usage_snapshot(
            self.fetch(url, local=True, timeout=timeout), source="usage-url")
        accounts = (snapshot or {}).get("accounts") or []
        return quota_bridge.date_accounts(accounts, ages, now)

    def _poll_usage(self, now):
        health_url, _ = usage_variants(self.usage_url)
        try:
            ages = quota_bridge.parse_health(self.fetch(health_url, local=True, timeout=1))
        except Exception:
            ages = {}
        renewed = False
        for provider, age in ages.items():
            made = now - timedelta(seconds=age)
            if provider not in self._ages or made - self._ages[provider] > timedelta(seconds=2):
                self._ages[provider] = made
                renewed = True
        overdue = self._usage_at is None or (now - self._usage_at).total_seconds() >= USAGE_FALLBACK_SECONDS
        if not (renewed if ages else overdue):
            return []
        self._usage_at = now
        return self._usage(self.usage_url, ages, now, 3)

    def _forced_usage(self):
        """One /usage?refresh=1, dated with /health when it answers."""
        health_url, refresh_url = usage_variants(self.usage_url)
        data = self.fetch(refresh_url, local=True, timeout=6)
        try:
            ages = quota_bridge.parse_health(self.fetch(health_url, local=True, timeout=1))
        except Exception:
            ages = {}
        snapshot = quota_bridge.parse_usage_snapshot(data, source="usage-url")
        return quota_bridge.date_accounts((snapshot or {}).get("accounts") or [], ages, self.clock())

    def _urgent(self, accounts):
        """True unless every window just kept growing inside its known cycle."""
        for account in accounts:
            for window in account["windows"]:
                slot = account["provider"], account["account_id"], account.get("source"), window["id"]
                if slot not in self._known:
                    return True
                used, reset = self._known[slot]
                incoming = _when(window.get("resets_at"))
                if window["used_percent"] < used or (reset is None) != (incoming is None):
                    return True
                if reset and abs(incoming - reset) > STALE_SLACK:
                    return True
        return False

    def _record(self, readings, now):
        """quota_step for the readings not applied yet; keep them if the lock is busy."""
        fresh, keys = [], []
        for account in self._backlog + readings:
            key = (account["provider"], account["account_id"], account.get("source"),
                   account.get("checked_at"),
                   tuple((w["id"], w["used_percent"], w.get("resets_at")) for w in account["windows"]))
            if key not in self._seen and key not in keys:
                fresh.append(account)
                keys.append(key)
        if not fresh:
            self._backlog = []
            return []
        waited = None if self._flushed_at is None else (now - self._flushed_at).total_seconds()
        if waited is not None and 0 <= waited < FLUSH_SECONDS and not self._urgent(fresh):
            # Routine growth: keep only the newest reading per source and save it later.
            newest = {(a["provider"], a["account_id"], a.get("source")): a for a in fresh}
            self._backlog = list(newest.values())
            return []
        events = self._guard("historial", lambda: quota_step(self.root, {"accounts": fresh}, now))
        if events is None:
            self._backlog = fresh[-200:]
            return []
        self._backlog, self._flushed_at = [], now
        for account in fresh:
            for window in account["windows"]:
                slot = account["provider"], account["account_id"], account.get("source"), window["id"]
                self._known[slot] = window["used_percent"], _when(window.get("resets_at"))
        self._seen.update(dict.fromkeys(keys))
        while len(self._seen) > 1000:
            del self._seen[next(iter(self._seen))]
        return events

    def _deliver(self, now):
        failed, waiting = self._guard("aviso", lambda: deliver(
            self.root, now, mode=self.mode, sound=self.sound, tz=self.tz), (1, 0))
        delay = 0 if waiting else RETRY_SECONDS if failed else CLAIM_TIMEOUT
        self._retry_at = now + timedelta(seconds=delay)

    def step(self):
        now = self.clock()
        readings = self._guard("registros de Codex", lambda: self.logs.poll(now), [])

        def caches():
            rows = local_quota.read_t3_caches(self.t3_cache_dir)
            return [r for r in rows if self.claude or r["provider"] != "claude"]

        readings += self._guard("cachés de T3", caches, [])
        if self.usage_url:
            readings += self._guard("lectura de uso", lambda: self._poll_usage(now), [])
        events = self._record(readings, now)
        if events or self._retry_at is None or now >= self._retry_at:
            self._deliver(now)

        new_rounds = {e["round_id"] for e in events} - self._rounds
        if new_rounds:
            self._rounds |= new_rounds
            if self.usage_url:  # one forced reading to find the other accounts
                extra = self._guard("refresco de uso", self._forced_usage, [])
                more = self._record(extra, self.clock())
                if more:
                    events += more
                    self._deliver(self.clock())

        self._unpublished = self._unpublished or bool(events)
        if self._unpublished and self.publish:
            self._unpublished = not self._guard("panel", lambda: self.publish(self.clock()), False)
        return events

    def run(self, interval=2.0, once=False):
        """Loop until SIGTERM or SIGINT."""
        if once:
            self.step()
            return 0
        reader, writer = os.pipe()
        os.set_blocking(writer, False)
        stop = []
        previous = {s: signal.signal(s, lambda *_: stop.append(True))
                    for s in (signal.SIGTERM, signal.SIGINT)}
        old_wakeup = signal.set_wakeup_fd(writer, warn_on_full_buffer=False)
        try:
            while not stop:
                started = time.monotonic()
                self._guard("ciclo", self.step)
                if not stop:
                    left = max(0.0, interval - (time.monotonic() - started))
                    if select.select([reader], [], [], left)[0]:
                        os.read(reader, 512)
        finally:
            signal.set_wakeup_fd(old_wakeup)
            for number, handler in previous.items():
                signal.signal(number, handler)
            os.close(reader)
            os.close(writer)
        return 0
