# Blueprint — Notificador seguro de Discord (webhook) y comparativa de canales

Documento de diseño listo para implementar. No contiene credenciales, webhooks reales, rutas privadas ni datos personales. Todo secreto se inyecta por variable de entorno o gestor de secretos.

## 1. Objetivo

Leer el `latest_alerts.json` público de `ai-reset-sentinel` y enviar a un canal de Discord un mensaje acotado por cada alerta nueva de severidad `critica` o `alta` (configurable). El notificador es un proceso de un solo sentido: **solo lee JSON público y hace `POST` a un webhook de Discord**. No recibe comandos, no escribe en servicios de IA y no almacena datos de usuarios.

## 2. Flujo

```
latest_alerts.json (HTTPS / espejo GitHub Pages)
        │
        ▼
[notifier] valida esquema ──► deduplica (estado local) ──► filtra severidad
        │
        ▼
[POST https://discord.com/api/webhooks/<id>/<token>]
  headers: Content-Type: application/json
  body: { embeds: [...], allowed_mentions: { "parse": [] } }
        │
        ├─ 2xx  → marcar como enviado
        ├─ 429  → esperar retry_after y reintentar (máx. N)
        └─ 4xx  → no reintentar (salvo 429), registrar error acotado
```

## 3. Contrato de entrada

Se reutiliza el esquema compartido descrito en `docs/ECOSYSTEM_AND_LAUNCH.md`:

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-12-19T12:00:00Z",
  "alerts": [
    {
      "id": "gemini-reset-2026-12-20",
      "provider": "gemini",
      "severity": "alta",
      "title": "Reinicio global de cuota Gemini",
      "summary": "Ventana de reinicio anunciada para el plan gratuito.",
      "plan": "free",
      "starts_at": "2026-12-20T00:00:00Z",
      "ends_at": "2026-12-21T00:00:00Z",
      "published_at": "2026-12-19T10:00:00Z",
      "source_url": "https://example.org/fuente-oficial",
      "source_type": "oficial",
      "confidence": "alta",
      "tags": ["cuota", "reset"]
    }
  ]
}
```

## 4. Seguridad del webhook

- **URL por entorno:** `DISCORD_WEBHOOK_URL` en variable de entorno o secret manager. Nunca en el repositorio, logs, capturas, issues ni mensajes de error.
- **Validación estricta:** aceptar solo `https://discord.com/api/webhooks/<id>/<token>` (o `https://discordapp.com/api/webhooks/...` si se necesita compatibilidad). Rechazar cualquier otro host, esquema, puerto, path, query o credenciales embebidas.
- **Token como secreto:** un webhook equivale a una contraseña de escritura en el canal. Rotarlo si se filtra. En CI usar `secrets.DISCORD_WEBHOOK_URL`, nunca `echo`.
- **Sin eco de la URL:** al registrar errores, redactar la URL. Registrar solo código HTTP, intento y longitud del cuerpo.
- **Permisos mínimos:** el webhook debe poder enviar mensajes en un único canal; no requiere administrador ni permisos de gestión.
- **TLS:** no desactivar verificación de certificados. No usar proxies no confiables.
- **Sin contenido ejecutable:** el notificador no interpreta HTML, markdown crudo ni enlaces `javascript:`. Solo acepta `http`/`https` en `source_url`.
- **Lectura remota:** el `latest_alerts.json` se descarga por HTTPS con timeout, límite de tamaño (2 MB) y `Accept: application/json`. Si el endpoint falla, no se envía nada y se registra el fallo.

## 5. Anti-mention y formato de embeds

- Incluir siempre:

```json
{ "allowed_mentions": { "parse": [] } }
```

Esto impide que `@everyone`, `@here`, roles o usuarios contenidos en títulos o resúmenes notifiquen accidentalmente.
- No usar `content` para texto libre. Todo el contenido va en `embeds`.
- Aplicar límites de Discord con truncado defensivo antes de enviar:
  - `title` ≤ 256 caracteres
  - `description` ≤ 4096
  - máximo 25 `fields`; nombre ≤ 256; valor ≤ 1024
  - `footer.text` ≤ 2048
  - `author.name` ≤ 256
  - suma de caracteres de todos los embeds del mensaje ≤ 6000
  - máximo 10 embeds por mensaje
