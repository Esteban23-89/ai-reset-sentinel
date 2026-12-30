import hashlib
import json
import os
import re
import stat
from datetime import timedelta
from pathlib import Path

from . import telemetry
from .net import fetch, validate_url
from .parsers import clean, instant, iso

CACHE_RE = re.compile(r"^(codex|claudeAgent|antigravity)(?:-([2-9]|[1-9][0-9]))?\.json$", re.ASCII)
MAX_CACHE_ACCOUNTS = 8
CACHE_DRIVERS = {"codex": "codex", "claudeAgent": "claude", "antigravity": "antigravity"}
PROVIDER_NAMES = {"codex": "Codex", "claude": "Claude", "antigravity": "Antigravity"}
MAX_CACHE_BYTES = 262144
MAX_HISTORY_SAMPLES = 160
MAX_HISTORY_EVENTS = 50
# Two writers (check and watch) read the clock a few seconds apart.
WRITER_SKEW = timedelta(seconds=30)
TRACKED_PROVIDERS = ("antigravity", "claude", "codex")
PROVIDER_ALIASES = {
    "antigravity": "antigravity",
    "gemini": "antigravity",
    "claude": "claude",
    "claudeagent": "claude",
    "anthropic": "claude",
    "codex": "codex",
    "openai": "codex",
}


def _match_provider(account):
    """Identify provider from providerInstanceId first, then id/label."""
    inst = str(account.get("providerInstanceId") or "").strip().lower()
    if inst in PROVIDER_ALIASES:
        return PROVIDER_ALIASES[inst]
    for key in ("id", "label"):
        text = str(account.get(key) or "").lower()
        match = re.search(r"antigravity|claudeagent|claude|anthropic|codex|openai|gemini", text)
        if match:
            return PROVIDER_ALIASES[match[0]]
    return None


def _normalize_kind(window):
    raw = str(window.get("kind") or "").strip().lower()
    if raw in ("weekly", "session", "monthly"):
        return raw
    wid = f"{window.get('id', '')} {window.get('label', '')}".lower()
    if "week" in wid or "seven_day" in wid or "7d" in wid or "semanal" in wid:
        return "weekly"
    if "5h" in wid or "5-hour" in wid or "five_hour" in wid or "session" in wid:
        return "session"
    if "month" in wid or "mensual" in wid:
        return "monthly"
    return raw or "other"


def _clean_resets_at(value):
    if not value:
        return None
    try:
        return iso(instant(value))
    except (TypeError, ValueError, OverflowError):
        return None


def parse_usage_snapshot(data, *, source="usage-url"):
    """Parse /usage JSON v1 into structured per-account, per-window records."""
    obj = json.loads(data)
    if not isinstance(obj, dict) or type(obj.get("version")) is not int or obj["version"] != 1:
        return None
    accounts_raw = obj.get("accounts")
    if not isinstance(accounts_raw, list):
        return None
    accounts = []
    for account in accounts_raw:
        if not isinstance(account, dict):
            continue
        provider = _match_provider(account)
        if not provider:
            continue
        windows_raw = account.get("windows")
        if not isinstance(windows_raw, list):
            continue
        windows = []
        for idx, win in enumerate(windows_raw):
            if not isinstance(win, dict):
                continue
            used = win.get("usedPercent")
            if type(used) not in (int, float) or not (0 <= used <= 100):
                continue
            wid = clean(win.get("id") or f"win-{idx}", 80)
            wlabel = clean(win.get("label") or wid, 120)
            windows.append({
                "id": wid,
                "kind": _normalize_kind(win),
                "label": wlabel,
                "used_percent": round(float(used), 2),
                "resets_at": _clean_resets_at(win.get("resetsAt")),
            })
        if windows:
            acc_id = clean(account.get("id") or f"{provider}-{len(accounts)+1}", 80)
            acc_label = clean(account.get("label") or acc_id, 120)
            accounts.append({
                "provider": provider,
                "account_id": acc_id,
                "account_label": acc_label,
                "source": source,
                "windows": windows,
            })
    return {"accounts": accounts}


