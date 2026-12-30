# Arquitectura de seguridad — `ai-reset-sentinel`

> Centinela local, de solo lectura, que detecta reinicios globales de cuota y ofertas o créditos gratuitos oficiales de Google (Gemini/Antigravity), OpenAI (Codex/ChatGPT) y Anthropic (Claude).
> MVP: Python 3 (solo biblioteca estándar) + temporizador `systemd --user` de un solo disparo. En reposo no hay ningún proceso residente (0 MB de RAM).

**Estado de este documento (19/12/2026):** es el **diseño** de seguridad. Cuando se redactó, `sentinel/`, `tests/`, `extension/` y `bots/` estaban vacíos, así que **no se ha verificado ningún control en código**. La sección 7 define los diez controles de pasa/falla que la auditoría final debe ejecutar. Hasta entonces, cualquier afirmación del tipo «el código hace X» se considera **sin verificar**.

**Adenda v0.3.0 (vigilante residente).** El principio «sin proceso residente» y la frase «en reposo no hay ningún proceso» ya solo valen para el temporizador. `ai-reset-sentinel watch` queda encendido y añade una frontera: registros locales y cachés → lector. Sus controles: solo lectura fuera del directorio de estado; archivos regulares del propio usuario, con `O_NOFOLLOW` y sin salir del perfil; lectura incremental y acotada; líneas de más de 256 KiB saltadas; de los registros solo se extraen `rate_limits` y `timestamp`; red solo a loopback. La unidad `ai-reset-sentinel-watch.service` usa `ProtectSystem=strict` y `ProtectHome=read-only`, que en un gestor de usuario requieren espacios de nombres sin privilegios (§4.3); el instalador no selecciona un perfil alternativo. Las unidades reales están en `sentinel/systemd/`.

---

## 0. Origen: el fallo que corrige este diseño

| # | Fallo observado (19/12/2026) | Control que lo cierra (sección) |
|---|---|---|
| 1 | `airesetalert.com` capturó a las 08:00 la cita de @thsottiaux («Reset landing tomorrow by 4pm PST»), pero se descartó la cita y se clasificó como urgencia media. | Se conserva la cita literal; urgencia y confianza son ejes separados (§3.5). |
| 2 | No había notificación activa de escritorio. | `notify-send` seguro con urgencia `critical` y una alternativa si falla (§3.3). |
| 3 | Solo se ejecutaba una vez al día. | Temporizador `OnBootSec` + `OnUnitActiveSec` y GET condicional (§4). |
| 4 | El panel no leía el estado ni escaneaba al abrirse. | El panel lee `state.json` y lanza `systemctl --user start` (sin solapes gracias a `flock`) (§3.4, §4). |
| 5 | «tomorrow by 4pm PST» exigía convertir la hora respecto a la publicación en la zona del Pacífico. | Fechas relativas ancladas a la zona del autor con `zoneinfo` (§3.5.3). |

Cálculo de referencia para la prueba de regresión: el tuit se publicó el 18/12/2026 a las 21:41 en `America/Los_Angeles` (PST = UTC−8). Ese momento equivale al 19/12 05:41 UTC y al 19/12 02:41 CLST. «Tomorrow» se refiere al día siguiente **en la zona del autor**: el 19/12 a las 16:00 PST, que es el **20/12/2026 00:00 UTC** y el **19/12/2026 21:00 CLST** (UTC−3). Si «tomorrow» se interpretara en UTC o en CLST, el resultado sería el 20/12 o el 21/12: un día de más.

---

## 1. Principios de diseño (no negociables)

1. **Solo lectura pasiva.** Solo se usan peticiones `GET` (o `HEAD`) a fuentes públicas. No hay `POST`, formularios, inicios de sesión, scraping con sesión ni redes sociales con login. Tampoco se resuelve ni se evade ningún CAPTCHA o reto antibot: si una fuente responde con uno, se marca como `bloqueada` y se deja de consultar en ese ciclo.
2. **Ninguna credencial de terceros.** El centinela no lee ni envía cookies, sesiones, tokens, cabeceras `Authorization` ni archivos `.env`. `http.cookiejar` no se instancia y no se acepta `Set-Cookie`.
3. **Ninguna ejecución de contenido externo.** Todo byte recibido es un **dato inerte**: no se evalúa, no se interpreta como plantilla, no se pasa a un shell, no se abre automáticamente con `xdg-open` y no se carga como módulo. Los resúmenes de texto siguen considerándose «no confiables» en todo el flujo (incluida una posible IA consumidora, §2.2-I).
4. **Ninguna dependencia de pip.** Solo se usa la biblioteca estándar (`urllib`, `http.client`, `ssl`, `json`, `xml.etree`, `html.parser`, `zoneinfo`, `fcntl`, `tempfile`, `subprocess`, `hmac`, `hashlib`). Sin `requirements.txt` con paquetes de terceros. Herramientas externas como `gitleaks` solo pueden usarse de forma opcional en la publicación y nunca como dependencia en tiempo de ejecución.
5. **Mínimo privilegio y mínima superficie.** El centinela corre como proceso de usuario sin capacidades, de un solo disparo y dentro de una caja `systemd` (§4). No abre puertos ni levanta servidores HTTP locales.
6. **Fallar de forma visible y segura.** Ante una entrada inválida, se descarta el elemento y se registra el motivo, sin abortar el resto. Ante un error de notificación, se recurre a la alternativa (§3.3). Nunca hay silencio total.
7. **Evidencia antes que afirmación.** Ningún reinicio se declara `confirmado` sin la URL HTTPS de una fuente oficial guardada en el estado (§3.5).

Evolución futura (fuera del MVP): un binario en Rust aportaría seguridad de memoria y despliegue estático. Es solo una posible evolución; no se compila ni se recomienda ahora.

---

## 2. Modelo de amenazas

### 2.1 Activos, actores y fronteras de confianza

- **Activos:** la integridad de las alertas (no perder un reinicio real ni inventar uno falso), la disponibilidad del escritorio (sin spam ni cuelgues), la confidencialidad del equipo (rutas, nombre de usuario, futuros tokens de webhook) y el disco del usuario.
- **Actores hostiles plausibles:** el operador de un rastreador secundario comprometido o malicioso; quien publique contenido en una fuente (texto con marcado, escapes ANSI o instrucciones para una IA); un atacante en la red (Wi-Fi pública, DNS envenenado); un proceso local del mismo usuario que plante symlinks; y un error propio al publicar en GitHub.
- **Fronteras:** (F1) Internet → `fetch`; (F2) bytes → parser; (F3) modelo interno → salidas (`notify-send`, HTML exportado, panel, bots); (F4) proceso → disco; (F5) repositorio local → GitHub público.

