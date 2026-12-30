"""Linux private state directory and cooperative single-writer lock."""
import fcntl
import html
import json
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import notifier, telemetry
from .parsers import clean

LIMIT = 1900000
FILES = {
    "state.json", "latest_alerts.json", "dashboard.html", "cc.json",
    ".lock", ".quota.lock", "reviewed_alerts.json", "quota_history.json",
}
FLAGS = os.O_NOFOLLOW | os.O_NONBLOCK


def directory(path):
    path = Path(path).absolute()
    fd = os.open("/", os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            if part == "..":
                raise ValueError("directorio inválido")
            try:
                os.mkdir(part, mode=0o700, dir_fd=fd)
            except FileExistsError:
                pass
            child = os.open(part, FLAGS | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        meta = os.fstat(fd)
        if meta.st_uid != os.getuid() or stat.S_IMODE(meta.st_mode) != 0o700:
            raise ValueError("se requiere directorio privado 0700")
        return fd
    except BaseException:
        os.close(fd)
        raise


def check(meta):
    if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1 or meta.st_uid != os.getuid():
        raise ValueError("archivo inseguro")


@contextmanager
def opened(root, name, create=False):
    if name not in FILES:
        raise ValueError("nombre inválido")
    try:
        check(os.stat(name, dir_fd=root, follow_symlinks=False))
    except FileNotFoundError:
        if not create:
            yield None
            return
    fd = os.open(name, FLAGS | (os.O_RDWR | os.O_CREAT if create else os.O_RDONLY),
                 0o600, dir_fd=root)
    try:
        check(os.fstat(fd))
        if create:
            os.fchmod(fd, 0o600)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def locked(path):
    root = directory(path)
    try:
        with opened(root, ".lock", True) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield root
    finally:
        os.close(root)


@contextmanager
def quota_locked(root, timeout=5.0):
    """Short lock for quota history. Accepts a state path or an already opened directory fd."""
    owned = not isinstance(root, int)
    fd = directory(root) if owned else root
    try:
        with opened(fd, ".quota.lock", True) as lock:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise
                    time.sleep(min(0.05, remaining))
            yield fd
    finally:
        if owned:
            os.close(fd)


def read(root, name="state.json"):
    with opened(root, name) as fd:
        if fd is None:
            return {}
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("estado demasiado grande")
        return json.loads(data)


def write(root, name, obj):
    data = (obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)).encode()
    if len(data) > LIMIT:
        raise ValueError("exportación demasiado grande")
    with opened(root, name):
        pass
    with tempfile.NamedTemporaryFile(dir=f"/proc/self/fd/{root}", delete=False) as out:
        tmp = os.path.basename(out.name)
        try:
            os.fchmod(out.fileno(), 0o600)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, name, src_dir_fd=root, dst_dir_fd=root)
            os.fsync(root)
        finally:
            try:
                os.unlink(tmp, dir_fd=root)
            except FileNotFoundError:
                pass


UPCOMING = "reinicio_global_inminente"
QUOTA_DETECTED = "reinicio_cuota_detectado"


def is_actionable(alert):
    """Alerts that must turn the tray red and stay on top until reviewed."""
    if not isinstance(alert, dict):
        return False
    cat = str(alert.get("categoria") or "").strip().lower()
    sev = str(alert.get("severity") or alert.get("urgencia") or "").strip().lower()
    if cat in (UPCOMING, QUOTA_DETECTED):
        return True
    if cat == "reinicio_global_reciente" and sev in ("critica", "alta"):
        return True
    return False


def reviewed(root):
    """Map of alert key to the deadline it had when the user reviewed it."""
    try:
        data = read(root, "reviewed_alerts.json").get("reviewed")
    except (OSError, ValueError, AttributeError):
        return {}
    return data if isinstance(data, dict) else {}


def is_reviewed(alert, marks):
    """A new deadline reopens the alert."""
    key = alert.get("key")
    return bool(key) and key in marks and marks[key] == alert.get("deadline_utc")


def mark_reviewed(root, keys):
    """Mark only the alerts the user was shown, if they are still current."""
    marks = reviewed(root)
    alerts = read(root, "latest_alerts.json").get("alerts") or []
    current = {a["key"]: a.get("deadline_utc") for a in alerts
               if a.get("key") in keys and is_actionable(a)}
    if not current:
        return 0
    for key, deadline in current.items():
        marks.pop(key, None)
        marks[key] = deadline
    write(root, "reviewed_alerts.json", {"reviewed": dict(list(marks.items())[-500:])})
    return len(current)


