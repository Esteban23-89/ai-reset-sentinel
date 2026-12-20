# AI Reset Sentinel

[![Versión v0.2.0](https://img.shields.io/badge/Versi%C3%B3n-v0.2.0-blue.svg)](#instalaci%C3%B3n-f%C3%A1cil)
[![Python 3.11+ stdlib](https://img.shields.io/badge/Python-3.11%2B%20stdlib-3776AB?logo=python&logoColor=white)](#instalaci%C3%B3n-en-3-pasos-linux--systemd)
[![0 MB RAM en reposo](https://img.shields.io/badge/RAM%20en%20reposo-0%20MB-2ea44f)](#instalaci%C3%B3n-en-3-pasos-linux--systemd)
[![Solo lectura](https://img.shields.io/badge/Seguridad-Solo%20lectura-0A66C2)](#garant%C3%ADa-de-seguridad-de-solo-lectura)
[![Licencia MIT](https://img.shields.io/badge/Licencia-MIT-yellow.svg)](LICENSE)

**Centinela local, ligero y de solo lectura que detecta reinicios globales de cuota y anuncios oficiales de créditos gratuitos de Google Gemini / Antigravity, OpenAI Codex / ChatGPT y Anthropic Claude, convierte automáticamente `PST`/`PDT`/`PT`/`UTC` a tu hora local y te avisa mediante notificaciones nativas de escritorio.**

---

## ¿Qué hace? · ¿Qué NO hace?

| ✅ Sí hace | ❌ NO hace |
| --- | --- |
| **Solo lee páginas públicas de internet**: blogs, páginas de estado, releases, rastreadores públicos y señales comunitarias abiertas. | **No pide contraseñas, cookies ni tokens**: nunca inicia sesión en Google, OpenAI, Anthropic ni en ninguna red social. |
| Convierte horas `PST`/`PDT`/`PT`/`UTC` a **tu hora local** y te avisa con una **notificación de escritorio**. | **No envía tus datos a ningún lado**: todo se guarda en tu equipo. Solo sale a internet la consulta a fuentes públicas (y el webhook únicamente si tú lo configuras). |
| Corre cada 15 minutos con un temporizador del sistema (**0 MB de RAM en reposo**): arranca, revisa, avisa y termina. | **No modifica cuentas**, no compra ni paga nada, no evita captchas y no usa scraping con sesión. |
| Es **ligero y gratuito**: Python estándar, sin dependencias externas y licencia MIT. | **No inventa datos**: cada alerta muestra su fuente y su nivel de confianza; un rumor no se presenta como confirmado. |

## Instalación fácil

### Linux (recomendado, un solo comando)

```bash
git clone https://github.com/<tu-usuario>/ai-reset-sentinel.git
cd ai-reset-sentinel
./install.sh
```

`./install.sh` **no usa `sudo`**. Instala el comando en `~/.local/bin`, copia las unidades de `systemd --user`, activa el temporizador de 15 minutos, añade el icono SVG y el acceso directo en **Utilidades**, y añade el icono de bandeja si tienes `gi` + `AyatanaAppIndicator3` (opcional).

- Desinstalar todo: `./install.sh --uninstall`
- Instalar sin activar el temporizador: `./install.sh --no-autostart`
- Ayuda: `./install.sh --help`

### Windows (ejecutable `.exe`)

1. Abre la pestaña **Releases** del repositorio y descarga `ai-reset-sentinel.exe`.
2. Ejecútalo desde la terminal, por ejemplo: `ai-reset-sentinel.exe check --dry-run --notify stdout`.

> **Aviso honesto:** si todavía no ves ninguna Release publicada, es porque aún no existe una release oficial. El `.exe` se compila automáticamente con GitHub Actions en la pestaña **Actions** (workflow *Build Windows executable*, artefacto `ai-reset-sentinel-windows`) al empujar una etiqueta `v*` o al lanzarlo a mano. También puedes usarlo ya con Python 3.11+:
>
> ```powershell
> python -m pip install --user ./sentinel
> ai-reset-sentinel check --dry-run --notify stdout
> ```

### Chrome / Edge (extensión gratuita, sin pasar por la Chrome Web Store)

No hace falta pagar ni publicar nada en la tienda: la extensión vive en la carpeta [`extension/`](extension/) del repositorio.

1. Descarga o clona este repositorio.
2. Abre `chrome://extensions` (o `edge://extensions`) y activa **Modo de desarrollador**.
3. Pulsa **Cargar descomprimida** y elige la carpeta `extension/`.
4. Abre el icono de la extensión, pega la URL HTTPS de tu `latest_alerts.json` y pulsa **Guardar** y **Comprobar ahora**.

Más detalle en [`extension/README.md`](extension/README.md).

---

## ¿Por qué nació `ai-reset-sentinel`?

Los proveedores de IA suelen anunciar reinicios extraordinarios de cuota, *reset cards* o créditos gratuitos con ventanas cortas —a veces de apenas unas horas— en blogs, páginas de estado, releases o hilos públicos, casi siempre expresados en **hora del Pacífico (`PST`/`PDT`/`PT`)** y **sin notificaciones push**.

Si trabajas en otra zona horaria (por ejemplo, Latinoamérica o Europa), el patrón se repite:
1. Un proveedor anuncia *"reseteamos límites hoy a las 5:00 PM PST"* o libera una ventana de uso extra.
2. Sin alerta push ni conversión automática de huso horario (incluyendo cambios de horario de verano `PST` ↔ `PDT`), te enteras al día siguiente cuando el saldo que aún te quedaba antes del reinicio —o el bono— ya expiró.

**`ai-reset-sentinel`** resuelve exactamente ese problema sin comprometer tu privacidad ni consumir recursos en segundo plano:
- Consulta únicamente **fuentes públicas abiertas** cada 15 minutos con `systemd --user` (**0 MB de RAM en reposo**).
- Detecta fechas y horas límite (`today/hoy`, `tomorrow/mañana`, `PST`, `PDT`, `PT`, `UTC`, `EST`, `EDT`, etc.) y las convierte a tu **zona horaria local** con `zoneinfo`.
- Emite una **alerta inicial** al detectar el anuncio y un **recordatorio previo al cierre** (*"Quedan X min para aprovechar el saldo"*) antes de que se reinicie tu cuota.

---

## Arquitectura

```mermaid
flowchart LR
    S1["Fuentes oficiales (Status Atom, Releases, Blogs)"] --> T["systemd --user Timer (cada 15 min · 0 MB RAM en reposo)"]
    S2["Rastreadores públicos (airesetalert, geminireset)"] --> T
    S3["Comunidad (HN Algolia API · señal secundaria)"] --> T

    T --> C["sentinel (Python 3.11+ stdlib · HTTPS directo anti-SSRF)"]
    C --> P["Parser y zona horaria (PST/PDT/PT/UTC -> hora local)"]
    P --> D["Clasificador y deduplicación (state.json · confianza)"]
    Q["Puente opcional de uso local (solo loopback 127.0.0.1)"] -.-> D

    D --> O1["Notificación nativa (notify-send · inicial + recordatorio)"]
    D --> O2["Salida JSON y tablero offline (latest_alerts.json · dashboard.html)"]
    D --> O3["Webhook opcional (AI_RESET_SENTINEL_WEBHOOK_URL)"]
    O2 -.-> E["Extensión MV3 (extension/) y conectores (bots/)"]
```

---

## Características principales

| Característica | Detalle |
| --- | --- |
| **0 MB RAM en reposo** | Servicio `systemd --user` de tipo `Type=oneshot` activado por temporizador: arranca, comprueba, notifica y libera toda la memoria al salir. |
| **Cero dependencias externas** | El núcleo (`sentinel/`) usa únicamente la **biblioteca estándar de Python 3.11+** (`dependencies = []` en `pyproject.toml`). |
| **Conversión automática `PST` → local** | Interpreta expresiones como `today at 5pm PST` / `mañana a las 9am PT` y las traduce a tu zona horaria local IANA (`zoneinfo`), diferenciando `PST`/`PDT` y horario de verano local. |
| **Alerta inicial + recordatorio** | Avisa al detectar un evento de urgencia alta/crítica y recuerda minutos antes del límite para aprovechar el saldo disponible. |
| **Lectura opcional de saldo local** | Puede consultar un endpoint estrictamente **loopback** (`127.0.0.1`/`::1`/`localhost`) para mostrar `% usado` y omitir recordatorios si ya consumiste el `100 %`. |
| **Solo lectura y anti-humo** | Distingue anuncios oficiales, rastreadores secundarios y rumores comunitarios; nunca modifica cuentas ni asume un reinicio personal a partir de un rumor. |
| **Salidas limpias y abiertas** | Notificación nativa (`notify-send`), archivo `latest_alerts.json`, tablero `dashboard.html` autocontenido y webhook HTTPS opcional. |
| **Ecosistema modular** | Incluye base de extensión de navegador Manifest V3 ([`extension/`](extension/)) y espacio para conectores ([`bots/`](bots/)). |

---

## Instalación en 3 pasos (Linux + `systemd --user`)

> **Requisitos:** Linux con `systemd --user`, Python `>= 3.11` y `libnotify` (`notify-send`) para avisos de escritorio.

### Paso 1 — Clonar e instalar con el instalador automático

```bash
git clone https://github.com/<tu-usuario>/ai-reset-sentinel.git
cd ai-reset-sentinel
./install.sh
```

El instalador copia el programa en `~/.local/share/ai-reset-sentinel`, crea el comando en `~/.local/bin`, instala iconos y acceso directo, y deja listas las unidades `systemd --user`. Si prefieres hacerlo a mano con `pip`:

```bash
python3 -m pip install --user --no-build-isolation ./sentinel
```

*(Si prefieres no instalar con `pip`, el instalador ya deja un lanzador; también puedes ejecutarlo directamente con `PYTHONPATH=sentinel python3 -m ai_reset_sentinel`.)*

### Paso 2 — Comprobar ejecución manual antes de automatizar

```bash
PYTHONDONTWRITEBYTECODE=1 ai-reset-sentinel check --dry-run --notify stdout
```

Verifica que la salida muestra las fuentes consultadas, la conversión horaria local y las alertas detectadas sin errores.

### Paso 3 — Activar el temporizador `systemd --user` (**0 MB RAM en reposo**)

El instalador ya lo activa salvo que uses `--no-autostart`. Para hacerlo a mano:

```bash
mkdir -p ~/.config/systemd/user
cp sentinel/systemd/ai-reset-sentinel.service ~/.config/systemd/user/
cp sentinel/systemd/ai-reset-sentinel.timer ~/.config/systemd/user/

systemctl --user daemon-reload
systemctl --user enable --now ai-reset-sentinel.timer
```

Comprueba el estado y la próxima ejecución programada:

```bash
systemctl --user status ai-reset-sentinel.timer
systemctl --user list-timers ai-reset-sentinel.timer
```

**¿Por qué consume 0 MB RAM en reposo?**  
Porque no existe ningún demonio residente en Python: `ai-reset-sentinel.timer` despierta `ai-reset-sentinel.service` (`Type=oneshot`) cada 15 minutos (`OnBootSec=90s`, `OnUnitActiveSec=15min`), ejecuta el chequeo bajo límites estrictos (`MemoryMax=128M`, `CPUQuota=25%`, `TimeoutStartSec=180`) y finaliza inmediatamente devolviendo toda la RAM al sistema operativo.

Para detenerlo en cualquier momento:

```bash
systemctl --user disable --now ai-reset-sentinel.timer
```

---

## Uso CLI

| Comando | Qué hace |
| --- | --- |
| `ai-reset-sentinel check --notify desktop` | Consulta las fuentes públicas, actualiza `state.json` / `latest_alerts.json` y envía avisos vía `notify-send`. |
| `ai-reset-sentinel check --dry-run --notify stdout` | Ejecuta una comprobación en seco e imprime el resultado en terminal sin escribir estado ni disparar notificaciones de escritorio. |
| `ai-reset-sentinel check --tz Europe/Madrid --no-community` | Cambia la zona horaria local IANA y filtra solo fuentes oficiales y rastreadores (omite señales comunitarias). |
| `ai-reset-sentinel check --usage-url http://127.0.0.1:8787/usage` | Conecta un endpoint local de cuota (estrictamente loopback) para incluir `% usado` y omitir recordatorios si ya agotaste el saldo. |
| `ai-reset-sentinel status --json` | Muestra el resumen actual del estado local y la salud de las fuentes en formato JSON. |
| `ai-reset-sentinel render-html` | Genera o regenera `dashboard.html` offline a partir del estado local guardado. |
| `ai-reset-sentinel test-notify --notify desktop` | Envía una notificación de prueba local para verificar que `notify-send` funciona en tu escritorio. |
| `ai-reset-sentinel sources` | Lista el catálogo activo de fuentes monitorizadas y sus formatos. |
| `ai-reset-sentinel check --fixtures-dir <carpeta> --dry-run` | Ejecuta el motor 100 % offline contra fixtures locales sin acceder a internet. |

Opciones adicionales útiles: `--state-dir <ruta>` (por defecto `~/.local/state/ai-reset-sentinel`), `--remind-before-min <N>` (por defecto `120` min), `--no-detail-fetch`, `--json` y `--help`.

### Webhook saliente opcional

Si deseas reenviar cada alerta a un endpoint HTTPS propio (por ejemplo, un conector en [`bots/`](bots/) o un servicio `ntfy`), exporta la variable de entorno antes de ejecutar:

```bash
export AI_RESET_SENTINEL_WEBHOOK_URL="https://tu-endpoint.example.com/hook"
ai-reset-sentinel check --notify desktop
```

### Pruebas offline

Ejecuta la suite `unittest` (100 % offline, con fixtures sintéticos y sin llamadas reales a internet):

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=sentinel python3 -B -m unittest discover -s tests -v
```

---

## Fuentes monitorizadas

`ai-reset-sentinel` clasifica todas sus fuentes en tres niveles de confianza para evitar falsos positivos. El catálogo completo y las reglas de verificación están en [`docs/SOURCES_CATALOG.md`](docs/SOURCES_CATALOG.md).

| Nivel | Fuente | Proveedor | Formato | Uso y confianza |
| --- | --- | --- | --- | --- |
| **Oficial** | `status.openai.com/history.atom` | OpenAI / Codex | Atom | Confianza alta · incidencias y avisos oficiales. |
| **Oficial** | `status.claude.com/history.atom` | Anthropic / Claude | Atom | Confianza alta · incidencias y avisos oficiales. |
| **Oficial** | `github.com/openai/codex/releases.atom` | OpenAI / Codex | Atom | Confianza alta · lanzamientos y cambios de límites. |
| **Oficial** | `github.com/anthropics/claude-code/releases.atom` | Anthropic / Claude | Atom | Confianza alta · lanzamientos y cambios de límites. |
| **Oficial** | `blog.google/technology/google-deepmind/rss/` y `blog.google/technology/ai/rss/` | Google Gemini / Antigravity | RSS | Confianza alta · anuncios oficiales del ecosistema Google AI. |
| **Rastreador** | `airesetalert.com/en/` (`/gemini/`, `/claude-code/`) | Codex, Antigravity, Claude | HTML público | Confianza media · agregador dedicado; verificar siempre el enlace primario. |
| **Rastreador** | `geminireset.com/feed.xml` | Google Gemini / Antigravity | RSS | Confianza media · rastreador de reinicios de Gemini/Antigravity. |
| **Comunidad** | `hn.algolia.com/api/v1/search_by_date` | Codex, Antigravity, Claude | JSON público | Confianza baja · pista temprana etiquetada explícitamente como señal comunitaria sin confirmar. |

> **Importante:** Un anuncio global o un rumor comunitario **no garantiza** que tu cuenta concreta se haya reiniciado. Cada alerta incluye la etiqueta `REFERENCIA_NO_EJECUTABLE` y el enlace original para verificación humana directa.

---

## Garantía de seguridad de solo lectura

`ai-reset-sentinel` se construye bajo principio de mínimo privilegio:

- **Sin login, sin cookies y sin tokens de IA:** nunca pide credenciales de Google, OpenAI, Anthropic ni X/Twitter.
- **Sin scraping invasivo ni bypass de CAPTCHAs:** el cliente HTTP bloquea explícitamente `x.com` y `twitter.com` y omite cualquier fuente que exija sesión o desafío anti-bot.
- **Protección SSRF y DNS rebinding:** solo acepta `HTTPS` hacia IPs públicas globales (fijando la dirección validada en el socket) para fuentes remotas, y únicamente loopback estricto (`127.0.0.1`/`::1`/`localhost`) para el puente opcional de cuota local.
- **Límites duros de red y proceso:** máximo `1,5 MiB` comprimidos / `3 MiB` descomprimidos, máximo `2` redirecciones, timeout global con corte por señal, `notify-send` invocado con `shell=False` y texto escapado, y unidad `systemd --user` endurecida (`ProtectSystem=strict`, `PrivateTmp=yes`, `NoNewPrivileges=yes`, `UMask=0077`).

Lee el detalle completo en [`SECURITY.md`](SECURITY.md) y [`docs/SECURITY_ARCHITECTURE.md`](docs/SECURITY_ARCHITECTURE.md).

---

## Ecosistema y documentación

- **Arquitectura de seguridad:** [`docs/SECURITY_ARCHITECTURE.md`](docs/SECURITY_ARCHITECTURE.md)
- **Catálogo de fuentes y reglas anti-humo:** [`docs/SOURCES_CATALOG.md`](docs/SOURCES_CATALOG.md)
- **Ecosistema y estrategia de lanzamiento:** [`docs/ECOSYSTEM_AND_LAUNCH.md`](docs/ECOSYSTEM_AND_LAUNCH.md)
- **Extensión de navegador (Manifest V3):** [`extension/`](extension/)
- **Conectores y bots opcionales:** [`bots/`](bots/)
- **Hoja de ruta (`v0.1` → `v0.4`):** [`ROADMAP.md`](ROADMAP.md)
- **Política de seguridad y divulgación:** [`SECURITY.md`](SECURITY.md)
- **Guía de contribución:** [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Licencia:** [`LICENSE`](LICENSE) (MIT License)
