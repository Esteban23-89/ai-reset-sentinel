"""Observed quota peaks and utilization. Pure transformations, no storage or I/O."""

from collections import defaultdict
from datetime import UTC, datetime, timedelta
from html import escape

PROVIDERS = ("antigravity", "codex", "claude")
DURATIONS = {"weekly": 168, "session": 5}
KINDS = {"weekly": "Semanal", "session": "5 h"}
MAX_COMPLETED = 120
FULL = 98
STATUS = {
    "full": "Aprovechado al 100 %",
    "waste_risk": "Riesgo de desperdicio",
    "underused": "A ritmo bajo",
    "on_track": "Buen ritmo",
}


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _items(value):
    return value if isinstance(value, (list, tuple)) else ()


def _text(value, limit=120):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in value[:limit]).split())


def _instant(value):
    try:
        if isinstance(value, str) and len(value) <= 64:
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime) and value.tzinfo:
            return value.astimezone(UTC).replace(microsecond=0)
    except (ValueError, OverflowError):
        pass
    return None


def _iso(value):
    return value.isoformat().replace("+00:00", "Z") if value else None


def _percent(value):
    if type(value) in (int, float) and 0 <= value <= 100:
        return round(float(value), 2)
    return None


def _identity(entry, key=None):
    parts = key.split("|") if isinstance(key, str) else []
    if len(parts) != 3:
        parts = ["", "", ""]
    provider = entry.get("provider", parts[0])
    account = _text(entry.get("account_id", parts[1]), 80)
    window = _text(entry.get("window_id", parts[2]), 80)
    kind = entry.get("kind")
    if (provider not in PROVIDERS or kind not in ("weekly", "session")
            or not account or not window or "|" in account or "|" in window):
        return None
    if key is not None and key != f"{provider}|{account}|{window}":
        return None
    return {
        "provider": provider, "account_id": account, "window_id": window, "kind": kind,
        "account_label": _text(entry.get("account_label")) or account,
        "window_label": _text(entry.get("window_label")) or window,
    }


def _observations(snapshot):
    for account in _items(_mapping(snapshot).get("accounts")):
        account = _mapping(account)
        for win in _items(account.get("windows")):
            win = _mapping(win)
            identity = _identity({
                "provider": account.get("provider"), "account_id": account.get("account_id"),
                "account_label": account.get("account_label"), "window_id": win.get("id"),
                "window_label": win.get("label"), "kind": win.get("kind"),
            })
            used = _percent(win.get("used_percent"))
            if identity and used is not None:
                key = "{provider}|{account_id}|{window_id}".format_map(identity)
                yield key, identity, used, _instant(win.get("resets_at"))


def _event_keys(events):
    """Accept CLI events, individual changes, slot keys and detect_quota_resets output."""
    if isinstance(events, dict):
        if "changes" in events or "slot_key" in events:
            events = [events]
        else:
            events = [change for group in events.values() for change in _items(group)]
    if isinstance(events, str):
        events = [events]
    if not isinstance(events, (list, tuple, set, frozenset)):
        return set()
    keys = set()
    for event in events:
        if isinstance(event, str):
            keys.add(event)
        elif isinstance(event, dict):
            for change in _items(event.get("changes", [event])):
                key = _mapping(change).get("slot_key")
                if isinstance(key, str):
                    keys.add(key)
    return keys


def _active(entries, *, latest=False):
    result = {}
    for key, value in _mapping(entries).items():
        entry = _mapping(value)
        identity = _identity(entry, key)
        used = _percent(entry.get("used_percent" if latest else "last_used_percent"))
        if not isinstance(key, str) or not identity or used is None:
            continue
        observed = _instant(entry.get("observed_at" if latest else "last_observed_at"))
        started = _instant(entry.get("started_at")) or observed
        count = entry.get("samples_count")
        result[key] = {
            **identity, "started_at": _iso(started), "last_observed_at": _iso(observed),
            "resets_at": _iso(_instant(entry.get("resets_at"))),
            "last_used_percent": used,
            "peak_used_percent": max(used, _percent(entry.get("peak_used_percent")) or 0),
            "samples_count": count if type(count) is int and 0 < count < 2**63 else 1,
        }
    return result


