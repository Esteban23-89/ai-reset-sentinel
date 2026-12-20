import html
import json
import math
import os
import shutil
import subprocess

from .net import fetch
from .parsers import clean, instant


def minutes_left(alert, now):
    if alert.get("deadline_utc"):
        return (instant(alert["deadline_utc"]) - instant(now)).total_seconds() / 60
    return None


def due(alert, seen, reminded, now, used=None, before=120):
    if alert["urgencia"] not in ("critica", "alta"):
        return None
    left = minutes_left(alert, now)
    if alert["key"] not in seen:
        return "inicial"
    if (alert["key"] not in reminded and left is not None and 0 < left < before
            and (used is None or used < 100)):
        return "recordatorio"
    return None


def message(alert, now, used, reason):
    title = clean(f"{alert['provider']} · {reason} · {alert['title']}", 240)
    parts = [alert["etiqueta"], alert.get("quote") or alert["text"]]
    if used is not None:
        parts.append(f"Uso {used:g}% · saldo {100-used:g}%")
    left = minutes_left(alert, now)
    if left is not None:
        parts.append(alert["deadline_local"])
        if left > 0:
            parts.append(f"Quedan {math.ceil(left)} min para aprovechar el saldo")
    return title, clean(" · ".join(parts), 1800)


def notify(mode, title, body, critical=False, *, webhook=True):
    if mode == "none":
        return True
    title, body = clean(title, 240), clean(body, 1800)
    success = False
    if mode == "stdout":
        print(title, body, sep="\n")
        success = True
    if mode == "desktop" and (binary := shutil.which("notify-send")):
        try:
            result = subprocess.run(
                [binary, "--urgency=" + ("critical" if critical else "normal"),
                 "--app-name=AI Reset Sentinel", "--",
                 html.escape(title.replace("\\", "＼")), html.escape(body.replace("\\", "＼"))],
                shell=False, timeout=4, stdin=subprocess.DEVNULL,
                env={k: os.environ[k] for k in ("HOME", "PATH", "LANG", "DISPLAY", "WAYLAND_DISPLAY",
                     "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XAUTHORITY") if k in os.environ},
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            success = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    url = os.environ.get("AI_RESET_SENTINEL_WEBHOOK_URL") if webhook else None
    if url:
        try:
            fetch(url, payload=json.dumps({"title": title, "body": body}).encode(), timeout=4)
            success = True
        except Exception:
            pass
    return success
