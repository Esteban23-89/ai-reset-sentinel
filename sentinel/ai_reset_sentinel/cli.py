import argparse
import json
import os
import sys
import time
from collections import defaultdict
from itertools import zip_longest
from contextlib import nullcontext, suppress
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import live, net, notifier, quota_bridge, state, telemetry
from .classifier import classify
from .parsers import (ROUND_URL, event_key, instant, iso, parse_airesetalert_html, parse_hn_json,
                      parse_rss_or_atom, timely)
from .sources import SOURCES


def arguments(argv):
    parser = argparse.ArgumentParser(prog="ai-reset-sentinel")
    parser.add_argument("command", choices=["check", "status", "render-html", "test-notify", "sources",
                                            "test-sound", "utilization", "mark-reviewed", "watch"])
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    parser.add_argument("--state-dir", type=Path, default=Path(base) / "ai-reset-sentinel")
    parser.add_argument("--key", action="append", default=[], help="Alerta a marcar como revisada")
    parser.add_argument("--tz", default="America/Santiago")
    parser.add_argument("--usage-url")
    parser.add_argument("--claude-cache-dir", type=Path, default=None,
                        help="Directorio solo lectura con cachés claudeAgent*.json")
    parser.add_argument("--notify", choices=["desktop", "none", "stdout"], default="desktop")
    parser.add_argument("--no-sound", action="store_true", help="Silenciar los avisos críticos de escritorio")
    parser.add_argument("--fixtures-dir", type=Path, help="Offline: <source-id>.<format>, now.txt, usage.json")
    parser.add_argument("--remind-before-min", type=int, default=120)
    parser.add_argument("--interval", type=float, default=2.0, help="watch: segundos entre vueltas")
    parser.add_argument("--codex-home", action="append", default=[], metavar="NUMERO=RUTA",
                        help="watch: perfil de Codex (repetible)")
    parser.add_argument("--t3-cache-dir", type=Path, default=None, help="watch: cachés de T3")
    parser.add_argument("--once", action="store_true", help="watch: una sola vuelta")
    for flag in ("no-community", "no-detail-fetch", "no-claude-cache", "dry-run", "json", "export-cc-json"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args(argv)
    if args.usage_url:
        try:
            net.validate_url(args.usage_url, local=True)
        except ValueError:
            parser.error("--usage-url requiere loopback")
    if args.remind_before_min < 0:
        parser.error("minutos negativos")
    if not 0.2 <= args.interval <= 3600:
        parser.error("--interval fuera de rango (0,2 a 3600)")
    homes = {}
    for value in args.codex_home:
        number, _, path = value.partition("=")
        if not (number.isascii() and number.isdigit() and 1 <= int(number) <= 99 and path):
            parser.error("--codex-home requiere NUMERO=RUTA")
        homes[int(number)] = Path(path).expanduser()
    args.codex_homes = homes or {1: Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")}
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


def _quota_alert_from_event(event):
    provider = event["provider"]
    prov_name = {"antigravity": "Antigravity", "claude": "Claude", "codex": "Codex"}.get(
        provider, provider.capitalize())
    corroborated = bool(event.get("corroborated"))
    title = (
        f"Reinicio confirmado en tu cuota de {prov_name}"
        if corroborated else f"Reinicio real de cuota detectado en {prov_name} (sin anuncio)"
    )
    lines = notifier._format_quota_changes(event.get("changes") or [])
    summary = " · ".join(line.lstrip("• ").strip() for line in lines)
    return {
        "key": event["id"],
        "source": "quota-monitor",
        "source_type": "local",
        "provider": provider,
        "title": title,
        "text": summary,
        "quote": "",
        "published_at": event["observed_at"],
        "url": "",
        "reference_url": "",
        "deadline_utc": None,
        "deadline_local": None,
        "precision": "minuto",
        "categoria": "reinicio_cuota_detectado",
        "urgencia": "critica",
        "confianza": "alta",
        "verificacion": "cuota_real",
        "etiqueta": "REFERENCIA_NO_EJECUTABLE",
        "corroborated": corroborated,
        "quota_changes": event.get("changes") or [],
    }


def export(alert):
    stage = {}
    if alert["categoria"] in ("reinicio_global_inminente", "reinicio_global_reciente", "reinicio_cuota_detectado"):
        stage["reset_stage"] = notifier.reset_stage(alert)
    extra = {}
    if alert.get("quota_changes"):
        extra["quota_changes"] = alert["quota_changes"]
    if "corroborated" in alert:
        extra["corroborated"] = bool(alert["corroborated"])
    return dict(**stage, **extra, id=alert["key"], key=alert["key"], url=alert["url"], plan="", ends_at=None,
                provider=alert["provider"], title=alert["title"],
                summary=alert.get("quote") or alert["text"], severity=alert["urgencia"],
                confidence=alert["confianza"], source_url=alert.get("reference_url") or alert["url"],
                starts_at=alert["deadline_utc"], tags=[alert["categoria"], alert["verificacion"]],
                **{k: alert[k] for k in ("source", "source_type", "published_at", "deadline_utc",
                   "deadline_local", "precision", "categoria", "urgencia", "confianza",
                   "verificacion", "etiqueta")})


def _recent_quota_alerts(history, now):
    """Quota events of the last 24 h as high priority alerts, newest first."""
    alerts, seen = [], set()
    for event in reversed((history or {}).get("events") or []):
        try:
            age = (now - instant(event["observed_at"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= age < 86400 and event.get("id") not in seen:
            seen.add(event["id"])
            alerts.append(_quota_alert_from_event(event))
    return alerts


def publish_quota(state_dir, now):
    """Refresh the alerts file and the dashboard the tray reads. False when busy."""
    try:
        with state.locked(state_dir) as root:
            history = state.read(root, "quota_history.json")
            payload = state.read(root, "latest_alerts.json")
            payload.setdefault("schema_version", "1.0")
            payload["generated_at"] = iso(now)
            payload["alerts"] = (
                [export(a) for a in _recent_quota_alerts(history, instant(now))]
                + [a for a in payload.get("alerts") or [] if a.get("source") != "quota-monitor"])
            state.write(root, "latest_alerts.json", payload)
            state.write(root, "dashboard.html",
                        state.dashboard(payload, state.reviewed(root), history))
    except BlockingIOError:
        return False
    return True


def run_watch(args):
    if args.dry_run:
        return 0
    root = state.directory(args.state_dir)
    try:
        watcher = live.Watcher(
            root, homes=args.codex_homes, t3_cache_dir=args.t3_cache_dir,
            usage_url=args.usage_url, mode=args.notify, tz=args.tz,
            sound=args.notify == "desktop" and not args.no_sound,
            claude=not args.no_claude_cache,
            publish=lambda now: publish_quota(args.state_dir, now))
        return watcher.run(args.interval, args.once)
    finally:
        os.close(root)


def run_check(args, sources, root):
    previous = state.read(root) if root is not None else {}
    previous_quota = state.read(root, "quota_history.json") if root is not None else {}
    seen = dict.fromkeys(previous.get("seen_keys", []))
    reminded = dict.fromkeys(previous.get("reminded_keys", []))
    folder = args.fixtures_dir
    if folder:
        clock = folder / "now.txt"
        now = instant(fixture(clock).decode().strip() if clock.exists() else "2026-12-19T06:00:00Z")
        usage_bytes = None
        if (folder / "usage.json").exists():
            try:
                usage_bytes = fixture(folder / "usage.json")
            except Exception:
                usage_bytes = None
        claude_dir = (
            False if args.no_claude_cache
            else (args.claude_cache_dir if args.claude_cache_dir is not None
                  else (folder / "claude_caches" if (folder / "claude_caches").is_dir() else False))
        )
        usage_snapshot = quota_bridge.collect_usage_snapshot(
            usage_bytes=usage_bytes, claude_cache_dir=claude_dir)
    else:
        claude_dir = False if args.no_claude_cache else args.claude_cache_dir
        usage_snapshot = None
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
    if not folder:
        # Read the quota after the public sources, so it is as fresh as possible.
        usage_snapshot = quota_bridge.collect_usage_snapshot(
            args.usage_url, claude_cache_dir=claude_dir)
        if args.usage_url and usage_snapshot:
            with suppress(Exception):
                ages = quota_bridge.parse_health(net.fetch(
                    live.usage_variants(args.usage_url)[0], local=True, timeout=1))
                usage_snapshot = {"accounts": [
                    a if a.get("checked_at") else quota_bridge.date_accounts([a], ages, datetime.now(UTC))[0]
                    for a in usage_snapshot["accounts"]]}
    usage = quota_bridge.summarize_usage(usage_snapshot)
    accounts_by_provider = defaultdict(list)
    if usage_snapshot and usage_snapshot.get("accounts"):
        for acc in usage_snapshot["accounts"]:
            accounts_by_provider[acc["provider"]].append(acc)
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

    # Real quota resets: recorded and notified through the same path as ``watch``.
    # ``now`` was read before the network; watch may have claimed or saved since then.
    quota_now = now if folder else datetime.now(UTC)
    quota_errors = 0
    updated_quota = previous_quota
    if root is not None:
        try:
            live.quota_step(root, usage_snapshot, quota_now,
                            announced=live.announced_providers(alerts, now))
            # A silent check (the dashboard shortcut) leaves the notice to watch or the timer.
            if folder or args.notify != "none":
                quota_errors, _ = live.deliver(
                    root, quota_now,
                    mode="none" if folder and args.notify != "stdout" else args.notify,
                    sound=args.notify == "desktop" and not args.no_sound and not folder,
                    webhook=not folder, tz=args.tz, to_stderr=args.json)
        except BlockingIOError:
            print("Historial de cuota ocupado; se reintentará.", file=sys.stderr)
        updated_quota = state.read(root, "quota_history.json")
    quota_alerts = _recent_quota_alerts(updated_quota, quota_now)

    # Prioritize quota-detected alerts first, then public alerts.
    all_alerts = quota_alerts + alerts

    active = []
    errors, attempts = quota_errors, 0
    health = dict(last_run=iso(now), sources_ok=ok, sources_failed=failed, notify_failed=0)

    def save_state():
        health["notify_failed"] = errors
        if root is not None:
            state.write(root, "state.json", dict(
                health, history=history, detail_offset=offset + 1,
                seen_keys=list(seen)[-2000:], reminded_keys=list(reminded)[-2000:]))

    for alert in all_alerts:
        key = alert["key"]
        used = (usage or {}).get(alert["provider"])
        # Quota events are notified by live.deliver, never from this loop.
        reason = (None if alert["source"] == "quota-monitor"
                  else notifier.due(alert, seen, reminded, now, used, args.remind_before_min))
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
            prov_accounts = accounts_by_provider.get(alert["provider"])
            title, body = notifier.message(alert, now, used, reason, accounts=prov_accounts)
            if not args.dry_run and (not folder or args.notify == "stdout"):
                critical = notifier.is_critical(alert)
                sound = critical and args.notify == "desktop" and not args.no_sound and not folder
                if args.json and args.notify == "stdout":
                    print(title, body, file=sys.stderr)
                elif not notifier.notify(args.notify, title, body, critical,
                                         webhook=not folder, dashboard=True, sound=sound):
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
        state.write(root, "dashboard.html", state.dashboard(
            payload, state.reviewed(root), updated_quota))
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


def run_mark_reviewed(args):
    # Save without the check lock: a running check may hold it while it waits for the network.
    root = state.directory(args.state_dir)
    try:
        if not state.mark_reviewed(root, set(args.key)):
            print("La alerta ya no está vigente.", file=sys.stderr)
            return 1
    finally:
        os.close(root)
    for _ in range(10):
        try:
            with state.locked(args.state_dir) as locked_root:
                state.write(locked_root, "dashboard.html", state.dashboard(
                    state.read(locked_root, "latest_alerts.json"),
                    state.reviewed(locked_root),
                    state.read(locked_root, "quota_history.json")))
            break
        except BlockingIOError:
            time.sleep(0.2)
    # If the lock stays busy, the running check renders the review when it finishes.
    return 0


def main(argv=None):
    args = arguments(argv)
    sources = [s for s in SOURCES if not (args.no_community and s.format == "json")]
    try:
        ZoneInfo(args.tz)
        if args.command == "sources":
            print(json.dumps([asdict(s) for s in sources], indent=2))
            return 0
        if args.command == "test-sound":
            if args.dry_run or args.fixtures_dir:
                return 0
            return int(not notifier.play_sound("reset"))
        if args.command == "test-notify":
            if args.dry_run or args.fixtures_dir:
                return 0
            return int(not notifier.notify(
                args.notify, "AI Reset Sentinel", "Aviso sintético", True, sound=not args.no_sound))
        if args.command == "mark-reviewed":
            return run_mark_reviewed(args)
        if args.command == "watch":
            return run_watch(args)
        with nullcontext(None) if args.dry_run else state.locked(args.state_dir) as root:
            if args.command == "check":
                return run_check(args, sources, root)
            if root is None:
                return 0
            if args.command == "utilization":
                history = state.read(root, "quota_history.json")
                report = telemetry.compute_utilization_report(history, datetime.now(UTC))
                print(json.dumps(report, ensure_ascii=False, indent=2) if args.json
                      else telemetry.render_utilization_text(report))
                return 0
            if args.command == "render-html":
                state.write(root, "dashboard.html", state.dashboard(
                    state.read(root, "latest_alerts.json"),
                    state.reviewed(root),
                    state.read(root, "quota_history.json")))
            else:
                info = state.read(root)
                print(json.dumps({k: v for k, v in info.items()
                                  if k not in ("history", "seen_keys", "reminded_keys")}, indent=2))
        return 0
    except (OSError, ValueError, KeyError, TypeError):
        print("No se pudo procesar el estado, la fecha o la zona.", file=sys.stderr)
        return 2