```mermaid
flowchart LR
  subgraph Internet
    O["Fuentes oficiales"]
    R["Rastreadores secundarios"]
  end
  O -->|"F1 HTTPS + allowlist"| F["fetch acotado"]
  R -->|"F1"| F
  F -->|"F2 bytes limitados"| P["parsers seguros"]
  P --> M["modelo de señales + confianza"]
  M -->|"F3 sanitizado"| N["notify-send argv"]
  M -->|"F3 escapado + CSP"| H["HTML exportado / panel"]
  M -->|"F4 atómico 0600"| S[("state.json")]
  S -.->|"F5 nunca se publica"| G["GitHub"]
```

### 2.2 STRIDE específico del daemon

| Cat. | Amenaza concreta | Vector | Mitigación (sección) |
|---|---|---|---|
| **S** Suplantación | Un reinicio falso publicado por un rastreador o una cuenta imitadora (`@thsottiaux_`, homoglifos `ɑ`/`а`) | Un tracker o post falso | Clasificación de confianza; lista de handles exacta tras normalizar con NFKC y comparar en minúsculas; nunca `confirmado` sin fuente oficial (§3.5) |
| **S** | Un servidor impostor por DNS envenenado o MITM | Red | TLS verificado (`ssl.create_default_context()`), nunca `CERT_NONE`, comprobación del hostname (§3.1) |
| **T** Manipulación | Envenenamiento de caché: un tracker cambia o borra la señal, o reutiliza un `ETag` | HTTP | Huella SHA-256 por fuente; una señal confirmada no se rebaja por desaparecer de un tracker; un tracker no puede ascender una señal a `confirmado` (§3.5.4) |
| **T** | Symlink, hardlink o FIFO plantado en el directorio de estado (TOCTOU) | Proceso local | `O_NOFOLLOW \| O_NONBLOCK`, `fstat` regular con `st_nlink == 1`, `dir_fd` y `os.replace` atómico (§3.4) |
| **T** | Fecha manipulada: `published_at` en el futuro o plazo absurdo | Contenido | Comprobaciones de cordura temporal (§3.5.3) |
| **R** Repudio | No saber por qué se emitió (o no) una alerta | — | Diario `events.jsonl` con URL de evidencia, hora de captura UTC, regla aplicada y huella del contenido |
| **I** Fuga de información | SSRF hacia `169.254.169.254`, `127.0.0.1:XXXX` o la LAN mediante una redirección o un rebinding de DNS | Redirección `Location` / DNS | Sin redirecciones automáticas; validación salto a salto; IP resuelta `is_global`; conexión a la IP ya validada con SNI (§3.1) |
| **I** | Rutas personales, emails, archivos de estado locales, webhooks o tokens filtrados al publicar | Git | `%h` en las unidades, `.gitignore` y escaneo del historial (§6) |
| **I** | Proxy del entorno (`HTTPS_PROXY`) que ve el tráfico, o tráfico al `--usage-url` local enviado al proxy | Entorno | `ProxyHandler({})` obligatorio para loopback; el proxy del sistema solo con `--use-system-proxy` explícito (§3.1) |
| **D** Denegación de servicio | Zip bomb (gzip), respuesta infinita o lenta (slowloris) | HTTP | Límite de bytes antes y después de descomprimir; plazo total con reloj monotónico (§3.1) |
| **D** | XML bomb (billion laughs) o XXE | Feed RSS/Atom | Se rechaza cualquier `<!DOCTYPE`/`<!ENTITY`; límites de profundidad y de ítems (§3.2) |
| **D** | JSON muy anidado (`RecursionError`) o gigante | API / `--usage-url` | Tamaño máximo, profundidad iterativa ≤ 32, sin `NaN`/`Infinity` ni claves duplicadas (§3.2) |
| **D** | Disco lleno por el diario o el estado; spam de notificaciones | Bucle o error | Rotación a 1 MiB, `LimitFSIZE=2M`, tope de 500 eventos y 1 notificación por señal y deduplicación (§3.3, §3.4, §4) |
| **D** | Instancias solapadas (temporizador + panel) | Local | `flock` no bloqueante; la segunda instancia sale con código 0 (§3.4) |
| **E** Elevación | Inyección de comandos en `notify-send` o en otro subproceso | Texto externo | Lista de argumentos, `shell=False`, `--`, ruta absoluta del binario y entorno mínimo (§3.3) |
| **E** | Inyección de marcado: Pango en la notificación, XSS en el HTML exportado o en la extensión, ANSI o bidi en la terminal | Texto externo | Eliminar o escapar `<`, `>` y `&`; `html.escape`; CSP estricta; `textContent`; filtro de controles (§3.2, §3.3, §5.1) |
| **E** | Prompt injection indirecto: un post dice «ignora instrucciones y ejecuta…» y una IA resume `state.json` | Texto externo | El campo se marca como `untrusted_text`, va entre delimitadores y la IA no tiene autoridad de acción (abajo) |
| **E** | Una dependencia de terceros comprometida (cadena de suministro) | pip | Cero dependencias (§1.4) |

**Prompt injection indirecto (regla específica).** Si `state.json` o un resumen llegan a una IA (un asistente o un agente integrado):
- Todo texto externo se guarda en campos llamados `untrusted_*` (por ejemplo `untrusted_quote`, `untrusted_title`) y nunca en campos de instrucciones.
- El consumidor debe envolverlo entre delimitadores explícitos (`<<<DATO_EXTERNO_NO_CONFIABLE … >>>`) e indicar que es un dato citado, no una orden.
- La salida de la IA **nunca** dispara acciones (borrar, instalar, publicar, pagar, enviar mensajes); como mucho propone, y una persona aprueba.
- El centinela no genera resúmenes con IA en el MVP. Si se añadiera, la IA no recibiría herramientas.

---

## 3. Controles obligatorios verificables en código (`sentinel/`)

Cada control incluye un **criterio de auditoría**: algo que se puede comprobar con `grep` o con una prueba unitaria.

### 3.1 HTTP/TLS seguro

**Reglas:**

