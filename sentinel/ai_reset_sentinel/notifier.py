import html
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from zoneinfo import ZoneInfo

from .net import fetch
from .parsers import clean, instant

PROVIDER_NAMES = {"codex": "Codex", "antigravity": "Antigravity", "claude": "Claude"}
DESKTOP_ENV = ("HOME", "PATH", "LANG", "DISPLAY", "WAYLAND_DISPLAY",
               "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XAUTHORITY")
# KDE shows about eight body lines of roughly this width without scrolling.
VISIBLE_LINES = 8
LINE_WIDTH = 48


def minutes_left(alert, now):
    if alert.get("deadline_utc"):
        return (instant(alert["deadline_utc"]) - instant(now)).total_seconds() / 60
    return None


def is_critical(alert):
    """Confirmed resets, real quota resets, and imminent critical resets must stay pinned."""
    if alert.get("urgencia") == "critica":
        return True
    if alert.get("categoria") == "reinicio_cuota_detectado":
        return True
    if alert.get("categoria") == "reinicio_global_reciente" and alert.get("urgencia") == "alta":
        return True
    return False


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


def reset_stage(alert):
    if alert.get("categoria") == "reinicio_cuota_detectado":
        return "confirmed"
    if alert.get("phase") == "complete" or alert.get("completed"):
        return "confirmed"
    if str(alert.get("feed_category") or "").casefold() == "confirmed reset":
        return "confirmed"
    # Only explicit statements at the start of the source, never a countdown.
    text = clean(alert.get("quote") or alert.get("text") or alert.get("title"))
    if re.match(r"^(?:reset is rolling out now|despliegue del reinicio en curso)(?:[.!]|$)", text, re.I):
        return "rollout"
    if alert.get("deadline_utc") and re.match(
            r"^(?:new deadline|updated deadline|nuevo plazo|plazo actualizado)\s*:", text, re.I):
        return "updated"
    return "announced"


def _fmt_pct(value):
    text = f"{float(value):.1f}".rstrip("0").rstrip(".")
    return text.replace(".", ",") + " %"


def _short_account(label):
    text = clean(label, 64)
    if " · " in text:
        return text.split(" · ", 1)[1].strip()
    return text


def _window_es(label, kind):
    low = str(label or "").lower()
    if "gemini" in low and ("week" in low or kind == "weekly"):
        return "Gemini semanal"
    if "gemini" in low and ("5-hour" in low or "5h" in low or kind == "session"):
        return "Gemini 5 h"
    if ("claude & gpt" in low or "claude y gpt" in low) and ("week" in low or kind == "weekly"):
        return "Claude y GPT semanal"
    if ("claude & gpt" in low or "claude y gpt" in low) and ("5-hour" in low or "5h" in low or kind == "session"):
        return "Claude y GPT 5 h"
    if kind == "weekly" or "week" in low or "seven_day" in low:
        return "Cuota semanal"
    if kind == "session" or "5h" in low or "five_hour" in low or "session" in low:
        return "Cuota 5 h"
    return clean(label, 40) or "Cuota"


def _format_quota_changes(changes):
    lines = []
    coupled = set()
    for ch in changes[:6]:
        acc = _short_account(ch.get("account_label") or ch.get("account_id") or "Cuenta")
        win = _window_es(ch.get("window_label"), ch.get("kind"))
        account_id = ch.get("account_id") or acc
        if ch.get("coupled_with_session") or ch.get("anomaly_kind") == "coupled_wipe":
            if account_id not in coupled:
                lines.append(f"{acc} · Se vaciaron juntas la cuota semanal y la de 5 h.")
                coupled.add(account_id)
        if ch.get("anomaly_kind") == "early_reset":
            lines.append(f"{acc} · {win} · Reinicio anticipado antes de la fecha prevista.")
        lines.append(
            f"• {acc} · {win}: bajó de {_fmt_pct(ch['prev_used'])} a {_fmt_pct(ch['curr_used'])} "
            f"gastado ({_fmt_pct(ch['curr_free'])} libre)"
        )
    return lines


def _format_accounts_summary(accounts):
    """Concise Spanish summary of current weekly (or primary) quota per account."""
    if not accounts:
        return ""
    bits = []
    for acc in accounts[:4]:
        windows = acc.get("windows") or []
        chosen = [w for w in windows if w.get("kind") == "weekly"] or windows[:1]
        if not chosen:
            continue
        acc_name = _short_account(acc.get("account_label") or acc.get("account_id"))
        w_parts = [f"{_window_es(w.get('label'), w.get('kind'))} {_fmt_pct(100 - w['used_percent'])} libre"
                   for w in chosen[:2]]
        bits.append(f"{acc_name}: {', '.join(w_parts)}")
    return "Estado actual · " + " | ".join(bits) if bits else ""