def summarize_usage(snapshot):
    """Legacy summary: {provider: min(max_used_per_account)} for compatibility."""
    if not snapshot or not snapshot.get("accounts"):
        return None
    result = {}
    for account in snapshot["accounts"]:
        provider = account["provider"]
        valid = [w["used_percent"] for w in account["windows"]
                 if type(w.get("used_percent")) in (int, float) and 0 <= w["used_percent"] <= 100]
        if valid:
            result[provider] = min(result.get(provider, 100), max(valid))
    return result or None


def parse_usage(data):
    """Backwards-compatible summary parser for /usage JSON v1."""
    return summarize_usage(parse_usage_snapshot(data))


def read_usage(url):
    if not url:
        return None
    try:
        validate_url(url, local=True)
        return parse_usage(fetch(url, local=True, timeout=2))
    except Exception:
        return None


def read_usage_snapshot(url):
    if not url:
        return None
    try:
        validate_url(url, local=True)
        return parse_usage_snapshot(fetch(url, local=True, timeout=2), source="usage-url")
    except Exception:
        return None


def _read_regular_json(dir_fd, name, max_bytes=MAX_CACHE_BYTES):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=dir_fd)
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid():
            return None
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            return None
        obj = json.loads(data.decode("utf-8"))
        return obj if isinstance(obj, dict) else None
    finally:
        os.close(fd)


def parse_health(data):
    """{provider: cache age in seconds} from the collector /health JSON."""
    obj = json.loads(data)
    providers = obj.get("providers") if isinstance(obj, dict) else None
    ages = {}
    for name, info in (providers or {}).items() if isinstance(providers, dict) else ():
        age = info.get("cacheAgeSeconds") if isinstance(info, dict) else None
        if name in TRACKED_PROVIDERS and type(age) in (int, float) and 0 <= age < 604800:
            ages[name] = age
    return ages


def date_accounts(accounts, ages, now):
    """Give /usage accounts the time of the reading they carry, when it is known."""
    now = instant(now)
    return [dict(a, checked_at=iso(now - timedelta(seconds=ages[a["provider"]])))
            if a["provider"] in ages else a for a in accounts]


def read_caches(cache_dir=None, drivers=tuple(CACHE_DRIVERS)):
    """Read-only parser for local T3 rate limit cache files (no credentials)."""
    path = Path(cache_dir) if cache_dir is not None else (Path.home() / ".t3" / "caches")
    try:
        dir_fd = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return []
    accounts = []
    try:
        matches = [m for n in os.listdir(dir_fd) if (m := CACHE_RE.fullmatch(n)) and m[1] in drivers]
        matches.sort(key=lambda m: (m[1], int(m[2] or 1)))
        counts = {}
        for match in matches:
            driver, suffix = match[1], match[2] or "1"
            counts[driver] = counts.get(driver, 0) + 1
            if counts[driver] > MAX_CACHE_ACCOUNTS:
                continue
            try:
                data = _read_regular_json(dir_fd, match[0])
            except (OSError, ValueError, RecursionError):
                continue
            if not data or data.get("driver") != driver or data.get("enabled") is False:
                continue
            limits = data.get("usageLimits")
            if not isinstance(limits, dict) or not isinstance(limits.get("windows"), list):
                continue
            windows = []
            for idx, win in enumerate(limits["windows"]):
                if not isinstance(win, dict):
                    continue
                used = win.get("usedPercent")
                if type(used) not in (int, float) or not (0 <= used <= 100):
                    continue
                wid = clean(win.get("id") or f"win-{idx}", 80)
                windows.append({
                    "id": wid,
                    "kind": _normalize_kind(win),
                    "label": clean(win.get("label") or wid, 120),
                    "used_percent": round(float(used), 2),
                    "resets_at": _clean_resets_at(win.get("resetsAt")),
                })
            if not windows:
                continue
            provider = CACHE_DRIVERS[driver]
            accounts.append({
                "provider": provider,
                "account_id": f"{provider}-{suffix}",
                "account_label": f"{PROVIDER_NAMES[provider]} · Cuenta {suffix}",
                "source": "claude-cache" if provider == "claude" else "t3-cache",
                "checked_at": _clean_resets_at(limits.get("checkedAt")),
                "windows": windows,
            })
    finally:
        os.close(dir_fd)
    return accounts