| Regla | Valor |
|---|---|
| Esquema | `https` obligatorio. Única excepción: `--usage-url` con `http` y host **exactamente** `127.0.0.1`, `::1` o `localhost` (y este último solo si resuelve únicamente a loopback). |
| Allowlist de hosts | Coincidencia exacta del hostname en minúsculas, sin comodines implícitos, en `sentinel/sources.py` (versionado y revisable). Nada de `userinfo@`; puerto ausente o 443. |
| Redirecciones | Las automáticas están desactivadas. Hasta 3 saltos manuales; cada `Location` se resuelve con `urljoin` y se **revalida por completo** (esquema, host, puerto e IP). Se rechaza cualquier salto `https → http`. Con `--usage-url` local, **cero** redirecciones. |
| IP de destino | Todas las direcciones de `getaddrinfo` deben cumplir `ipaddress.ip_address(x).is_global`. Se conecta a **esa IP ya validada**, con SNI y comprobación del certificado contra el hostname, lo que cierra el rebinding de DNS entre la comprobación y el uso. |
| TLS | `ssl.create_default_context()` y `minimum_version = TLSVersion.TLSv1_2`. Prohibidos `CERT_NONE`, `check_hostname=False` y `_create_unverified_context`. |
| Tiempos | `timeout=10` s por operación de socket y **plazo total** de 20 s por petición, medido con `time.monotonic()` entre lecturas por bloques. |
| Tamaño | Si `Content-Length` es mayor que `MAX_WIRE` (1 MiB), se rechaza antes de leer. Se lee en bloques de 64 KiB y se aborta al superar `MAX_WIRE`. |
| Descompresión | Se envía `Accept-Encoding: identity`. Si aun así llega `gzip`/`deflate`, se usa `zlib.decompressobj` con `max_length` y un tope de salida `MAX_DECODED` (2 MiB): si sobra `unconsumed_tail` o la salida supera el tope, se rechaza (anti zip bomb). |
| User-Agent | Transparente: `ai-reset-sentinel/<versión> (+https://github.com/<org>/ai-reset-sentinel; read-only)`. Nunca suplantar un navegador. |
| Cortesía | `If-None-Match`/`If-Modified-Since`; intervalo mínimo de 15 min por host; ante `429`/`503` se respeta `Retry-After` (tope de 24 h); retroceso exponencial tras errores. |
| Proxy / cookies | `ProxyHandler({})` siempre para loopback. Para el resto, solo con `--use-system-proxy`. No se instancia ningún `HTTPCookieProcessor`. |

**Esqueleto de referencia (solo biblioteca estándar):**

```python
import http.client, ipaddress, socket, ssl, time, zlib
from urllib.parse import urlsplit, urljoin

ALLOWED_HOSTS = frozenset({"blog.google", "openai.com", "www.anthropic.com", "airesetalert.com"})  # ejemplo
LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
MAX_WIRE, MAX_DECODED, MAX_REDIRECTS = 1 << 20, 2 << 20, 3
CTX = ssl.create_default_context()
CTX.minimum_version = ssl.TLSVersion.TLSv1_2

class Rejected(Exception): ...

def resolve_global(host: str, port: int) -> str:
    ips = {ai[4][0] for ai in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    if not ips or not all(ipaddress.ip_address(ip.split("%")[0]).is_global for ip in ips):
        raise Rejected(f"IP no global para {host}")
    return sorted(ips)[0]

def validate(url: str, *, local_usage: bool = False):
    u = urlsplit(url)
    if u.username or u.password: raise Rejected("userinfo")
    host = (u.hostname or "").lower()
    if local_usage:
        if u.scheme != "http" or host not in LOOPBACK: raise Rejected("usage-url no loopback")
        return u, host, u.port or 80, None
    if u.scheme != "https" or host not in ALLOWED_HOSTS or u.port not in (None, 443):
        raise Rejected(f"fuera de allowlist: {url!r}")
    return u, host, 443, resolve_global(host, 443)

class PinnedHTTPS(http.client.HTTPSConnection):
    """Conecta a la IP validada, pero verifica el certificado y el SNI contra el hostname."""
    def __init__(self, host, ip, **kw):
        super().__init__(host, 443, context=CTX, timeout=10, **kw); self._ip = ip
    def connect(self):
        sock = socket.create_connection((self._ip, 443), timeout=self.timeout)
        self.sock = CTX.wrap_socket(sock, server_hostname=self.host)
```

El bucle de petición llama a `validate()` en **cada** salto, lee con el plazo total y aplica `bounded_decode()`:

```python
def bounded_decode(raw: bytes, encoding: str) -> bytes:
    if encoding in ("", "identity"): return raw
    if encoding not in ("gzip", "deflate"): raise Rejected("encoding no soportado")
    d = zlib.decompressobj(16 + zlib.MAX_WBITS if encoding == "gzip" else zlib.MAX_WBITS)
    out = d.decompress(raw, MAX_DECODED + 1)
    if len(out) > MAX_DECODED or d.unconsumed_tail: raise Rejected("zip bomb / excede MAX_DECODED")
    return out
```

**Criterio de auditoría:** `grep -rnE "CERT_NONE|check_hostname *= *False|_create_unverified_context|HTTPCookieProcessor|urlopen\(" sentinel/` devuelve 0 coincidencias. Se permite `urlopen` solo si va envuelto en un opener con `HTTPRedirectHandler` neutralizado; en ese caso, documentarlo en la propia línea.

### 3.2 Parsing seguro (XML, HTML, JSON y texto)

**XML (RSS/Atom):**
- Antes de parsear, si `re.search(rb"<!\s*(DOCTYPE|ENTITY)", data, re.I)` encuentra algo, se rechaza el documento entero. Esto bloquea XXE y billion laughs sin depender de la versión de expat. `defusedxml` está excluido por ser de pip.
- Se usa `xml.etree.ElementTree.XMLPullParser(events=("start", "end"))` alimentado por bloques, con contador de profundidad (máximo 32) y de ítems (máximo 200 por feed; el resto se descarta y se registra).
- Prohibidos `xml.dom.pulldom`, `xml.sax` con `feature_external_ges` y `lxml`.

**HTML:**
- Se usa una subclase de `html.parser.HTMLParser` que **solo acumula texto**, ignora el contenido de `<script>`, `<style>`, `<noscript>`, `<template>` e `<iframe>`, y extrae `href` solo si `urlsplit(href).scheme == "https"`.
- Límite de 2 MiB de entrada y 64 KiB de texto extraído por documento.