def provider_name(provider):
    return PROVIDER_NAMES.get(str(provider), clean(provider, 24) or "IA")


def _account_display(change):
    label = clean(change.get("account_label") or change.get("account_id"), 120)
    number = re.search(r"\bCuenta (\d{1,4})\b", label)
    if number:
        return f"Cuenta {number[1]}"
    return _short_account(label)[:24].rstrip() or "Cuenta"


def _window_short(change):
    if change.get("kind") == "monthly":
        return "mensual"
    name = _window_es(change.get("window_label"), change.get("kind"))
    return {"Cuota semanal": "semanal", "Cuota 5 h": "5 h"}.get(name, name[:24])


def round_accounts(events):
    """Group the window changes of a round by account, merging repeated windows."""
    accounts = {}
    for event in events:
        for change in event.get("changes") or []:
            if not isinstance(change, dict):
                continue
            used = change.get("prev_used"), change.get("curr_used")
            if not all(type(v) in (int, float) and 0 <= v <= 100 for v in used):
                continue
            provider = str(change.get("provider") or event.get("provider") or "")
            account = str(change.get("account_id") or change.get("account_label") or "")
            entry = accounts.setdefault((provider, account), {
                "provider": provider, "name": _account_display(change), "windows": {}})
            window = str(change.get("window_id") or change.get("window_label") or change.get("kind") or "")
            previous = entry["windows"].get(window)
            entry["windows"][window] = {
                "name": _window_short(change), "kind": change.get("kind"),
                "prev": previous["prev"] if previous else used[0], "curr": used[1]}

    def order(entry):
        return entry["provider"], [int(p) if p.isdigit() else p
                                   for p in re.split(r"([0-9]{1,9})", entry["name"])]

    return sorted(accounts.values(), key=order)


def estimated_time(events):
    """Earliest reading of the new cycle; older events only carry observed_at."""
    found = []
    for event in events:
        for field in ("first_seen_at", "detected_at", "observed_at"):
            try:
                found.append(instant(event[field]))
                break
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
    return min(found, default=None)


def _rows(line):
    return max(1, math.ceil(len(line) / LINE_WIDTH))


def round_message(events, now, tz="America/Santiago"):
    """One short desktop message for all the accounts reset in the same round."""
    events = [e for e in events if isinstance(e, dict)]
    if not events:
        raise ValueError("ronda sin eventos")
    accounts = round_accounts(events)
    providers = {a["provider"] for a in accounts} or {str(events[0].get("provider") or "")}
    mixed = len(providers) > 1
    head = "Varias IA" if mixed else provider_name(next(iter(providers)))
    if not accounts:
        title = f"{head} · Cuota reiniciada"
    elif len(accounts) == 1:
        title = f"{head} · {accounts[0]['name']} reiniciada"
    else:
        title = f"{head} · {len(accounts)} cuentas reiniciadas"

    zone = ZoneInfo(tz)
    today = instant(now).astimezone(zone)
    when = (estimated_time(events) or today).astimezone(zone)
    first = f"Hacia {'la' if when.hour == 1 else 'las'} {when:%H:%M}"
    if when.date() != today.date():
        first += f" del {when:%d/%m}"

    lines = []
    for account in accounts:
        windows = sorted(account["windows"].values(),
                         key=lambda w: {"weekly": 0, "session": 1}.get(str(w["kind"]), 2))
        parts = [f"{w['name']} {_fmt_pct(w['prev'])} → {_fmt_pct(w['curr'])}" for w in windows]
        if len(parts) == 1:
            parts[0] = "solo " + parts[0]
        elif len(accounts) > 1 and len(parts) > 2:
            parts[2:] = [f"y {len(parts) - 2} más"]
        name = account["name"]
        if mixed:
            name = f"{provider_name(account['provider'])} {name}"
        lines.append(" · ".join([name, *parts]))

    # A single account may use all the room; several must leave space for the overflow line.
    if len(accounts) > 1 and sum(map(_rows, lines)) > VISIBLE_LINES - 1:
        room = VISIBLE_LINES - 2
        shown = 0
        for line in lines:
            if _rows(line) > room:
                break
            room -= _rows(line)
            shown += 1
        rest = [a["name"] for a in accounts[shown:]]
        more = f"Y {len(rest)} {'cuenta' if len(rest) == 1 else 'cuentas'} más: {', '.join(rest)}"
        if len(more) > LINE_WIDTH:
            more = more[:LINE_WIDTH - 1].rstrip(" ,") + "…"
        lines[shown:] = [more]
    return title, "\n".join([first, *lines])