def _closed(identity, start, end, reset, peak, reason):
    return {
        **identity, "started_at": start, "ended_at": end, "cycle_reset_at": reset,
        "peak_used_percent": peak, "unused_percent": round(max(0.0, 100.0 - peak), 2),
        "reached_full": peak >= FULL, "close_reason": reason,
    }


def _completed(entries):
    # Recompute derived fields so corrupted totals never contaminate the averages.
    cycles = []
    for value in _items(entries)[-MAX_COMPLETED:]:
        entry = _mapping(value)
        identity = _identity(entry)
        peak = _percent(entry.get("peak_used_percent"))
        reason = entry.get("close_reason")
        end = _instant(entry.get("ended_at"))
        if identity and peak is not None and end and reason in ("scheduled_rollover", "early_reset"):
            cycles.append(_closed(identity, _iso(_instant(entry.get("started_at"))), _iso(end),
                                  _iso(_instant(entry.get("cycle_reset_at"))), peak, reason))
    return cycles


def _close_reason(previous, reset, used, now, detected):
    if detected:
        return "early_reset"
    old = _instant(previous["resets_at"])
    if old:
        if ((reset and reset - old > timedelta(minutes=10))
                or (now >= old and used < previous["peak_used_percent"])):
            return "scheduled_rollover"
        if reset == old and round(previous["last_used_percent"] - used, 2) >= 5:
            return "early_reset"
    return None


def update_cycles(previous_telemetry, snapshot, now, detected_events=()) -> dict:
    """Track one cycle per slot. Missing observations do not close a cycle."""
    previous = _mapping(previous_telemetry)
    active = _active(previous.get("active_cycles"))
    completed = _completed(previous.get("completed_cycles"))
    now = _instant(now)
    if now is None:
        return {"active_cycles": active, "completed_cycles": completed}
    stamp = _iso(now)
    detected = _event_keys(detected_events)
    for key, identity, used, reset in _observations(snapshot):
        cycle = active.get(key)
        if cycle:
            last = _instant(cycle["last_observed_at"])
            if last and now <= last:
                continue  # Protect peaks and closures against replays and stale snapshots.
            reason = _close_reason(cycle, reset, used, now, key in detected)
            if reason:
                completed.append(_closed(_identity(cycle), cycle["started_at"], stamp,
                                         cycle["resets_at"], cycle["peak_used_percent"], reason))
                cycle = None
        active[key] = {
            **identity, "started_at": (cycle and cycle["started_at"]) or stamp,
            "resets_at": _iso(reset) or (cycle and cycle["resets_at"]),
            "peak_used_percent": max(cycle["peak_used_percent"], used) if cycle else used,
            "last_used_percent": used, "last_observed_at": stamp,
            "samples_count": cycle["samples_count"] + 1 if cycle else 1,
        }
    return {"active_cycles": active, "completed_cycles": completed[-MAX_COMPLETED:]}


def _status(kind, used, free, hours, elapsed):
    if used >= FULL:
        return "full"
    if kind == "weekly" and hours is not None:
        if (hours <= 24 and free >= 25) or (hours <= 48 and free >= 50):
            return "waste_risk"
        if elapsed >= 40 and used + 20 < elapsed:
            return "underused"
    return "on_track"


def _current(cycle, now):
    kind = cycle["kind"]
    used = cycle["last_used_percent"]
    free = round(100 - used, 2)
    reset = _instant(cycle["resets_at"])
    hours = elapsed = None
    if reset:
        hours = max(0.0, (reset - now).total_seconds() / 3600)
        duration = DURATIONS[kind]
        elapsed = max(0.0, (duration - hours) / duration * 100)
    code = _status(kind, used, free, hours, elapsed)
    return {
        **_identity(cycle), "used_percent": used, "peak_used_percent": cycle["peak_used_percent"],
        "free_percent": free, "resets_at": cycle["resets_at"],
        "hours_left": round(hours, 4) if hours is not None else None,
        "elapsed_cycle_percent": round(elapsed, 2) if elapsed is not None else None,
        "status_code": code, "status_label": STATUS[code],
    }