def _format_local_time(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        local = dt.astimezone(ZoneInfo("America/Santiago"))
        months = ("", "ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
        zone = "CLST" if local.dst() else "CLT"
        return f"{local.day:02d} {months[local.month]} {local.year} · {local.strftime('%H:%M')} {zone}"
    except Exception:
        return text


def _strip_tco(text):
    import re
    return re.sub(r"\s*https?://t\.co/\S+", "", str(text or "")).strip()


def _safe_href(url):
    text = str(url or "").strip()
    if text.startswith("https://") and not any(ch in text for ch in ' "\'<>\\\r\n\t'):
        return html.escape(text, quote=True)
    return ""


def _quote_label(url):
    text = str(url or "").strip()
    if "x.com/" in text or "twitter.com/" in text:
        parts = text.split("x.com/")[-1].split("twitter.com/")[-1].split("/")
        handle = parts[0] if parts and parts[0] and parts[0] != "i" else ""
        return f"Publicación original en X (@{handle})" if handle else "Publicación original en X (Twitter)"
    if "news.ycombinator.com" in text:
        return "Publicación en Hacker News"
    return "Texto citado de la fuente"


def _source_label(raw):
    text = str(raw or "").strip().lower()
    if text == "quota-monitor":
        return "Cuota local real"
    if text.startswith("airesetalert"):
        return "airesetalert.com"
    if text.startswith("geminireset"):
        return "geminireset.com"
    if text.startswith("hn-"):
        return "Hacker News"
    return str(raw or "fuente pública")


def _fmt_pct(value):
    text = f"{float(value):.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") + " %"


def _render_quota_changes(changes):
    if not changes:
        return ""
    rows = []
    for ch in changes[:6]:
        acc = html.escape(str(ch.get("account_label") or ch.get("account_id") or "Cuenta"))
        win = html.escape(str(ch.get("window_label") or ch.get("window_id") or "Cuota"))
        prev_u = _fmt_pct(ch.get("prev_used", 0))
        curr_u = _fmt_pct(ch.get("curr_used", 0))
        free = _fmt_pct(ch.get("curr_free", 100 - float(ch.get("curr_used", 0))))
        rows.append(
            f'<li><b>{acc}</b> · {win}: bajó de <b>{prev_u}</b> a <b>{curr_u}</b> gastado '
            f'<span class="free">({free} libre)</span></li>'
        )
    return f'<ul class="qchanges">{"".join(rows)}</ul>'


def _render_card(alert, *, is_history=False, is_reviewed=False):
    severity = str(alert.get("severity") or alert.get("urgencia") or "baja").lower()
    if severity not in {"critica", "alta", "media", "baja"}:
        severity = "baja"
    cat_raw = str(alert.get("categoria") or "").strip().lower()
    if is_reviewed:
        severity_cls = "reviewed"
        badge_text = "✓ REVISADO"
    elif is_history and severity in {"critica", "alta"}:
        severity_cls = "history"
        badge_text = "RECIENTE"
    elif cat_raw == QUOTA_DETECTED:
        severity_cls = "critica"
        badge_text = "CUOTA REAL"
    elif cat_raw == "reinicio_global_reciente" and alert.get("reset_stage") == "confirmed":
        severity_cls = "critica"
        badge_text = "CONFIRMADO"
    else:
        severity_cls = severity
        badge_text = "PRÓXIMO" if severity == "critica" else severity.upper()
    provider = html.escape(str(alert.get("provider") or "ai").upper())
    raw_title = _strip_tco(alert.get("title") or "Sin título")
    raw_summary = _strip_tco(alert.get("summary") or "")
    if raw_summary.lower() == raw_title.lower():
        raw_summary = ""
    title = html.escape(raw_title)
    summary = html.escape(raw_summary)
    cat_map = {
        "reinicio_global_inminente": "Reinicio anunciado",
        "reinicio_global_reciente": "Reinicio sin confirmar",
        "reinicio_cuota_detectado": "Reinicio confirmado en tu cuota",
        "bono_o_credito_gratis": "Bono / crédito gratis",
        "cambio_de_limite": "Cambio de límite",
        "rumor_o_pista": "Rumor comunitario",
        "incidente_o_noticia": "Estado / noticia",
    }
    if alert.get("categoria") in ("reinicio_global_inminente", "reinicio_global_reciente"):
        stage = alert.get("reset_stage")
        if stage == "confirmed":
            cat_map["reinicio_global_reciente"] = "Reinicio confirmado"
        elif stage == "rollout":
            cat_map[alert["categoria"]] = "Reinicio en despliegue"
        elif stage == "updated" and not is_history:
            cat_map["reinicio_global_inminente"] = "Nuevo plazo de reinicio"
    conf_map = {
        "alta": ("Fuente oficial", "conf-alta"),
        "media": ("Vía rastreador", "conf-media"),
        "baja": ("Rumor sin confirmar", "conf-baja"),
    }
    cat = html.escape(cat_map.get(cat_raw, cat_raw.replace("_", " ")))
    conf_raw = str(alert.get("confianza") or alert.get("confidence") or "media").strip().lower()
    if str(alert.get("verificacion") or "").lower() == "cuota_real":
        conf_label, conf_cls = "Cuota real", "conf-alta"
    else:
        conf_label, conf_cls = conf_map.get(conf_raw, ("Vía rastreador", "conf-media"))
    when_raw = _format_local_time(alert.get("published_at"))
    when = html.escape(str(when_raw or ""))
    source = html.escape(_source_label(alert.get("source")))
    href = _safe_href(alert.get("source_url") or alert.get("url"))
    link_html = f'<a class="btn" href="{href}" target="_blank" rel="noopener noreferrer">Abrir fuente ↗</a>' if href else ""
    quote_title = html.escape(_quote_label(alert.get("source_url") or alert.get("url")))
    qchanges_html = _render_quota_changes(alert.get("quota_changes") or [])
    summary_html = (
        f'<blockquote class="quote"><span class="quote-lbl">{quote_title}</span>“{summary}”</blockquote>'
        if summary and not qchanges_html else ""
    )
    deadline_html = f'<span class="deadline">Plazo estimado: {html.escape(str(alert["deadline_local"]))}</span>' if alert.get("deadline_local") else ""
    return (
        f'<article class="card sev-{severity_cls}">'
        f'<div class="card-top"><span class="pill prov">{provider}</span>'
        f'<span class="pill badge-{severity_cls}">{badge_text}</span>'
        f'<span class="pill muted">{cat}</span>'
        f'<span class="pill {conf_cls}">{conf_label}</span></div>'
        f'<h2>{title}</h2>'
        f'{deadline_html}'
        f'{qchanges_html}'
        f'{summary_html}'
        f'<div class="card-foot"><div class="chips">'
        f'<span class="chip">Fuente: {source}</span>'
        f'<span class="chip time">Publicado · {when}</span>'
        f'</div>{link_html}</div>'
        f'</article>'
    )


def _render_quota_history(quota_history):
    if not isinstance(quota_history, dict):
        return ""
    latest = quota_history.get("latest") or {}
    if not latest:
        return ""
    rows = []
    for key in sorted(latest.keys()):
        entry = latest[key]
        if not isinstance(entry, dict):
            continue
        prov = str(entry.get("provider") or "").lower()
        if prov not in ("antigravity", "claude"):
            continue
        acc = html.escape(str(entry.get("account_label") or entry.get("account_id") or ""))
        win = html.escape(str(entry.get("window_label") or entry.get("window_id") or ""))
        used = float(entry.get("used_percent", 0))
        free = max(0.0, round(100.0 - used, 2))
        reset = html.escape(_format_local_time(entry.get("resets_at")) or "—")
        rows.append(
            f'<tr><td><b>{acc}</b></td><td>{win}</td>'
            f'<td>{_fmt_pct(used)}</td><td class="free">{_fmt_pct(free)}</td><td>{reset}</td></tr>'
        )
    if not rows:
        return ""
    samples_count = len(quota_history.get("samples") or [])
    events_count = len(quota_history.get("events") or [])
    return (
        f'<details class="fold" open><summary>Cuotas vigiladas · Antigravity y Claude '
        f'({samples_count} muestras · {events_count} reinicios reales registrados)</summary>'
        '<table class="qtable"><thead><tr><th>Cuenta</th><th>Ventana</th>'
        '<th>Gastado</th><th>Libre</th><th>Próximo reinicio</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></details>'
    )


def _fmt_delay(seconds):
    if type(seconds) not in (int, float) or not 0 <= seconds < 10**8:
        return ""
    if seconds < 60:
        return f"{round(seconds, 1):g}".replace(".", ",") + " s"
    minutes, rest = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes} min {rest} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes} min"