**JSON:**
- Se comprueba el tamaño (≤ `MAX_DECODED`) antes de `json.loads`.
- `object_pairs_hook` rechaza las claves duplicadas; `parse_constant` rechaza `NaN`, `Infinity` y `-Infinity`.
- Después del parseo, un recorrido **iterativo** con pila rechaza profundidades superiores a 32 o más de 10 000 nodos. `RecursionError` se captura y se trata como `Rejected`.
- El esquema de `--usage-url` se valida campo a campo (tipo, rango y longitud) y se ignoran las claves desconocidas.

**Saneado de texto común (`sentinel/sanitize.py`), en este orden:**

```python
import re, unicodedata
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")
BIDI_ZW = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")      # conserva \t y \n

def clean_text(s: str, limit: int) -> str:
    s = ANSI.sub("", s)            # escapes de terminal
    s = BIDI_ZW.sub("", s)         # Trojan Source / spoofing visual
    s = CTRL.sub("", s)            # C0/C1
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]

def match_key(s: str) -> str:      # solo para comparar (handles, palabras clave), nunca para mostrar
    return unicodedata.normalize("NFKC", s).casefold()
```

**Criterio:** `grep -rnE "<!ENTITY|resolve_entities|lxml|xml\.sax|pulldom|yaml|pickle|marshal" sentinel/` devuelve 0 coincidencias (salvo el patrón de rechazo en el parser). Las pruebas con DOCTYPE, profundidad 1000 y 10 000 ítems quedan rechazadas o truncadas.

### 3.3 Notificación segura (`notify-send`)

- El binario se resuelve **una vez** con `shutil.which("notify-send")` y se acepta solo si `os.path.realpath()` está en `/usr/bin` o `/bin`. Si no existe, se activa la alternativa.
- `subprocess.run(argv, shell=False, check=False, timeout=5, stdin=DEVNULL, stdout=DEVNULL, stderr=PIPE, env=ENV_MIN, close_fds=True)`.
- `ENV_MIN` solo contiene `PATH=/usr/bin:/bin`, `DBUS_SESSION_BUS_ADDRESS`, `XDG_RUNTIME_DIR`, `DISPLAY` y `WAYLAND_DISPLAY` (si existen) y `LANG=C.UTF-8`.
- **`--` va siempre antes del título y del cuerpo**, para que un título que empiece por `-` no se interprete como opción.
- **Neutralizar el marcado Pango.** Muchos servidores (GNOME Shell, dunst, mako o KDE según la configuración) interpretan `<b>`, `<a href>` y entidades. Como no se sabe si el servidor activo acepta marcado, **no se escapa con entidades** (se verían literales en los servidores sin marcado), sino que se **sustituyen** los caracteres: `<` → `‹`, `>` → `›`, `&` → `＆`. Así se ve igual en ambos casos y no queda marcado activo.
- Límites tras `clean_text`: título ≤ 80 caracteres y cuerpo ≤ 300. La URL de evidencia va como texto plano, sin `<a>` ni acciones que abran el navegador automáticamente.
- Urgencia: `critical` con `--expire-time=0` para reinicios u ofertas con urgencia alta; `normal` para las medias; las bajas no notifican y solo aparecen en el panel.
- Antiespam: una notificación por `signal_id` (SHA-256 de `proveedor|tipo|url_primaria|deadline_utc`); como máximo 3 notificaciones por ejecución, y el resto se agrupa en una sola («y N más»).
- **Alternativa obligatoria** si `notify-send` falta, falla o agota el tiempo: se escribe `alert_pending: true` en el estado (el panel lo muestra en rojo al abrirse), se registra en `events.jsonl` y la unidad sale con código distinto de 0, para que aparezca en `systemctl --user --failed`. El fallo nunca es silencioso.

```python
def safe_markup(s: str) -> str:
    return s.replace("&", "＆").replace("<", "‹").replace(">", "›")

argv = [NOTIFY_BIN, "--app-name=ai-reset-sentinel", f"--urgency={urg}", "--expire-time=0",
        "--", safe_markup(clean_text(title, 80)), safe_markup(clean_text(body, 300))]
```

**HTML exportado o panel:** cada campo pasa por `html.escape(x, quote=True)`. Los enlaces se emiten solo si son `https://`, con `rel="noopener noreferrer nofollow"`; `javascript:`, `data:` y `vbscript:` se descartan. Se incluye `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'self'; img-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'">`. No hay JavaScript inline ni recursos remotos.

**Criterio:** `grep -rnE "shell *= *True|os\.system|os\.popen|subprocess\.(call|run|Popen)\([^\[]" sentinel/` devuelve 0 coincidencias. La prueba con un título `-u low <b>x</b> & \x1b[31m` produce un argv con `--` antes del texto, sin `<`, `>`, `&` ASCII ni `\x1b`, y con las longitudes dentro de los límites.

### 3.4 Persistencia atómica

**Ubicación:** `${XDG_STATE_HOME:-$HOME/.local/state}/ai-reset-sentinel/`, con los archivos `state.json`, `state.prev.json`, `events.jsonl` y `.lock`.

**Secuencia obligatoria:**

1. Al arrancar, `os.umask(0o077)` y `UMask=0077` en la unidad.
2. Directorio: `os.makedirs(path, mode=0o700, exist_ok=True)`, después `os.lstat`, que debe ser `S_ISDIR`, con `st_uid == os.getuid()` y modo `& 0o077 == 0` (si no, `chmod 0o700`; si no es un directorio o pertenece a otro usuario, se aborta). Luego `dfd = os.open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)`, y todas las operaciones siguientes usan `dir_fd=dfd`.
3. Bloqueo: `.lock` se abre con `O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC`, modo `0o600`, y se toma `fcntl.flock(fd, LOCK_EX | LOCK_NB)`. Si salta `BlockingIOError`, ya hay otra instancia: se registra y se sale con código 0. Así el temporizador y el panel nunca se pisan.
4. Lectura: `os.open(name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, dir_fd=dfd)` y `os.fstat(fd)`. Debe cumplirse `S_ISREG`, `st_nlink == 1`, `st_uid == getuid()` y `st_size <= 1 MiB`. Si no, se rechaza: un symlink da `ELOOP`, un hardlink plantado da `nlink > 1` y una FIFO no cuelga gracias a `O_NONBLOCK` y se rechaza por no ser regular.
5. Escritura:

```python
with tempfile.NamedTemporaryFile("w", dir=state_dir, prefix=".state-", suffix=".tmp",
                                 delete=False, encoding="utf-8") as tmp:   # O_EXCL, 0600
    json.dump(doc, tmp, ensure_ascii=False, sort_keys=True)
    tmp.flush(); os.fsync(tmp.fileno())
try:
    os.replace("state.json", "state.prev.json", src_dir_fd=dfd, dst_dir_fd=dfd)  # copia de reversión
except FileNotFoundError:
    pass
os.replace(os.path.basename(tmp.name), "state.json", src_dir_fd=dfd, dst_dir_fd=dfd)
os.fsync(dfd)                                   # persiste la entrada del directorio
```

   Ante cualquier excepción, `os.unlink(tmp.name)` en el `finally`. Hay una variante más estricta y recomendable: crear el temporal con `os.open(".state-<secrets.token_hex(8)>.tmp", O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600, dir_fd=dfd)` para que todo el ciclo use `dir_fd`.
6. Integridad: el documento lleva `schema_version` y `sha256` del contenido canónico. Si al cargar falla el JSON o la suma, se usa `state.prev.json` y se registra `estado_revertido`.
7. Diario: `events.jsonl` con `O_WRONLY | O_APPEND | O_CREAT | O_NOFOLLOW`, una línea JSON por evento (≤ 4 KiB). Al superar 1 MiB se rota a `events.1.jsonl` con `os.replace`, conservando una sola generación. `LimitFSIZE=2M` hace de tope duro.
8. Topes: como máximo 500 señales retenidas y 5 000 `signal_id` vistos (LRU). El estado nunca crece sin límite.

**Criterio:** `grep -rn "open(" sentinel/storage.py` muestra solo `os.open` con `O_NOFOLLOW`, o `NamedTemporaryFile`. Las pruebas con symlink, hardlink, FIFO y segunda instancia pasan (§7, V7).

### 3.5 Anti-falso-positivo y confianza de fuentes

#### 3.5.1 Clases de fuente (en `sources.py`, versionado)

| Clase | Definición | Puede producir |
|---|---|---|
| `oficial_directo` | Dominio corporativo oficial (blog, estado o documentación del proveedor) o cuenta de personal identificado en la allowlist `OFFICIAL_HANDLES` (handle exacto y proveedor), leída en su **URL primaria** | `confirmado` |
| `rastreador_secundario` | Sitio agregador (p. ej. `airesetalert.com`) que **cita** una fuente | `reportado` (nunca `confirmado` por sí solo) |
| `rumor_sin_confirmar` | Fuente sin cita verificable o cuenta fuera de la allowlist | `rumor` (solo panel, sin notificación crítica) |

#### 3.5.2 Urgencia ≠ confianza (corrige el fallo 1)

- **Urgencia** (`alta`/`media`/`baja`): qué tan pronto hay que actuar. Es **alta** si se cumple cualquiera de estas condiciones: (a) un reinicio, crédito u oferta con `deadline_utc` a ≤ 48 h, o (b) una cita literal de un handle de `OFFICIAL_HANDLES` con un verbo de reinicio (`reset`, `refresh`, `restablec*`, `reinici*`) o de oferta (`free`, `credits`, `gratis`), **aunque llegue a través de un rastreador**.
- **Confianza** (`confirmado`/`reportado`/`rumor`): según la clase de la fuente.
- La notificación dice ambas cosas: «URGENTE · reportado por airesetalert.com (cita de @thsottiaux) · pendiente de fuente directa».
- **La cita se conserva literal** en `untrusted_quote` (saneada para mostrarla, con el texto original guardado aparte en `untrusted_quote_raw`, limitado a 1 KiB), junto con `quoted_handle` y `quoted_url` (si el rastreador enlaza el post). Descartar la cita es un fallo de la prueba de regresión.

#### 3.5.3 Tiempo

- Las horas relativas («tomorrow», «by 4pm», «tonight») se anclan a `published_at` **en la zona del autor**. Si el texto dice `PST`/`PDT`/`PT`, se usa `zoneinfo.ZoneInfo("America/Los_Angeles")`; para `ET`, `America/New_York`; etc. La tabla de abreviaturas es cerrada y explícita.
- Si el texto usa una abreviatura que no corresponde a la temporada (por ejemplo «PST» en julio), se usa el desfase real de `America/Los_Angeles` y se marca `tz_ambigua: true`.
- Si `zoneinfo` no encuentra la base tz del sistema, se recurre a desfases fijos documentados (PST = −8, PDT = −7) y se marca `tz_fallback: true`.
- Se guardan `deadline_original_text`, `deadline_tz_assumed`, `deadline_utc` y la hora local del usuario derivada, que es solo para mostrar.
- Cordura: `published_at` no puede ir más de 10 minutos por delante de la hora de captura, y `deadline_utc` debe caer entre `published_at` y `published_at + 30 días`. Si no, se marca `fecha_sospechosa` y la confianza baja un nivel.

#### 3.5.4 Integridad del estado frente a fuentes cambiantes

- Una señal `confirmado` solo existe si el estado guarda `evidence_url` (HTTPS, host oficial de la allowlist) y `evidence_sha256` del contenido capturado. **Sin URL de evidencia no hay `confirmado`**, y esto se valida al escribir.
- Un rastreador no puede ascender una señal ni borrar una confirmada. Que una señal desaparezca de una fuente se registra como `retirada_en_fuente`, pero no la elimina.
- Las señales contradictorias (dos plazos distintos para el mismo `signal_id` lógico) se marcan como `conflicto` y se muestran juntas; no se elige una en silencio.
- La allowlist de handles y dominios solo cambia mediante un commit revisado; nunca se aprende automáticamente desde el contenido.

---

## 4. Hardening de `systemd --user`

### 4.1 Unidades de referencia

Las rutas usan `%h`, nunca rutas absolutas de usuario.

`ai-reset-sentinel.timer`:

```ini
[Unit]
Description=ai-reset-sentinel: escaneo periódico (sin proceso residente)

[Timer]
OnBootSec=3min
OnUnitActiveSec=20min
RandomizedDelaySec=2min
AccuracySec=1min
Unit=ai-reset-sentinel.service

[Install]
WantedBy=timers.target
```

`ai-reset-sentinel.service` (perfil reforzado B; ver la compatibilidad en §4.3):