def _summary(completed):
    groups = defaultdict(list)
    for cycle in completed:
        groups[cycle["provider"], cycle["kind"]].append(cycle)
    for provider in PROVIDERS:
        for kind in DURATIONS:
            group = groups.get((provider, kind))
            if group:
                count = len(group)
                yield {
                    "provider": provider, "kind": kind, "cycles_count": count,
                    "avg_used_percent": round(sum(c["peak_used_percent"] for c in group) / count, 2),
                    "avg_unused_percent": round(sum(c["unused_percent"] for c in group) / count, 2),
                    "full_cycles_count": sum(c["reached_full"] for c in group),
                    "waste_cycles_count": sum(c["unused_percent"] >= 25 for c in group),
                    "last_cycle": max(group, key=lambda c: c["ended_at"]),
                }


def _account_name(row):
    provider = _text(row.get("provider")).title()
    label = _text(row.get("account_label"))
    if label.casefold().startswith(provider.casefold()):
        return label
    return f"{provider} · {label}"


def _recommendations(rows):
    options = [r for r in rows if r["status_code"] != "full" and (r["hours_left"] or 0) > 0]
    options.sort(key=lambda r: (r["kind"] != "weekly", r["resets_at"], -r["free_percent"]))
    for i, row in enumerate(options[:4]):
        action = "Usa primero" if i == 0 else "Después, aprovecha"
        yield (f'{action} {_account_name(row)} '
               f'({row["window_label"]}). Queda {row["free_percent"]:g} % libre '
               f'y se renueva en {_remaining(row["hours_left"])}.')


def compute_utilization_report(quota_history, now) -> dict:
    """Return JSON-ready rows, with a read-only fallback for pre-telemetry history."""
    now = _instant(now) or datetime.now(UTC).replace(microsecond=0)
    history = _mapping(quota_history)
    data = _mapping(history.get("telemetry"))
    active = _active(data.get("active_cycles")) or _active(history.get("latest"), latest=True)
    rows = [_current(c, now) for c in active.values()]
    rows.sort(key=lambda r: (PROVIDERS.index(r["provider"]), r["account_label"].casefold(),
                             r["kind"] != "weekly", r["window_label"].casefold()))
    return {
        "generated_at": _iso(now), "active": rows,
        "summary": list(_summary(_completed(data.get("completed_cycles")))),
        "recommendations": list(_recommendations(rows)),
    }


def _remaining(hours):
    if type(hours) not in (int, float) or not 0 <= hours < 10**8:
        return "—"
    if hours == 0:
        return "Vencida"
    if hours < 1:
        return f"{max(1, round(hours * 60))} min"
    return f"{round(hours, 2):g} h"


def _pct(value):
    number = _percent(value)
    return f"{number:g} %" if number is not None else "—"


def _count(value):
    return str(value) if type(value) is int and 0 <= value <= MAX_COMPLETED else "—"


def _tables(report):
    """Yield shared display cells plus the badge code, never raw markup."""
    for kind, label in KINDS.items():
        rows = []
        for row in _items(report.get("active")):
            if not isinstance(row, dict) or row.get("kind") != kind:
                continue
            name = _account_name(row)
            code = _text(row.get("status_code"))
            cells = [name, _text(row.get("window_label")), _pct(row.get("used_percent")),
                     _pct(row.get("free_percent")), _pct(row.get("elapsed_cycle_percent")),
                     _remaining(row.get("hours_left")), STATUS.get(code, "Sin datos")]
            rows.append((cells, code))
        yield label, ["Cuenta", "Ventana", "Uso", "Libre", "Ciclo transcurrido", "Queda", "Ritmo"], rows

    rows = []
    for row in _items(report.get("summary")):
        if not isinstance(row, dict):
            continue
        cells = [_text(row.get("provider")).title(), KINDS.get(_text(row.get("kind")), "—"),
                 _count(row.get("cycles_count")), _pct(row.get("avg_used_percent")),
                 _pct(row.get("avg_unused_percent")), _count(row.get("full_cycles_count")),
                 _count(row.get("waste_cycles_count"))]
        rows.append((cells, None))
    yield "Ciclos cerrados", ["Proveedor", "Ventana", "Ciclos", "Uso medio", "Sin usar",
                              "≥98 % uso", "≥25 % libre"], rows