def message(alert, now, used, reason, *, accounts=None):
    provider = PROVIDER_NAMES.get(alert["provider"], clean(alert["provider"], 32))
    category = alert["categoria"]
    left = minutes_left(alert, now)
    parts = []

    if category == "reinicio_cuota_detectado":
        corroborated = bool(alert.get("corroborated"))
        label = "Reinicio confirmado en tu cuota" if corroborated else "Reinicio de cuota detectado (sin anuncio)"
        parts.extend(_format_quota_changes(alert.get("quota_changes") or []))
        parts.append("Qué hacer: ya puedes usar la cuota recuperada.")
        parts.append(
            "Confirmado con tu cuota local y anuncio público"
            if corroborated else "Detectado en tu cuota local (sin anuncio público)"
        )
        return f"{provider} · {label}", "\n".join(parts)

    if category in ("reinicio_global_inminente", "reinicio_global_reciente"):
        stage = reset_stage(alert)
        if stage == "confirmed":
            label = "Reinicio confirmado"
            if alert["provider"] == "codex":
                parts.append("La fuente confirma el reinicio.")
            else:
                changes = alert.get("quota_changes") or []
                if changes:
                    parts.extend(_format_quota_changes(changes))
                else:
                    parts.append("La fuente confirma el reinicio. Revisa tu saldo.")
                    summary_line = _format_accounts_summary(accounts)
                    if summary_line:
                        parts.append(summary_line)
                parts.append(f"Qué hacer: ya puedes aprovechar la cuota renovada de {provider}.")
        else:
            expired = left is not None and left <= 0
            if stage == "rollout":
                label = "Reinicio en despliegue"
            elif expired:
                label = "Plazo vencido"
            elif reason == "recordatorio":
                label = "Recordatorio de reinicio"
            elif stage == "updated":
                label = "Nuevo plazo de reinicio"
            else:
                label = "Reinicio anunciado"
            deadline = clean(alert.get("deadline_local"), 72)
            date, _, clock = deadline.partition(" · ")
            when = f"{clock} · {date}" if clock else deadline
            if when:
                prefix = "Plazo anterior · " if expired else (
                    "Plazo actualizado · " if stage == "updated" else "Plazo estimado · ")
                parts.append(prefix + when)
            else:
                parts.append("Hora del reinicio por confirmar")

            status = []
            if left is not None and left > 0:
                hours, minutes = divmod(math.ceil(left), 60)
                duration = f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"
                status.append(f"En {duration}")
            if alert["provider"] != "codex" and type(used) in (int, float) and 0 <= used <= 100:
                status.append(f"{100-used:g} % de saldo")
            if status:
                parts.append(" · ".join(status))
            if alert["provider"] != "codex" and accounts:
                summary_line = _format_accounts_summary(accounts)
                if summary_line:
                    parts.append(summary_line)
                if not expired:
                    parts.append(f"Qué hacer: aprovecha tu cuota disponible de {provider} antes del reinicio.")
            if expired:
                parts.append("Reinicio pendiente de confirmar")
    else:
        label = "Créditos gratis" if category == "bono_o_credito_gratis" else "Aviso de cuota"
        detail = clean(re.sub(r"https?://\S+", "", clean(
            alert.get("quote") or alert.get("text") or alert.get("title"))), 121)
        if detail:
            parts.append(detail[:120].rstrip() + "…" if len(detail) > 120 else detail)

    if alert["source"].startswith("airesetalert-"):
        parts.append("Vía AI Reset Alert")
    elif alert["source"] == "geminireset-rss":
        parts.append("Vía Gemini Reset")
    return f"{provider} · {label}", "\n".join(parts)


def _write_chime(stream):
    """Two short tones with a soft attack and a fading tail."""
    rate = 22050
    frames = bytearray()
    for frequency in (880, 1175):
        for i in range(int(rate * 0.175)):
            t = i / rate
            envelope = min(1, t / 0.006) * (1 - t / 0.175) ** 2
            sample = int(8000 * envelope * math.sin(math.tau * frequency * t))
            frames.extend(struct.pack("<h", sample))
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(frames)