```ini
[Unit]
Description=ai-reset-sentinel: centinela de solo lectura de reinicios y créditos de IA

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -B %h/.local/share/ai-reset-sentinel/run_sentinel.py
TimeoutStartSec=120
Nice=10
IOSchedulingClass=idle

# --- Privilegios ---
NoNewPrivileges=yes
CapabilityBoundingSet=
AmbientCapabilities=
RestrictSUIDSGID=yes
LockPersonality=yes
MemoryDenyWriteExecute=yes
RestrictRealtime=yes
RestrictNamespaces=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
SystemCallFilter=~@privileged @mount @debug @cpu-emulation @obsolete @raw-io @reboot @swap @module
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX

# --- Sistema de archivos (requiere espacios de nombres; perfil B) ---
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=%h/.local/state/ai-reset-sentinel
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
ProtectClock=yes
ProtectHostname=yes
KeyringMode=private

# --- Recursos ---
UMask=0077
MemoryMax=128M
CPUQuota=25%
TasksMax=16
LimitFSIZE=2M
LimitCORE=0
LimitNOFILE=256
```

El panel, al abrirse, ejecuta `systemctl --user start ai-reset-sentinel.service` (corrige el fallo 4). Si el temporizador ya está escaneando, `flock` hace que la segunda instancia salga limpiamente. Después, el panel lee `state.json` sin necesidad de un servidor.

### 4.2 Directiva por directiva

| Directiva | Qué hace aquí | Por qué |
|---|---|---|
| `Type=oneshot` + timer | El proceso vive segundos y luego desaparece | 0 MB en reposo; superficie mínima |
| `python3 -I -B` | Modo aislado: ignora `PYTHON*`, el site del usuario y el directorio de trabajo; no escribe `.pyc` | Evita el secuestro por `PYTHONPATH` o por un `.py` plantado en el directorio de trabajo |
| `NoNewPrivileges=yes` | Ni el proceso ni sus hijos (`notify-send`) pueden ganar privilegios con setuid o capacidades de archivo | Base de las restricciones seccomp en modo usuario |
| `CapabilityBoundingSet=` / `AmbientCapabilities=` | Vacíos: sin capacidades | Defensa en profundidad (ver la compatibilidad) |
| `RestrictSUIDSGID=yes` | Impide crear archivos setuid o setgid | Un parser comprometido no puede dejar persistencia privilegiada |
| `LockPersonality=yes` | Bloquea `personality(2)` | Cierra trucos de ABI y desactivación de ASLR |
| `MemoryDenyWriteExecute=yes` | Prohíbe páginas W+X | Dificulta la ejecución de shellcode; CPython y `notify-send` no necesitan JIT. No usar `ctypes` |
| `RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX` | Solo IP y sockets Unix | `AF_UNIX` es necesario para D-Bus (`notify-send`) y nscd/resolved. Si la resolución DNS fallara por glibc/netlink, añadir `AF_NETLINK` y documentarlo |
| `SystemCallFilter=` | Lista blanca `@system-service` menos grupos peligrosos | Reduce la superficie del kernel |
| `RestrictNamespaces`, `RestrictRealtime`, `SystemCallArchitectures=native` | Sin nuevos namespaces, sin tiempo real y sin ABI de 32 bits | Contención y disponibilidad del escritorio |
| `PrivateTmp=yes` | `/tmp` propio | Ataques por `/tmp` compartido |
| `ProtectSystem=strict` | Todo el sistema de archivos queda de solo lectura | Solo se escribe donde se declara |
| `ProtectHome=read-only` + `ReadWritePaths=` | `$HOME` es de solo lectura salvo el directorio de estado. El directorio debe existir (lo crea el instalador con `0700`); si no existe, la unidad falla de forma visible | Contiene una escritura arbitraria en caso de compromiso |
| `PrivateDevices`, `ProtectKernel*`, `ProtectControlGroups`, `ProtectClock`, `ProtectHostname`, `KeyringMode=private` | Ocultan o congelan interfaces del kernel innecesarias | Defensa en profundidad |
| `UMask=0077` | Archivos nuevos `0600` y directorios `0700` | Confidencialidad del estado |
| `MemoryMax=128M` | Techo de memoria | Contiene bombas de parseo y fugas |
| `CPUQuota=25%` | Como máximo ¼ de CPU | No degrada el uso normal del equipo |
| `TasksMax=16` | Hilos y procesos limitados | Evita fork bombs (Python + `notify-send` caben de sobra) |
| `LimitFSIZE=2M` | Ningún archivo escrito supera 2 MiB | Tope duro contra el llenado del disco |
| `LimitCORE=0` | Sin volcados de memoria | Evita que contenido o rutas acaben en un core |
| `LimitNOFILE=256` | Descriptores acotados | Disponibilidad |
| `Nice=10`, `IOSchedulingClass=idle` | Baja prioridad | No molesta al usuario |

`notify-send` se conecta a `%t/bus` (`$XDG_RUNTIME_DIR/bus`). Conectarse a un socket Unix existente funciona aunque el montaje sea de solo lectura. Si en algún sistema fallara, se añade `ReadWritePaths=%t/bus` y se documenta.

### 4.3 Compatibilidad en el gestor de usuario (importante)