- Colores por severidad: `critica` rojo, `alta` naranja, `media` azul, `baja` gris.
- Enlazar la fuente con `title` + `url` o `description` solo si `source_url` es `http`/`https`.
- Prefijo visible de procedencia: `[oficial]`, `[observado]` o `[rumor]`; mostrar también `confidence`.
- Escapar o eliminar caracteres de control y normalizar espacios en todas las cadenas.

## 6. Rate limit y reintentos

- Discord limita por webhook (referencia pública: del orden de 30 peticiones por minuto; verifica límites vigentes). Agrupar alertas: un solo `POST` con varios embeds cuando haya más de una alerta nueva.
- Ante `429 Too Many Requests`: leer `retry_after` (segundos) del cuerpo o cabecera `Retry-After`, esperar con un mínimo de 1 s y reintentar como máximo 3 veces.
- Ante `5xx` o error de red: backoff exponencial con jitter (1 s, 2 s, 4 s; máximo 3 intentos).
- Ante `400`/`401`/`403`/`404`: no reintentar; registrar y salir con código distinto de cero.
- Límite duro de tiempo total por ejecución (por ejemplo 60 s) para no bloquear el planificador.

## 7. Deduplicación y estado

- Clave de deduplicación: `id|starts_at`.
- Estado en un archivo JSON local (ruta configurable) o en SQLite si el proyecto ya lo usa. Escritura atómica: escribir a temporal en el mismo directorio y renombrar.
- Solo se marca como enviado tras un `2xx`. Si el proceso muere tras el `2xx` y antes de guardar, puede repetirse una notificación; es preferible a perderla.
- Retención: eliminar claves con más de 30 días o cuando superen 2000 entradas.

## 8. Implementación de referencia (Python, solo biblioteca estándar)

Variables:

| Variable | Obligatoria | Descripción |
|---|---|---|
| `DISCORD_WEBHOOK_URL` | Sí | Webhook de Discord validado |
| `SENTINEL_JSON_URL` | Sí | Endpoint HTTPS del `latest_alerts.json` |
| `SENTINEL_STATE_PATH` | No | Ruta del estado (por defecto `state/discord_seen.json`) |
| `SENTINEL_MIN_SEVERITY` | No | `critica` (solo crítica) o `alta` (crítica y alta; por defecto `alta`) |
| `SENTINEL_DRY_RUN` | No | `1` para imprimir sin enviar |