def _render_reset_rounds(quota_history):
    """Detected resets by round: estimated time, accounts and how late the alert was."""
    if not isinstance(quota_history, dict):
        return ""
    rounds = {}
    events = quota_history.get("events")
    for index, event in enumerate(events if isinstance(events, list) else []):
        if not isinstance(event, dict) or not isinstance(event.get("changes"), list):
            continue
        key = str(event.get("provider")), str(event.get("round_id") or event.get("id") or index)
        rounds.setdefault(key, []).append(event)
    zone = ZoneInfo("America/Santiago")
    rows = []
    for (provider, _), group in rounds.items():
        when = notifier.estimated_time(group)
        accounts = ", ".join(a["name"] for a in notifier.round_accounts(group)) or "Sin dato"
        delays = [e["latency_seconds"] for e in group if _fmt_delay(e.get("latency_seconds"))]
        delay = "Sin dato"
        if delays:
            low, high = _fmt_delay(min(delays)), _fmt_delay(max(delays))
            delay = low if low == high else f"{low} a {high}"
        stamp = f"{when.astimezone(zone):%d/%m %H:%M}" if when else "Sin dato"
        cells = (stamp, notifier.provider_name(clean(provider, 24)), accounts, delay)
        rows.append((when.timestamp() if when else 0,
                     "".join(f"<td>{html.escape(cell)}</td>" for cell in cells)))
    if not rows:
        return ""
    rows.sort(key=lambda row: row[0], reverse=True)
    body = "".join(f"<tr>{cells}</tr>" for _, cells in rows[:10])
    return (
        '<section><h3>Reinicios detectados</h3><div class="card"><table class="qtable"><thead><tr>'
        '<th>Hora estimada</th><th>Proveedor</th><th>Cuentas de la ronda</th>'
        f'<th>Retraso del aviso</th></tr></thead><tbody>{body}</tbody></table></div></section>'
    )