def play_sound(kind="reset"):
    """Try Linux desktop players within one three-second budget."""
    deadline = time.monotonic() + 3
    env = {k: os.environ[k] for k in ("HOME", "PATH", "XDG_RUNTIME_DIR",
           "DBUS_SESSION_BUS_ADDRESS", "PULSE_SERVER") if k in os.environ}

    def play(player, *args):
        binary = shutil.which(player)
        remaining = deadline - time.monotonic()
        if not binary or remaining <= 0:
            return False
        try:
            result = subprocess.run(
                [binary, *args], shell=False, timeout=remaining, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    players = ("pw-play", "paplay")
    folder = Path("/usr/share/sounds/freedesktop/stereo")
    for name in ("complete.oga", "bell.oga", "message-new-instant.oga"):
        path = folder / name
        if path.is_file():
            if any(play(player, str(path)) for player in players):
                return True
            break
    if play("canberra-gtk-play", "-i", "complete"):
        return True
    players += ("aplay",)
    if time.monotonic() >= deadline or not any(shutil.which(p) for p in players):
        return False
    try:
        # The context manager unlinks the private file even on player timeout.
        with tempfile.NamedTemporaryFile(suffix=".wav") as stream:
            _write_chime(stream)
            stream.flush()
            return any(play(player, stream.name) for player in players)
    except (OSError, wave.Error):
        return False


def _plain_text(title, body):
    lines = (clean(line, 1800) for line in body[:1800].split("\n"))
    return clean(title, 240), "\n".join(filter(None, lines))


def _desktop_command(binary, critical):
    cmd = [binary, "--urgency=" + ("critical" if critical else "normal"), "--app-name=AI Reset Sentinel"]
    if critical:
        cmd.append("--expire-time=0")
    return cmd


def _desktop_operands(title, body):
    return ["--", html.escape(title.replace("\\", "＼")), html.escape(body.replace("\\", "＼"))]


def _desktop_env():
    return {k: os.environ[k] for k in DESKTOP_ENV if k in os.environ}


def notify_desktop(title, body, *, critical=True, replace_id=None, sound=False):
    """Return the popup id, 0 if shown without a usable id, or None if it failed."""
    binary = shutil.which("notify-send")
    if not binary:
        return None
    title, body = _plain_text(title, body)
    base = _desktop_command(binary, critical)
    operands = _desktop_operands(title, body)
    extra = ["--print-id"]
    if type(replace_id) is int and 0 < replace_id < 2**32:
        extra.append(f"--replace-id={replace_id}")
    deadline = time.monotonic() + 4

    def send(options):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        try:
            return subprocess.run(
                [*base, *options, *operands], shell=False, timeout=remaining, env=_desktop_env(),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except (OSError, subprocess.TimeoutExpired):
            return None

    result = send(extra)
    if result is None:
        return None
    popup = 0
    if result.returncode == 0:
        text = (result.stdout or b"").strip()
        if text.isdigit() and len(text) <= 10 and int(text) < 2**32:
            popup = int(text)
    else:
        # Retry only when an old notify-send rejected the options, so nothing was shown.
        error = result.stderr or b""
        if b"print-id" not in error and b"replace-id" not in error:
            return None
        result = send([])
        if result is None or result.returncode != 0:
            return None
    if sound:
        play_sound("reset")
    return popup


def notify(mode, title, body, critical=False, *, webhook=True, dashboard=False, sound=False):
    if mode == "none":
        return True
    title, body = _plain_text(title, body)
    success = False
    if mode == "stdout":
        print(title, body, sep="\n")
        success = True
    if mode == "desktop" and (binary := shutil.which("notify-send")):
        if dashboard:
            body += "\nBandeja → Abrir dashboard"
        cmd = _desktop_command(binary, critical) + _desktop_operands(title, body)
        try:
            result = subprocess.run(
                cmd,
                shell=False, timeout=4, stdin=subprocess.DEVNULL,
                env=_desktop_env(),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            success = result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    if sound and mode == "desktop":
        play_sound("reset")
    url = os.environ.get("AI_RESET_SENTINEL_WEBHOOK_URL") if webhook else None
    if url:
        try:
            fetch(url, payload=json.dumps({"title": title, "body": body}).encode(), timeout=4)
            success = True
        except Exception:
            pass
    return success