def read_claude_caches(cache_dir=None):
    return read_caches(cache_dir, ("claudeAgent",))


def collect_usage_snapshot(usage_url=None, *, claude_cache_dir=None, usage_bytes=None):
    """Merge accounts from --usage-url (or fixture bytes) and optional Claude local caches."""
    accounts = []
    seen = set()
    snap = None
    if usage_bytes is not None:
        try:
            snap = parse_usage_snapshot(usage_bytes, source="usage-fixture")
        except Exception:
            snap = None
    elif usage_url:
        snap = read_usage_snapshot(usage_url)
    if snap and snap.get("accounts"):
        for acc in snap["accounts"]:
            key = (acc["provider"], acc["account_id"])
            if key not in seen:
                seen.add(key)
                accounts.append(acc)
    if claude_cache_dir is not False:
        for acc in read_claude_caches(claude_cache_dir):
            key = (acc["provider"], acc["account_id"])
            if key not in seen:
                seen.add(key)
                accounts.append(acc)
    return {"accounts": accounts} if accounts else None


def slot_key(provider, account_id, window_id):
    return f"{provider}|{account_id}|{window_id}"


def detect_quota_resets(previous_latest, snapshot, now):
    """Detect unusual drops and correlate weekly and session wipes per account."""
    if not previous_latest or not snapshot or not snapshot.get("accounts"):
        return {}
    now_dt = instant(now)
    by_provider = {}
    for acc in snapshot["accounts"]:
        provider = acc["provider"]
        if provider not in TRACKED_PROVIDERS:
            continue
        changes = []
        weekly_changes = []
        wipes = []
        for win in acc["windows"]:
            skey = slot_key(provider, acc["account_id"], win["id"])
            prev = previous_latest.get(skey)
            if not isinstance(prev, dict):
                continue
            prev_used = prev.get("used_percent")
            curr_used = win.get("used_percent")
            if not all(type(v) in (int, float) and 0 <= v <= 100 for v in (prev_used, curr_used)):
                continue
            kind = win.get("kind") or "other"
            if prev.get("kind", kind) != kind:
                continue
            try:
                prev_obs = instant(prev["observed_at"])
                prev_reset = instant(prev["resets_at"]) if prev.get("resets_at") else None
                curr_reset = instant(win["resets_at"]) if win.get("resets_at") else None
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            # Another writer may have saved this window moments after this one read its clock.
            if not -WRITER_SKEW <= now_dt - prev_obs <= timedelta(days=7):
                continue
            # A scheduled rollover must not qualify, even alongside a weekly reset.
            if prev_reset and prev_reset <= now_dt + timedelta(minutes=5):
                continue

            drop = round(prev_used - curr_used, 2)
            weekly = kind == "weekly"
            session = kind == "session"
            wiped = prev_used >= 5 and curr_used <= 1
            anomaly = None
            if (prev_reset and curr_reset and curr_reset > now_dt
                    and abs(curr_reset - prev_reset) <= timedelta(minutes=10)):
                near_zero = (weekly and prev_used >= 3 and curr_used <= 1) or (session and wiped)
                if drop >= (5 if weekly else 10) or near_zero:
                    anomaly = "same_cycle"
            elif ((weekly or session) and prev_reset
                  and prev_reset - now_dt > timedelta(minutes=120 if weekly else 30)
                  and (drop >= 10 or wiped)):
                anomaly = "early_reset"

            # Keep wiped sessions provisionally until all windows have been seen.
            if not anomaly and not (session and wiped):
                continue
            change = {
                "anomaly_kind": anomaly,
                "slot_key": skey,
                "provider": provider,
                "account_id": acc["account_id"],
                "account_label": acc["account_label"],
                "window_id": win["id"],
                "window_label": win["label"],
                "kind": kind,
                "prev_used": round(float(prev_used), 2),
                "curr_used": round(float(curr_used), 2),
                "drop": drop,
                "prev_free": round(100.0 - float(prev_used), 2),
                "curr_free": round(100.0 - float(curr_used), 2),
                "resets_at": win.get("resets_at"),
                "prev_resets_at": prev.get("resets_at"),
                "prev_observed_at": prev.get("observed_at"),
                "observed_at": iso(now_dt),
            }
            changes.append(change)
            if weekly:
                weekly_changes.append(change)
            elif session and wiped:
                wipes.append(change)

        if weekly_changes and wipes:
            for ch in weekly_changes:
                ch["coupled_with_session"] = True
            for ch in wipes:
                ch["anomaly_kind"] = "coupled_wipe"
        for ch in changes:
            if ch["anomaly_kind"]:
                by_provider.setdefault(provider, []).append(ch)
    return by_provider