def _dedupe_alerts(alerts):
    seen = {}
    rank = {"critica": 0, "alta": 1, "media": 2, "baja": 3}
    for alert in alerts:
        cat = str(alert.get("categoria") or "").strip().lower()
        if cat == QUOTA_DETECTED:
            dedupe_key = "quota:" + str(alert.get("key") or "")
            seen[dedupe_key] = alert
            continue
        prov = str(alert.get("provider") or "").strip().lower()
        pub = str(alert.get("published_at") or "").strip()
        if prov and len(pub) >= 16:
            # Same provider + same publication minute => same event (merges hero + timeline/legacy entries).
            dedupe_key = f"slot:{prov}:{pub[:16]}"
        else:
            dedupe_key = str(alert.get("source_url") or alert.get("url") or alert.get("key") or "")
        if not dedupe_key:
            dedupe_key = str(alert.get("title") or "") + "|" + pub
        prev = seen.get(dedupe_key)
        if prev is None:
            seen[dedupe_key] = alert
        else:
            # Prefer card that has a quote/summary and direct X link, then higher severity.
            def _score(a):
                has_summary = 1 if _strip_tco(a.get("summary") or "") else 0
                has_x = 1 if "x.com/" in str(a.get("source_url") or "") else 0
                sev = rank.get(str(a.get("severity") or "baja").lower(), 3)
                return (-has_summary, -has_x, sev)
            if _score(alert) < _score(prev):
                seen[dedupe_key] = alert
    return list(seen.values())