```python
#!/usr/bin/env python3
"""Notificador read-only de ai-reset-sentinel hacia un webhook de Discord."""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

WEBHOOK_RE = re.compile(
    r"^https://(?:discord|discordapp)\.com/api/webhooks/(\d+)/([A-Za-z0-9_-]+)$"
)
SEVERITY_ORDER = ["critica", "alta", "media", "baja"]
COLORS = {"critica": 0xFF4D5E, "alta": 0xFF8A3D, "media": 0x4DA3FF, "baja": 0x6B768F}
MAX_JSON_BYTES = 2 * 1024 * 1024
TIMEOUT_S = 15


def clean(value, limit):
    if not isinstance(value, str):
        return ""
    value = re.sub(r"[\x00-\x1f\x7f]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    return value[:limit]


def is_http_url(value):
    return (
        isinstance(value, str)
        and len(value) <= 2048
        and re.match(r"^https?://", value) is not None
    )


def validate_webhook(url):
    if not isinstance(url, str) or WEBHOOK_RE.match(url) is None:
        raise ValueError("DISCORD_WEBHOOK_URL no tiene el formato oficial esperado")
    return url


def fetch_payload(url):
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "User-Agent": "ai-reset-sentinel/0.1"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        raw = response.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError("Respuesta JSON demasiado grande")
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("alerts"), list):
        raise ValueError("Esquema invalido: falta alerts[]")
    return data


def normalize_alert(raw):
    if not isinstance(raw, dict):
        return None
    title = clean(raw.get("title"), 180)
    if not title:
        return None
    severity = clean(raw.get("severity"), 16).lower()
    if severity not in SEVERITY_ORDER:
        severity = "baja"
    alert_id = clean(raw.get("id"), 120) or "sin-id"
    return {
        "id": alert_id,
        "provider": clean(raw.get("provider"), 40).lower() or "other",
        "severity": severity,
        "title": title,
        "summary": clean(raw.get("summary"), 600),
        "plan": clean(raw.get("plan"), 40),
        "starts_at": clean(raw.get("starts_at"), 40),
        "ends_at": clean(raw.get("ends_at"), 40),
        "published_at": clean(raw.get("published_at"), 40),
        "source_url": raw.get("source_url") if is_http_url(raw.get("source_url")) else "",
        "source_type": clean(raw.get("source_type"), 16).lower() or "otro",
        "confidence": clean(raw.get("confidence"), 16).lower() or "baja",
    }


def should_notify(alert, min_severity):
    if min_severity == "critica":
        return alert["severity"] == "critica"
    return alert["severity"] in ("critica", "alta")


def build_embed(alert):
    badge = alert["severity"].upper()
    origin = "[" + alert["source_type"] + "]"
    embed = {
        "title": (badge + " " + origin + " " + alert["title"])[:256],
        "color": COLORS.get(alert["severity"], COLORS["baja"]),
        "description": alert["summary"][:4096] or alert["title"],
        "fields": [],
        "footer": {"text": "ai-reset-sentinel · solo lectura"},
    }
    if alert["source_url"]:
        embed["url"] = alert["source_url"]
    if alert["provider"]:
        embed["fields"].append(
            {"name": "Proveedor", "value": alert["provider"][:1024], "inline": True}
        )
    if alert["plan"]:
        embed["fields"].append(
            {"name": "Plan", "value": alert["plan"][:1024], "inline": True}
        )
    embed["fields"].append(
        {"name": "Confianza", "value": alert["confidence"][:1024], "inline": True}
    )
    if alert["starts_at"]:
        embed["fields"].append(
            {"name": "Inicio", "value": alert["starts_at"][:1024], "inline": True}
        )
    return embed


def post_discord(webhook_url, embeds):
    body = json.dumps(
        {"embeds": embeds[:10], "allowed_mentions": {"parse": []}},
        ensure_ascii=True,
    ).encode("utf-8")
    request = urllib.request.Request(
        webhook_url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": "ai-reset-sentinel/0.1",
        },
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                if 200 <= response.status < 300:
                    return True
        except urllib.error.HTTPError as error:
            if error.code == 429:
                try:
                    retry_after = float(json.loads(error.read()).get("retry_after", 1))
                except Exception:
                    retry_after = 1.0
                time.sleep(max(1.0, min(retry_after, 30.0)))
                continue
            if error.code >= 500 and attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError("Discord respondio HTTP " + str(error.code)) from None
        except urllib.error.URLError:
            if attempt < 3:
                time.sleep(2 ** attempt)
                continue
            raise RuntimeError("Fallo de red hacia Discord") from None
    raise RuntimeError("Reintentos agotados hacia Discord")


def load_state(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        return {}
    now = time.time()
    return {
        key: stamp
        for key, stamp in data.items()
        if isinstance(stamp, (int, float)) and now - stamp < 30 * 86400
    }


def save_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, path)


def main():
    webhook = validate_webhook(os.environ.get("DISCORD_WEBHOOK_URL", "").strip())
    json_url = os.environ.get("SENTINEL_JSON_URL", "").strip()
    if not is_http_url(json_url):
        raise ValueError("SENTINEL_JSON_URL debe ser una URL http/https")
    min_severity = os.environ.get("SENTINEL_MIN_SEVERITY", "alta").strip().lower()
    if min_severity not in ("critica", "alta"):
        raise ValueError("SENTINEL_MIN_SEVERITY debe ser 'critica' o 'alta'")
    dry_run = os.environ.get("SENTINEL_DRY_RUN", "") == "1"
    state_path = Path(os.environ.get("SENTINEL_STATE_PATH", "state/discord_seen.json"))

    payload = fetch_payload(json_url)
    state = load_state(state_path)
    pending = []
    for raw in payload["alerts"][:200]:
        alert = normalize_alert(raw)
        if alert is None or not should_notify(alert, min_severity):
            continue
        key = alert["id"] + "|" + alert["starts_at"]
        if key in state:
            continue
        pending.append((key, alert))

    if not pending:
        print("Sin alertas nuevas que notificar.")
        return 0

    for start in range(0, len(pending), 10):
        batch = pending[start : start + 10]
        embeds = [build_embed(alert) for _, alert in batch]
        if dry_run:
            print(json.dumps({"embeds": embeds, "allowed_mentions": {"parse": []}}))
        else:
            post_discord(webhook, embeds)
        now = time.time()
        for key, _ in batch:
            state[key] = now

    if not dry_run:
        save_state(state_path, state)
    print("Notificadas " + str(len(pending)) + " alertas.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print("Error: " + type(error).__name__, file=sys.stderr)
        sys.exit(1)
```

