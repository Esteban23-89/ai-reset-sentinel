import argparse
import json
import os
import sys
from collections import defaultdict
from itertools import zip_longest
from contextlib import nullcontext
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import net, notifier, quota_bridge, state
from .classifier import classify
from .parsers import (ROUND_URL, event_key, instant, iso, parse_airesetalert_html, parse_hn_json,
                      parse_rss_or_atom, timely)
from .sources import SOURCES


def arguments(argv):
    parser = argparse.ArgumentParser(prog="ai-reset-sentinel")
    parser.add_argument("command", choices=["check", "status", "render-html", "test-notify", "sources"])
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    parser.add_argument("--state-dir", type=Path, default=Path(base) / "ai-reset-sentinel")
    parser.add_argument("--tz", default="America/Santiago")
    parser.add_argument("--usage-url")
    parser.add_argument("--notify", choices=["desktop", "none", "stdout"], default="desktop")
    parser.add_argument("--fixtures-dir", type=Path, help="Offline: <source-id>.<format>, now.txt, usage.json")
    parser.add_argument("--remind-before-min", type=int, default=120)
    for flag in ("no-community", "no-detail-fetch", "dry-run", "json", "export-cc-json"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args(argv)
    if args.usage_url:
        try:
            net.validate_url(args.usage_url, local=True)
        except ValueError:
            parser.error("--usage-url requiere loopback")
    if args.remind_before_min < 0:
        parser.error("minutos negativos")
    return args


def fixture(path):
    with path.open("rb") as stream:
        data = stream.read(net.MAX_BYTES + 1)
    if len(data) > net.MAX_BYTES:
        raise ValueError("fixture demasiado grande")
    return data


def collect(args, sources, seen, now=None, closed=()):
    folder = args.fixtures_dir
    ok, failed, items = [], [], {}
    budget = 2

    def detail(url):
        nonlocal budget
        if not budget:
            return b""
        budget -= 1
        if folder:
            return fixture(folder / ("detail-" + url.rstrip("/").split("/")[-1] + ".html"))
        return net.fetch(url, timeout=3)

    for source in sources:
        try:
            data = (fixture(folder / f"{source.id}.{source.format}") if folder
                    else net.fetch(source.url))
            if source.format == "html":
                rows = parse_airesetalert_html(data, source.url, source.id, seen=seen,
                                              now=now, closed={rid for src, rid in closed if src == source.id},
                                              detail_fetch=None if args.no_detail_fetch else detail)
                if not rows:
                    raise ValueError("página sin filas")
            elif source.format == "json":
                rows = parse_hn_json(data, source.id)
            else:
                rows = parse_rss_or_atom(data, source.id)
            for row in rows:
                if now is None or timely(row, now):
                    items[row["key"]] = dict(row, provider=source.provider)
            ok.append(source.id)
        except Exception:
            failed.append(source.id)
    return ok, failed, items


def export(alert):
    return dict(id=alert["key"], key=alert["key"], url=alert["url"], plan="", ends_at=None,
                provider=alert["provider"], title=alert["title"],
                summary=alert.get("quote") or alert["text"], severity=alert["urgencia"],
                confidence=alert["confianza"], source_url=alert.get("reference_url") or alert["url"],
                starts_at=alert["deadline_utc"], tags=[alert["categoria"], alert["verificacion"]],
                **{k: alert[k] for k in ("source", "source_type", "published_at", "deadline_utc",
                   "deadline_local", "precision", "categoria", "urgencia", "confianza",
                   "verificacion", "etiqueta")})


def run_check(args, sources, root):
    previous = state.read(root) if root is not None else {}
    seen = dict.fromkeys(previous.get("seen_keys", []))
    reminded = dict.fromkeys(previous.get("reminded_keys", []))
    folder = args.fixtures_dir
    if folder:
        clock = folder / "now.txt"
        now = instant(fixture(clock).decode().strip() if clock.exists() else "2026-12-19T06:00:00Z")
        try:
            usage = quota_bridge.parse_usage(fixture(folder / "usage.json"))
        except Exception:
            usage = None
    else:
        usage = quota_bridge.read_usage(args.usage_url)
        now = datetime.now(UTC)

    def group(item):
        return item["source"], item.get("round_id")

    old_rows = [i for i in previous.get("history", []) if timely(i, now)]
    # Carry forward keys written before rounds were split into phases.
    for row in old_rows:
        if row["source"].startswith("airesetalert-") and not row.get("round_id"):
            match = ROUND_URL.fullmatch(row["url"])
            if match:
                rid = match.group(1)
                phase = "complete" if "back to 100%" in row["text"].lower() else "announce"
                key = event_key(row["source"], f"{rid}:{phase}")
                for keys in (seen, reminded):
                    if row["key"] in keys:
                        keys[key] = None
                row.update(key=key, round_id=rid, phase=phase)
    closed = {group(i) for i in old_rows if i.get("phase") == "complete"}
    html = [s for s in sources if s.format == "html"]
    offset = previous.get("detail_offset", 0) % max(1, len(html))
    order = html[offset:] + html[:offset] + [s for s in sources if s.format != "html"]
    ok, failed, items = collect(args, order, seen, now, closed)
    closed.update(group(i) for i in items.values() if i.get("phase") == "complete")

    # Retain the detail quote and upcoming reminders through transient outages.
    for old in old_rows:
        if args.no_community and old["source"].startswith("hn-"):
            continue
        current = items.setdefault(old["key"], old)
        if old.get("phase") == "announce" and old.get("quote"):
            items[old["key"]] = old
        elif old.get("quote") and not current.get("quote"):
            current.update(quote=old["quote"], published_at=old["published_at"])
    # Interleave sources so a burst cannot consume the history or delivery queue.
    buckets = defaultdict(list)
    for item in sorted(items.values(), key=lambda i: i["published_at"], reverse=True):
        if item.get("phase") == "announce" and group(item) in closed:
            item["completed"] = True
        bucket = buckets[item["source"]]
        if len(bucket) < 12:
            bucket.append(item)
    history = [i for batch in zip_longest(*buckets.values()) for i in batch if i][:80]
    alerts = [classify(i, now, args.tz) for i in history]
    active = []
    errors = attempts = 0
    health = dict(last_run=iso(now), sources_ok=ok, sources_failed=failed, notify_failed=0)

    def save_state():
        health["notify_failed"] = errors
        if root is not None:
            state.write(root, "state.json", dict(
                health, history=history, detail_offset=offset + 1,
                seen_keys=list(seen)[-2000:], reminded_keys=list(reminded)[-2000:]))

    for alert in alerts:
        key = alert["key"]
        used = (usage or {}).get(alert["provider"])
        reason = notifier.due(alert, seen, reminded, now, used, args.remind_before_min)
        # Archive historical rows on first discovery without flooding the desktop.
        stale = (now - instant(alert["published_at"])).total_seconds() >= 86400
        left = notifier.minutes_left(alert, now)
        if not stale or (left is not None and left > -1440):
            active.append(alert)
        else:
            seen[key] = None
            continue
        if alert.get("completed"):
            seen[key] = None
            reminded[key] = None
            continue
        if reason:
            if attempts >= 3:
                continue
            attempts += 1
            title, body = notifier.message(alert, now, used, reason)
            if not args.dry_run and (not folder or args.notify == "stdout"):
                if args.json and args.notify == "stdout":
                    print(title, body, file=sys.stderr)
                elif not notifier.notify(args.notify, title, body, alert["urgencia"] == "critica",
                                         webhook=not folder):
                    errors += 1
                    continue
            if reason == "recordatorio" or (left is not None and 0 < left < args.remind_before_min):
                reminded[key] = None
        seen[key] = None
        if reason:
            save_state()

    save_state()
    payload = dict(schema_version="1.0", generated_at=iso(now), alerts=[export(a) for a in active],
                   **health)
    if root is not None:
        state.write(root, "latest_alerts.json", payload)
        state.write(root, "dashboard.html", state.dashboard(payload))
        if args.export_cc_json:
            state.write(root, "cc.json", dict(payload, alerts=[
                dict(export(a), quote=a.get("quote", ""), text=a["text"]) for a in active]))
    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    elif args.dry_run or args.notify == "stdout":
        print(f"Fuentes válidas {len(ok)}, fallidas {len(failed)}, avisos fallidos {errors}")
        for a in active if args.dry_run else ():
            if a["urgencia"] in ("critica", "alta"):
                print(a["etiqueta"], a["urgencia"], a["provider"], a["title"], a["deadline_local"] or a["published_at"])
    if errors:
        print("Aviso pendiente de entrega. Se volverá a intentar.", file=sys.stderr)
    return int(not ok or errors > 0)


def main(argv=None):
    args = arguments(argv)
    sources = [s for s in SOURCES if not (args.no_community and s.format == "json")]
    try:
        ZoneInfo(args.tz)
        if args.command == "sources":
            print(json.dumps([asdict(s) for s in sources], indent=2))
            return 0
        if args.command == "test-notify":
            if args.dry_run or args.fixtures_dir:
                return 0
            return int(not notifier.notify(args.notify, "AI Reset Sentinel", "Aviso sintético", True))
        with nullcontext(None) if args.dry_run else state.locked(args.state_dir) as root:
            if args.command == "check":
                return run_check(args, sources, root)
            if root is None:
                return 0
            if args.command == "render-html":
                state.write(root, "dashboard.html", state.dashboard(state.read(root, "latest_alerts.json")))
            else:
                info = state.read(root)
                print(json.dumps({k: v for k, v in info.items()
                                  if k not in ("history", "seen_keys", "reminded_keys")}, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError):
        print("No se pudo procesar el estado, la fecha o la zona.", file=sys.stderr)
        return 2