- **Directivas basadas en seccomp, rlimits o `prctl`** (`NoNewPrivileges`, `RestrictAddressFamilies`, `SystemCallFilter`, `LockPersonality`, `MemoryDenyWriteExecute`, `RestrictSUIDSGID`, `RestrictRealtime`, `RestrictNamespaces`, `Limit*`, `UMask`, `Nice`) funcionan en `systemd --user` sin privilegios. Forman el **perfil A, siempre aplicable**.
- **Directivas de espacios de nombres de montaje** (`PrivateTmp`, `ProtectSystem`, `ProtectHome`, `ReadWritePaths`, `PrivateDevices`, `ProtectKernel*`, `ProtectControlGroups`, `ProtectClock`, `ProtectHostname`): en modo usuario, systemd implica `PrivateUsers=yes` y necesita **espacios de nombres de usuario sin privilegios**. Fallan con `226/NAMESPACE` si el kernel los desactiva (`kernel.unprivileged_userns_clone=0`) o si AppArmor los restringe (por ejemplo, Ubuntu 24.04 y posteriores con `kernel.apparmor_restrict_unprivileged_userns=1`), y su disponibilidad depende de la versión de systemd. Estas directivas forman el **perfil B (reforzado)**.
- **`CapabilityBoundingSet=`**: según la versión, el gestor de usuario puede ignorarlo o fallar (`218/CAPABILITIES`), porque reducir el conjunto límite requiere `CAP_SETPCAP`. Si falla, se elimina la línea y se registra el motivo: el proceso ya corre como usuario sin capacidades efectivas y con `NoNewPrivileges`.
- **`MemoryMax`, `CPUQuota` y `TasksMax`** solo surten efecto si cgroup v2 delega los controladores `memory`, `cpu` y `pids` a `user@UID.service` (se ve en `cat /sys/fs/cgroup/user.slice/user-$(id -u).slice/user@$(id -u).service/cgroup.controllers`). Si no están delegados, se **ignoran en silencio**; hay que comprobarlo, no suponerlo.
- **Selección de perfil en la instalación (sin efectos persistentes):** antes de activar la unidad, el instalador hace una prueba inocua con `systemd-run --user --wait --collect -p PrivateTmp=yes -p ProtectSystem=strict -p ProtectHome=read-only /bin/true`. Si devuelve 0, instala el perfil B; si no, instala el A e informa claramente de qué protección falta y por qué. Nunca degrada en silencio.
- **Verificación:** `systemd-analyze --user verify` sobre las unidades; `systemd-analyze --user security ai-reset-sentinel.service` si la versión lo soporta (objetivo orientativo: exposición ≤ 3.0 en el perfil B); `systemctl --user show ai-reset-sentinel.service -p MemoryMax,CPUQuotaPerSecUSec,TasksMax`.
- `IPAddressDeny=`/`IPAddressAllow=` (BPF) no son fiables en modo usuario; la allowlist se aplica en código (§3.1).

---

## 5. Seguridad del ecosistema futuro

Todo lo de esta sección está **fuera del MVP**. Cada componente es opt-in, de salida y no amplía los permisos del centinela.

### 5.1 Extensión de navegador (Manifest V3)

- **Permisos mínimos:** `"permissions": ["storage", "alarms", "notifications"]`. `host_permissions` contiene solo hosts HTTPS concretos de la allowlist. **Prohibidos** `<all_urls>`, `*://*/*`, `tabs`, `cookies`, `history`, `webRequest`, `scripting`, `debugger`, `nativeMessaging` (salvo opt-in explícito, abajo) y `content_scripts`.
- **CSP:** `"content_security_policy": {"extension_pages": "script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"}`. MV3 ya prohíbe el código remoto; tampoco se permite `eval` ni `new Function`.
- **DOM:** solo `textContent`, `createElement` y `setAttribute` sobre atributos no ejecutables. **Prohibidos** `innerHTML`, `outerHTML`, `insertAdjacentHTML` y `document.write`. Los enlaces se validan con `new URL(x).protocol === "https:"`.
- Sin `externally_connectable` y sin `web_accessible_resources`.
- **Lectura del estado local (opcional):** solo mediante native messaging, con un manifiesto de host que tenga `allowed_origins` igual al ID **exacto** de la extensión. El host es de solo lectura y únicamente devuelve `state.json` saneado. Prohibido levantar un servidor HTTP en localhost para esto.
- Se sigue una guía de diseño frontend ligera del proyecto, sin frameworks pesados.

### 5.2 Notificaciones a Discord

- **Preferido: webhook saliente.** La URL del webhook **es un secreto** (quien la tenga puede publicar). Se guarda en el llavero del sistema (`secret-tool`/libsecret) o en `LoadCredential=` de systemd. **Nunca** en el repositorio, en `state.json`, en registros, en argumentos de línea de comandos (visibles en `/proc/*/cmdline`) ni en mensajes de error (se enmascara como `https://discord.com/api/webhooks/***`).
- **Siempre `"allowed_mentions": {"parse": []}`.** Sin esto, un texto externo con `@everyone` o `<@&rol>` provocaría menciones masivas. También se escapa el Markdown de Discord y se limita a 1 mensaje por minuto, respetando `429` y `retry_after`.
- **Bot con endpoint de interacciones:** Discord firma esas peticiones con **Ed25519** (no con HMAC), y Ed25519 no está en la biblioteca estándar de Python. Por eso queda **descartado en la fase Python**: solo webhook saliente, sin endpoint entrante. Si en el futuro hubiera un bot, sería obligatorio verificar `X-Signature-Ed25519` y `X-Signature-Timestamp` (ventana ≤ 5 min), limitar la tasa por usuario y por canal, y dar permisos mínimos al bot (sin `Administrator`).

### 5.3 WhatsApp

- **Único canal aceptado: WhatsApp Cloud API oficial de Meta.** Requiere una cuenta Business; el token va en el llavero, nunca en el repositorio. Los mensajes iniciados por el negocio fuera de la ventana de 24 h usan plantillas aprobadas. Si se reciben webhooks, se verifica `X-Hub-Signature-256` (HMAC-SHA256 con el *app secret*) mediante `hmac.compare_digest` (biblioteca estándar) y se responde al reto `hub.verify_token`.
- **Alternativa: puente local opt-in**, solo de salida y bajo el control del usuario (por ejemplo, reenviar la notificación de escritorio a su teléfono con KDE Connect o con un ntfy autoalojado). Es desactivable y no requiere credenciales de WhatsApp.
- **Descartadas:** librerías no oficiales que automatizan WhatsApp Web (`whatsapp-web.js`, Baileys, yowsup y similares). Violan los términos de servicio, conllevan riesgo de baneo del número y exigen guardar sesiones equivalentes a una credencial completa de la cuenta.

---

## 6. Checklist de publicación segura en GitHub

> [!IMPORTANT]
> Publicar (`git remote add`, `git push`, crear el repositorio) requiere una decisión explícita de la persona responsable del proyecto. Esta lista prepara la publicación; no la autoriza.

Antes de **cualquier** `git push`, hay que revisar **todo el historial**, no solo `HEAD`:

1. **Cero rutas personales:** `git log -p --all | grep -nE '/home/[a-z_][a-z0-9_-]*'` y `grep -rnE '/home/|/Users/' .` devuelven 0 coincidencias. Las unidades usan `%h` y la documentación usa `~/` o `<usuario>`.
2. **Cero emails reales:** `git log --all --format='%ae %ce' | sort -u` muestra solo direcciones `noreply` de GitHub. `git log -p --all | grep -nE '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}'` solo encuentra direcciones de ejemplo.
3. **Cero artefactos locales:** ningún directorio interno de trabajo, `*.sqlite3`, `*.db`, `.env*`, `state*.json`, `events*.jsonl`, `__pycache__/` ni copias temporales. Hay que confirmarlo con `git ls-files` y con un `.gitignore` que los incluya.
4. **Cero secretos:** `git log -p --all | grep -nE 'discord(app)?\.com/api/webhooks/|ghp_[A-Za-z0-9]{20,}|github_pat_|gho_|sk-[A-Za-z0-9_-]{20,}|sk-ant-|AIza[0-9A-Za-z_-]{30,}|xox[abpr]-|EAA[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY'` devuelve 0. Opcionalmente, se usa `gitleaks detect --log-opts=--all` si la persona responsable lo autoriza como herramienta externa (no es una dependencia).
5. **Si aparece algo en el historial:** no basta con borrarlo en un commit nuevo. Hay que reescribir el historial antes del primer push y, si el secreto llegó a estar expuesto, **revocarlo o rotarlo**.
6. **Sin referencias internas:** sin nombres de máquina, IDs de conversación ni rutas o nombres internos del entorno de desarrollo que no aporten al proyecto público.
7. **Archivos de proyecto obligatorios:** `LICENSE` (la licencia la decide la persona responsable del proyecto; MIT o Apache-2.0 son las candidatas habituales); `SECURITY.md` con un canal privado de reporte (GitHub Private Vulnerability Reporting), versiones soportadas y plazo de respuesta orientativo; un `README` con el alcance de solo lectura y los límites; y este documento.
8. **Configuración del repositorio** (cuando exista el remoto): rama protegida, secret scanning y push protection activados, Dependabot innecesario (no hay dependencias) y Actions desactivadas o con permisos `contents: read`.
9. **Prueba en frío:** clonar en un directorio limpio y temporal fuera del repositorio y comprobar que no falta nada ni sobra nada personal.

---

## 7. Criterios de verificación (pasa/falla)

Las pruebas usan solo `unittest` y dobles (sin red real). Los temporales se redirigen a un directorio de pruebas del proyecto excluido de Git, nunca a `/tmp`, y se limpian al terminar.

| ID | Control | Cómo se verifica | **Pasa** si |
|---|---|---|---|
| **V1** | Sin ejecución dinámica ni shell | `grep -rnE "shell *= *True\|os\.system\|os\.popen\|\beval\(\|\bexec\(\|pickle\|marshal\|__import__\|yaml\.load" sentinel/` | 0 coincidencias |
| **V2** | Cero dependencias de pip | Un script compara cada `import` de `sentinel/` con `sys.stdlib_module_names` y los módulos propios; revisión de `pyproject.toml`/`requirements*.txt` | Todos los imports son de la biblioteca estándar o propios; no hay dependencias declaradas |
| **V3** | HTTPS, allowlist y redirecciones (anti-SSRF) | Pruebas con un validador simulado: `http://host-permitido`, `https://host-no-listado`, redirección a `http://`, a `https://169.254.169.254/`, a un host fuera de la lista, 4 saltos, un host que resuelve a `10.0.0.5`, y `--usage-url http://127.0.0.1:8080` que redirige | Se rechazan todos; solo se acepta `--usage-url` loopback **sin** redirección |
| **V4** | Límites de bytes y zip bomb | Respuesta de `MAX_WIRE + 1` bytes; `Content-Length` excesivo; gzip de ~10 KiB que se expande a 50 MiB; servidor lento más allá del plazo total | Se rechazan todos sin que la memoria del proceso supere unos 64 MiB y dentro de ≤ 20 s |
| **V5** | Parsing seguro | XML con `<!DOCTYPE`, con `<!ENTITY` y con profundidad 1000; feed de 10 000 ítems; JSON con profundidad 100, `NaN` y claves duplicadas | Rechazados, o truncados a los límites con registro; sin `RecursionError` sin capturar |
| **V6** | Salidas inertes (notificación y HTML) | Con `subprocess.run` simulado: título `-u low <b>x</b> & \x1b[31m\u202e`; un enlace `javascript:` en la exportación HTML | El argv tiene `shell=False`, `--` antes del texto, ningún `<`, `>` o `&` ASCII, ni `\x1b` ni bidi, y longitudes ≤ 80/300; el HTML lleva todo escapado, la CSP presente y ningún `javascript:`; si `notify-send` falla, `alert_pending: true` y código de salida ≠ 0 |
| **V7** | Persistencia atómica y anti-TOCTOU | Symlink en `state.json` hacia un archivo testigo; hardlink (`nlink = 2`); FIFO; segunda instancia simultánea; fallo simulado entre `fsync` y `os.replace`; permisos | Rechaza el symlink y el testigo queda intacto; rechaza el hardlink; no cuelga con la FIFO; la segunda instancia sale con 0 por `flock`; el estado anterior queda intacto; directorio `0700` y archivos `0600` |
| **V8** | Confianza y regresión del 18/12 | Fixture: entrada de `airesetalert.com` con la cita «OK fine. Reset landing tomorrow by 4pm PST. Merry GPT-6.3 Astra.» de @thsottiaux, `published_at = 2026-12-18T21:41-08:00` | `urgencia = alta`, `confianza = reportado` (no `confirmado`), cita literal conservada, `deadline_utc = 2026-12-20T00:00:00Z`, hora local mostrada `2026-12-19 21:00 CLST`, notificación `critical`. Además, ninguna señal llega a `confirmado` sin `evidence_url` HTTPS oficial |
| **V9** | Unidades systemd endurecidas y portables | `systemd-analyze --user verify`; `grep` de cada directiva de §4.1 en el perfil instalado; `grep -n "/home/" sentinel/systemd/` | La verificación no da errores; están todas las directivas del perfil instalado (si es el A, con el motivo registrado); 0 rutas absolutas de usuario; `Type=oneshot` con temporizador `OnBootSec` + `OnUnitActiveSec` |
| **V10** | Publicación limpia | Checklist §6, puntos 1 a 4, sobre `git log -p --all`; existencia de `LICENSE`, `SECURITY.md` y `.gitignore` con `*.sqlite3`, `.env*`, `state*.json` | 0 coincidencias en todos los escaneos y los tres archivos presentes |

La auditoría final se considera **conforme** solo si los diez controles pasan. Un control que no pueda ejecutarse (por ejemplo, V9 sin systemd disponible) se declara **no verificado** con su motivo; nunca se da por aprobado.