Notas de implementación:

- `DISCORD_WEBHOOK_URL` se valida contra una expresión regular estricta; los errores no imprimen la URL.
- `allowed_mentions: {"parse": []}` se envía siempre.
- Los embeds se construyen con cadenas ya saneadas y truncadas.
- El estado solo se guarda después de un `2xx`.
- `SENTINEL_DRY_RUN=1` permite revisar el JSON sin tocar Discord.

> Nota de integración con el daemon: su aviso genérico usa `AI_RESET_SENTINEL_WEBHOOK_URL` y envía `{"title", "body"}`, un formato pensado para webhooks genéricos. No apuntes esa variable directamente a un webhook de Discord: Discord espera `content` o `embeds` y rechazará un cuerpo vacío. Usa este notificador dedicado (o un adaptador) para Discord, de modo que se apliquen `allowed_mentions`, embeds acotados y reintentos.

## 9. Programación

- **systemd (usuario):** servicio `Type=oneshot` + timer de 15 minutos con `Persistent=true` y `RandomizedDelaySec=60`.
- **cron:** `*/15 * * * *` con salida redirigida a un registro acotado.
- **GitHub Actions:** job programado (`schedule`) que descarga el JSON publicado por Pages y envía al webhook usando `secrets.DISCORD_WEBHOOK_URL`. Evitar ejecuciones solapadas con `concurrency`.

## 10. Pruebas recomendadas

1. `SENTINEL_DRY_RUN=1` con un fixture local: verificar embeds, truncado y anti-mention.
2. Fixture con `title` conteniendo `@everyone` y `@here`: confirmar que no se genera mención.
3. Respuesta simulada `429` con `retry_after`: confirmar espera y reintento.
4. Ejecución doble con el mismo JSON: confirmar que la segunda no envía nada.
5. URL de webhook inválida (otro host, `http`, con query): confirmar rechazo antes de cualquier red.

## 11. Alternativas y comparativa para notificaciones

### 11.1 WhatsApp — usar solo la Cloud API oficial de Meta

**Prohibido como opción principal:** automatizar WhatsApp Web con navegador, cookies, clientes no oficiales o librerías de scraping. Viola los términos de servicio, expone la cuenta a bloqueo permanente y maneja sesiones y datos personales sin necesidad.

**Vía oficial: WhatsApp Business Cloud API (Meta).**

