"""Linux private state directory and cooperative single-writer lock."""
import fcntl
import html
import json
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

LIMIT = 1900000
FILES = {"state.json", "latest_alerts.json", "dashboard.html", "cc.json", ".lock"}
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


def _safe_href(url):
    text = str(url or "").strip()
    if text.startswith("https://") and not any(ch in text for ch in ' "\'<>\\\r\n\t'):
        return html.escape(text, quote=True)
    return ""


def _render_card(alert):
    severity = str(alert.get("severity") or alert.get("urgencia") or "baja").lower()
    if severity not in {"critica", "alta", "media", "baja"}:
        severity = "baja"
    provider = html.escape(str(alert.get("provider") or "ai"))
    title = html.escape(str(alert.get("title") or "Sin título"))
    summary = html.escape(str(alert.get("summary") or "").strip())
    cat = html.escape(str(alert.get("categoria") or "").replace("_", " "))
    conf = html.escape(str(alert.get("confianza") or alert.get("confidence") or "media"))
    when = html.escape(str(alert.get("deadline_local") or alert.get("published_at") or ""))
    source = html.escape(str(alert.get("source") or ""))
    href = _safe_href(alert.get("source_url") or alert.get("url"))
    link_html = f'<a class="btn" href="{href}" target="_blank" rel="noopener noreferrer">Ver fuente ↗</a>' if href else ""
    summary_html = f'<p class="summary">{summary}</p>' if summary else ""
    deadline_html = f'<span class="deadline">Plazo: {html.escape(str(alert["deadline_local"]))}</span>' if alert.get("deadline_local") else ""
    return (
        f'<article class="card sev-{severity}">'
        f'<div class="card-top"><span class="pill prov">{provider}</span>'
        f'<span class="pill badge-{severity}">{severity.upper()}</span>'
        f'<span class="pill muted">{cat}</span>'
        f'<span class="conf">confianza: {conf}</span></div>'
        f'<h2>{title}</h2>'
        f'{deadline_html}'
        f'{summary_html}'
        f'<div class="card-foot"><small>{source} · {when}</small>{link_html}</div>'
        f'</article>'
    )


def dashboard(payload):
    alerts = list(payload.get("alerts") or [])
    resets = [a for a in alerts if str(a.get("categoria") or "") in {"reinicio_global_inminente", "reinicio_global_reciente"} or str(a.get("severity") or "").lower() in {"critica", "alta"}]
    other = [a for a in alerts if a not in resets]
    rumors = [a for a in other if str(a.get("categoria") or "") in {"rumor_o_pista", "incidente_o_noticia"}]
    info = [a for a in other if a not in rumors]
    generated = html.escape(str(payload.get("generated_at") or ""))
    reset_cards = "".join(_render_card(a) for a in resets) or '<div class="empty">Sin reinicios globales activos en este corte.</div>'
    info_cards = "".join(_render_card(a) for a in info)
    rumor_cards = "".join(_render_card(a) for a in rumors)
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
        ".kpi.hot{border-color:rgba(239,68,68,.55);}.kpi.hot b{color:#fca5a5;}"
        "h3{margin:22px 0 12px;font-size:.92rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);}"
        ".grid{display:grid;grid-template-columns:1fr;gap:12px;}"
        ".card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px 18px;}"
        ".card.sev-critica{border-color:rgba(239,68,68,.85);box-shadow:0 0 0 1px rgba(239,68,68,.2) inset;}"
        ".card.sev-alta{border-color:rgba(245,158,11,.7);}"
        ".card-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px;}"
        ".pill{font-size:.7rem;font-weight:700;padding:3px 9px;border-radius:999px;letter-spacing:.03em;}"
        ".prov{background:rgba(56,189,248,.14);color:#7dd3fc;text-transform:uppercase;}"
        ".badge-critica{background:rgba(239,68,68,.2);color:#fca5a5;}"
        ".badge-alta{background:rgba(245,158,11,.2);color:#fcd34d;}"
        ".badge-media{background:rgba(148,163,184,.16);color:#cbd5e1;}"
        ".badge-baja{background:rgba(34,197,94,.14);color:#86efac;}"
        ".muted{background:#1e293b;color:var(--muted);font-weight:500;}"
        ".conf{margin-left:auto;color:var(--muted);font-size:.72rem;}"
        "h2{margin:0 0 6px;font-size:1.05rem;font-weight:650;}"
        ".deadline{display:inline-block;margin:2px 0 8px;padding:3px 10px;border-radius:8px;background:rgba(239,68,68,.18);color:#fecaca;font-size:.82rem;font-weight:600;}"
        ".summary{margin:4px 0 12px;color:#cbd5e1;font-size:.88rem;white-space:pre-wrap;}"
        ".card-foot{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;color:var(--muted);font-size:.78rem;}"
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
        '<header><div class="brand"><div class="logo">◉</div><div>'
        '<h1>AI Reset Sentinel</h1>'
        f'<p class="sub">Solo lectura · actualizado {generated} · contenido externo no ejecutable</p>'
        '</div></div></header>'
        '<div class="kpis">'
        f'<div class="kpi hot"><b>{len(resets)}</b><span>Reinicios / Prioridad alta</span></div>'
        f'<div class="kpi"><b>{len(info)}</b><span>Cambios y avisos</span></div>'
        f'<div class="kpi"><b>{len(rumors)}</b><span>Rumores y noticias</span></div>'
        f'<div class="kpi"><b>15m</b><span>Frecuencia de chequeo</span></div>'
        '</div>'
        f'<section><h3>Reinicios globales y alertas prioritarias ({len(resets)})</h3><div class="grid">{reset_cards}</div></section>'
        f'{info_section}{rumor_section}'
        '<footer>AI Reset Sentinel · 0 MB RAM en reposo (systemd timer) · Sin cookies ni scraping evasivo</footer>'
        '</div></body></html>'
    )