def quota_event_key(provider, changes):
    """Deterministic key for a detected quota reset event."""
    parts = sorted(
        f"{c['slot_key']}:{c['resets_at'] or ''}:{c['prev_used']:.1f}->{c['curr_used']:.1f}"
        for c in changes
    )
    raw = f"quota-monitor|{provider}|{'|'.join(parts)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def update_quota_history(previous_history, snapshot, now, events=()):
    """Return an updated, size-bounded quota_history dict."""
    now_dt = instant(now)
    now_iso = iso(now_dt)
    history = previous_history if isinstance(previous_history, dict) else {}
    latest = dict(history.get("latest") or {})
    samples = list(history.get("samples") or [])
    old_events = list(history.get("events") or [])

    current_entries = {}
    if snapshot and snapshot.get("accounts"):
        for acc in snapshot["accounts"]:
            provider = acc["provider"]
            if provider not in TRACKED_PROVIDERS:
                continue
            for win in acc["windows"]:
                skey = slot_key(provider, acc["account_id"], win["id"])
                latest[skey] = {
                    "provider": provider,
                    "account_id": acc["account_id"],
                    "account_label": acc["account_label"],
                    "window_id": win["id"],
                    "window_label": win["label"],
                    "kind": win["kind"],
                    "used_percent": win["used_percent"],
                    "resets_at": win.get("resets_at"),
                    "observed_at": now_iso,
                    "source": acc.get("source", "usage-url"),
                }
                current_entries[skey] = {"u": win["used_percent"], "r": win.get("resets_at")}

    events = tuple(events)
    if current_entries:
        # A sample covers every slot, so partial readings do not fill the history.
        current_entries = {k: {"u": v.get("used_percent"), "r": v.get("resets_at")}
                           for k, v in latest.items() if isinstance(v, dict)}
        should_append = True
        if samples:
            last = samples[-1]
            same_vals = isinstance(last, dict) and last.get("entries") == current_entries
            try:
                elapsed = (now_dt - instant(last["observed_at"])).total_seconds()
            except (KeyError, TypeError, ValueError):
                elapsed = 99999
            if elapsed < 3600 and (same_vals or (elapsed < 300 and not events)):
                should_append = False
        if should_append:
            samples.append({"observed_at": now_iso, "entries": current_entries})
            samples = samples[-MAX_HISTORY_SAMPLES:]

    for ev in events:
        old_events.append(ev)
    old_events = old_events[-MAX_HISTORY_EVENTS:]

    return {
        "version": 1,
        "updated_at": now_iso,
        "latest": latest,
        "samples": samples,
        "events": old_events,
        "telemetry": telemetry.update_cycles(history.get("telemetry"), snapshot, now_dt, events),
    }