def dashboard(payload, marks=None, quota_history=None):
    marks = marks or {}
    alerts = _dedupe_alerts(list(payload.get("alerts") or []))
    upcoming = [a for a in alerts if is_actionable(a)]
    pending = [a for a in upcoming if not is_reviewed(a, marks)]
    history = [
        a for a in alerts
        if a not in upcoming and (
            str(a.get("categoria") or "").lower() in {"reinicio_global_reciente", "bono_o_credito_gratis"}
            or str(a.get("severity") or "").lower() in {"critica", "alta"}
        )
    ]
    other = [a for a in alerts if a not in upcoming and a not in history]
    rumors = [a for a in other if str(a.get("categoria") or "").lower() in {"rumor_o_pista", "incidente_o_noticia"}]
    info = [a for a in other if a not in rumors]
    generated = html.escape(_format_local_time(payload.get("generated_at")))
    upcoming_cards = "".join(_render_card(a, is_reviewed=is_reviewed(a, marks)) for a in upcoming) or '<div class="empty">Sin reinicios globales pendientes o anunciados por ahora.</div>'
    history_cards = "".join(_render_card(a, is_history=True) for a in history) or '<div class="empty">Sin avisos recientes.</div>'
    info_cards = "".join(_render_card(a) for a in info)
    rumor_cards = "".join(_render_card(a) for a in rumors)
    quota_section = _render_quota_history(quota_history)
    if quota_history:
        report = telemetry.compute_utilization_report(
            quota_history, payload.get("generated_at") or datetime.now(UTC))
        quota_section += telemetry.render_utilization_html(report)
    info_section = f'<section><h3>Cambios de límite y avisos ({len(info)})</h3><div class="grid">{info_cards}</div></section>' if info else ""
    rumor_section = f'<details class="fold"><summary>Rumores y noticias secundarias ({len(rumors)})</summary><div class="grid">{rumor_cards}</div></details>' if rumors else ""
    css = (
        ":root{--bg:#090d16;--panel:#111827;--line:#1f2937;--text:#f3f4f6;--muted:#94a3b8;"
        "--red:#ef4444;--amber:#f59e0b;--cyan:#38bdf8;--green:#22c55e;}"
        "*{box-sizing:border-box}"
        "body{margin:0;padding:28px 20px 60px;background:radial-gradient(circle at top right,#172554 0%,var(--bg) 42%);"
        "color:var(--text);font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;line-height:1.45;}"
        ".wrap{max-width:1040px;margin:0 auto;}"
        "header{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap;margin-bottom:22px;}"
        ".brand{display:flex;align-items:center;gap:12px;}"
        ".logo{width:38px;height:38px;border-radius:10px;background:#0f172a;border:1px solid rgba(239,68,68,.55);"
        "display:grid;place-items:center;font-weight:800;color:#ef4444;font-size:18px;}"
        "h1{margin:0;font-size:1.35rem;letter-spacing:-.02em;}"
        ".sub{margin:2px 0 0;color:var(--muted);font-size:.82rem;}"
        ".kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-bottom:24px;}"
        ".kpi{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px 16px;}"
        ".kpi b{display:block;font-size:1.55rem;line-height:1.1;margin-bottom:4px;}"
        ".kpi span{color:var(--muted);font-size:.8rem;}"
        ".kpi.hot{border-color:rgba(245,158,11,.6);}.kpi.hot b{color:#fcd34d;}"
        "h3{margin:22px 0 12px;font-size:.9rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);}"
        ".grid{display:grid;grid-template-columns:1fr;gap:12px;}"
        ".card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;}"
        ".card.sev-critica{border-color:rgba(239,68,68,.85);box-shadow:0 0 0 1px rgba(239,68,68,.2) inset;}"
        ".card.sev-alta{border-color:rgba(245,158,11,.75);}"
        ".card.sev-history{border-color:rgba(148,163,184,.25);opacity:.92;}"
        ".card.sev-reviewed{border-color:rgba(34,197,94,.4);}"
        ".badge-reviewed{background:rgba(34,197,94,.16);color:#86efac;}"
        ".logo.calm{border-color:rgba(34,197,94,.55);color:#22c55e;}"
        ".card-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;}"
        ".pill{font-size:.7rem;font-weight:700;padding:3px 9px;border-radius:999px;letter-spacing:.03em;}"
        ".prov{background:rgba(56,189,248,.14);color:#7dd3fc;text-transform:uppercase;}"
        ".badge-critica{background:rgba(239,68,68,.2);color:#fca5a5;}"
        ".badge-alta{background:rgba(245,158,11,.2);color:#fcd34d;}"
        ".badge-history{background:rgba(34,197,94,.16);color:#86efac;}"
        ".badge-media{background:rgba(148,163,184,.16);color:#cbd5e1;}"
        ".badge-baja{background:rgba(34,197,94,.14);color:#86efac;}"
        ".muted{background:#1e293b;color:var(--muted);font-weight:500;}"
        ".conf-alta{margin-left:auto;background:rgba(34,197,94,.16);color:#86efac;border:1px solid rgba(34,197,94,.35);}"
        ".conf-media{margin-left:auto;background:rgba(56,189,248,.12);color:#7dd3fc;border:1px solid rgba(56,189,248,.3);}"
        ".conf-baja{margin-left:auto;background:rgba(245,158,11,.14);color:#fcd34d;border:1px solid rgba(245,158,11,.35);}"
        "h2{margin:0 0 8px;font-size:1.08rem;font-weight:700;}"
        ".deadline{display:inline-block;margin:2px 0 8px;padding:3px 10px;border-radius:8px;background:rgba(245,158,11,.18);color:#fde68a;font-size:.82rem;font-weight:600;}"
        ".qchanges{margin:8px 0 12px;padding-left:18px;color:#e2e8f0;font-size:.9rem;}"
        ".qchanges li{margin:4px 0;}"
        ".free{color:#86efac;font-weight:600;}"
        ".qtable{width:100%;border-collapse:collapse;margin-top:10px;font-size:.84rem;}"
        ".qtable th,.qtable td{text-align:left;padding:7px 8px;border-bottom:1px solid var(--line);}"
        ".qtable th{color:var(--muted);font-weight:600;font-size:.76rem;text-transform:uppercase;}"
        ".quote{margin:8px 0 14px;padding:10px 14px;border-left:3px solid #38bdf8;background:rgba(15,23,42,.85);border-radius:0 10px 10px 0;color:#e2e8f0;font-size:.9rem;}"
        ".quote-lbl{display:block;font-size:.7rem;text-transform:uppercase;letter-spacing:.05em;color:#7dd3fc;font-weight:700;margin-bottom:4px;}"
        ".card-foot{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;}"
        ".chips{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}"
        ".chip{font-size:.8rem;color:#cbd5e1;background:#0f172a;border:1px solid #334155;border-radius:8px;padding:4px 10px;}"
        ".chip.time{color:#f8fafc;border-color:#475569;font-variant-numeric:tabular-nums;}"
        ".btn{color:#7dd3fc;text-decoration:none;font-weight:600;padding:5px 11px;border-radius:8px;border:1px solid rgba(56,189,248,.35);background:rgba(56,189,248,.08);}"
        ".btn:hover{background:rgba(56,189,248,.18);}"
        ".empty{padding:18px;border:1px dashed var(--line);border-radius:12px;color:var(--muted);font-size:.9rem;}"
        ".fold{margin-top:22px;background:rgba(17,24,39,.55);border:1px solid var(--line);border-radius:14px;padding:12px 16px;}"
        ".fold summary{cursor:pointer;color:var(--muted);font-weight:600;font-size:.88rem;}"
        ".fold .grid{margin-top:12px;}"
        "footer{margin-top:28px;color:var(--muted);font-size:.75rem;text-align:center;}"
    )
    return (
        '<!doctype html><html lang="es"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
        f'<title>AI Reset Sentinel</title><style>{css}</style></head>'
        '<body><div class="wrap">'
        f'<header><div class="brand"><div class="logo{"" if pending else " calm"}">◉</div><div>'
        '<h1>AI Reset Sentinel</h1>'
        f'<p class="sub">Solo lectura · actualizado {generated} · contenido externo no ejecutable</p>'
        '</div></div></header>'
        '<div class="kpis">'
        f'<div class="kpi{" hot" if pending else ""}"><b>{len(pending)}</b><span>Por revisar</span></div>'
        f'<div class="kpi"><b>{len(history)}</b><span>Avisos recientes</span></div>'
        f'<div class="kpi"><b>{len(rumors)}</b><span>Rumores y noticias</span></div>'
        f'<div class="kpi"><b>15m</b><span>Revisión de anuncios</span></div>'
        '</div>'
        f'<section><h3>Reinicios anunciados / confirmados ({len(upcoming)})</h3><div class="grid">{upcoming_cards}</div></section>'
        f'{_render_reset_rounds(quota_history)}'
        f'{quota_section}'
        f'<section><h3>Avisos recientes ({len(history)})</h3><div class="grid">{history_cards}</div></section>'
        f'{info_section}{rumor_section}'
        '<footer>AI Reset Sentinel · Sin cookies ni scraping evasivo</footer>'
        '</div></body></html>'
    )