| Aspecto | Detalle |
|---|---|
| Titularidad | API oficial de Meta para empresas |
| Requisitos | Cuenta de Meta Business, app en Meta for Developers, número de teléfono dedicado, verificación de negocio, token de acceso |
| Mensajes iniciados por el bot | Deben usar **plantillas aprobadas** (categoría *utility* o *marketing*); el texto libre iniciado por el negocio no está permitido |
| Ventana de servicio | Si el usuario responde, se abre una ventana de 24 h para mensajes de servicio |
| Coste | Varía por país y por categoría de conversación/plantilla; los mensajes de servicio dentro de la ventana suelen ser gratuitos y las plantillas tienen tarifa. Consultar la tarifa vigente de Meta antes de presupuestar |
| Privacidad | Meta procesa los mensajes; hay que informar y obtener consentimiento (*opt-in*) del destinatario |
| Mantenimiento | Alto: revisión de plantillas, verificación, rotación de tokens, monitorización de calidad y webhooks |
| Webhook entrante | Requiere HTTPS público con verificación de firma para recibir estados/respuestas; no es necesario para un envío unidireccional simple |
| Viabilidad para este proyecto | Baja como canal por defecto; útil solo si existe una comunidad que pide avisos por WhatsApp y acepta el coste y el opt-in |

Plantilla *utility* de ejemplo (contenido orientativo, sujeta a aprobación):

```
Nombre: reset_cuota_ia_aviso
Categoría: UTILITY
Idioma: es
Cuerpo:
Aviso de reinicio de cuota {{1}}: empieza {{2}} y termina {{3}}. Fuente: {{4}}. Mensaje informativo, verifica en la fuente oficial.
```

Enviar con `POST https://graph.facebook.com/v20.0/<PHONE_NUMBER_ID>/messages` usando token en variable de entorno. No incluir teléfonos ni tokens en el repositorio.

### 11.2 Telegram Bot API (oficial y gratuita)

| Aspecto | Detalle |
|---|---|
| Creación | Bot con `@BotFather`; token en variable de entorno |
| Envío | `POST https://api.telegram.org/bot<TOKEN>/sendMessage` con `chat_id`, `text`, `disable_web_page_preview` |
| Coste | Gratuito |
| Privacidad | Los mensajes pasan por servidores de Telegram; el bot solo necesita un `chat_id` de canal o grupo |
| Mantenimiento | Bajo; sin revisión de plantillas ni verificación empresarial |
| Límites | Evitar ráfagas; usar un mensaje por lote de alertas y respetar límites por chat |
| Viabilidad | Alta para comunidad y usuarios técnicos; buena alternativa principal junto a Discord |

### 11.3 ntfy.sh / ntfy autoalojado

| Aspecto | Detalle |
|---|---|
| Modelo | Publicación por tema (`POST https://ntfy.sh/<tema>`) o instancia propia |
| Coste | Gratuito en el servicio público; autoalojado sin coste de terceros |
| Privacidad | En el servicio público el tema es el secreto; para datos sensibles, autoalojar. No enviar información personal |
| Apps | Android/iOS/escritorio y web |
| Mantenimiento | Muy bajo; ideal para un único operador y pruebas |
| Límites | Usar temas largos y aleatorios; no publicar en temas adivinables |
| Viabilidad | Alta como canal personal o de bajo volumen |

### 11.4 Resumen de decisión

| Canal | Coste | Mantenimiento | Privacidad | Riesgo de bloqueo | Prioridad recomendada |
|---|---|---|---|---|---|
| Discord webhook | Gratis | Bajo | Medio (canal privado del servidor) | Bajo si se respetan límites | 1 |
| Telegram Bot API | Gratis | Bajo | Medio | Bajo | 2 |
| ntfy autoalojado | Gratis (infra propia) | Bajo | Alto (control propio) | Muy bajo | 3 |
| WhatsApp Cloud API oficial | Pago variable | Alto | Medio (Meta) | Bajo usando solo la API oficial | 4 (solo con opt-in y caso de negocio claro) |
| WhatsApp Web no oficial | — | — | Bajo | Muy alto | No usar |

Recomendación: implementar primero el webhook de Discord y el bot de Telegram (ambos oficiales, gratuitos y simples), ofrecer ntfy como alternativa autoalojada, y dejar WhatsApp Cloud API como integración opcional condicionada a consentimiento explícito y presupuesto aprobado.