def _tips(report):
    return [text for value in _items(report.get("recommendations"))[:4]
            if (text := _text(value, 420))]


def render_utilization_text(report) -> str:
    report = _mapping(report)
    lines = ["Aprovechamiento de cuotas · " + (_text(report.get("generated_at")) or "Sin fecha")]
    for title, headers, rows in _tables(report):
        lines.extend(["", title])
        if not rows:
            lines.append("Sin datos todavía.")
            continue
        table = [headers] + [cells for cells, _ in rows]
        widths = [max(map(len, column)) for column in zip(*table)]
        for cells in table:
            lines.append("  ".join(c.ljust(w) for c, w in zip(cells, widths)).rstrip())
    if _items(report.get("summary")):
        lines.append("Uso calculado con el máximo observado en cada ciclo.")
    lines.extend(["", "Recomendaciones"])
    lines.extend(f"• {tip}" for tip in _tips(report) or ["Sin cuotas por priorizar."])
    return "\n".join(lines)


_STYLE = """<style>
.utilization .card{min-width:0;overflow:auto;background:#111827;color:#f3f4f6}
.utilization h4{margin:0 0 .5rem;font-size:.95rem}
.utilization table{width:100%;border-collapse:collapse;font-size:.83rem;font-variant-numeric:tabular-nums}
.utilization th,.utilization td{padding:.55rem .4rem;text-align:left;white-space:nowrap}
.utilization th{color:#aebdd1;font-weight:500}
.utilization td{border-top:1px solid #273449}
.utilization td:nth-child(-n+2){white-space:normal;overflow-wrap:anywhere;min-width:7rem}
.utilization ol{padding-left:1.3rem;margin:.4rem 0 0;overflow-wrap:anywhere}
.utilization li+li{margin-top:.45rem}
.utilization .sub{color:#aebdd1}
</style>"""


def render_utilization_html(report) -> str:
    report = _mapping(report)
    badges = {"full": "badge-reviewed", "on_track": "badge-reviewed",
              "underused": "badge-alta", "waste_risk": "badge-critica"}
    parts = [_STYLE, '<section class="utilization"><h3>Aprovechamiento de cuotas</h3>',
             '<div class="grid">']
    for title, headers, rows in _tables(report):
        parts.append(f'<article class="card"><h4>{escape(title)}</h4>')
        if rows:
            parts.append('<table><thead><tr>')
            parts.extend(f'<th scope="col">{escape(label)}</th>' for label in headers)
            parts.append('</tr></thead><tbody>')
            for cells, code in rows:
                values = [escape(cell) for cell in cells]
                if code in badges:
                    values[-1] = f'<span class="pill {badges[code]}">{values[-1]}</span>'
                parts.append('<tr>' + ''.join(f'<td>{value}</td>' for value in values) + '</tr>')
            parts.append('</tbody></table>')
            if title == "Ciclos cerrados":
                parts.append('<p class="sub">Uso calculado con el máximo observado en cada ciclo.</p>')
        else:
            parts.append('<p class="sub">Sin datos todavía.</p>')
        parts.append('</article>')
    parts.append('<article class="card"><h4>Recomendaciones</h4>')
    tips = _tips(report)
    if tips:
        parts.append('<ol>' + ''.join(f'<li>{escape(tip)}</li>' for tip in tips) + '</ol>')
    else:
        parts.append('<p class="sub">Sin cuotas por priorizar.</p>')
    parts.append('</article></div></section>')
    return ''.join(parts)
