# ai-reset-sentinel — Arquitectura, publicación y lanzamiento

Documento de producto y lanzamiento del proyecto open-source `ai-reset-sentinel`: un centinela local de **solo lectura** que detecta reinicios globales de cuota y créditos gratuitos oficiales de Gemini/Antigravity, OpenAI Codex y Anthropic Claude, y publica un JSON público estándar (`latest_alerts.json`) que cualquier cliente puede consumir sin cuentas, cookies ni backend central.

> Estado: borrador de arquitectura y plan de lanzamiento. No contiene credenciales, tokens, rutas locales privadas, correos ni datos personales. Todas las URLs de ejemplo usan dominios genéricos o marcadores `<OWNER>`.

---

## 1. Resumen ejecutivo

| Dimensión | Decisión |
|---|---|
| Nombre del repositorio | `ai-reset-sentinel` (alternativas: `reset-sentinel`, `ai-quota-sentinel`) |
| Licencia | MIT |
| Coste de operación | `$0` con GitHub Pages / Releases y ejecución local |
| Modelo de datos | Un único contrato público: `latest_alerts.json` |
| Núcleo | Daemon local en Python (solo lectura, sin credenciales) |
| Clientes | Extensión Manifest V3 + webhook Discord + Telegram/ntfy + WhatsApp Cloud API (opcional) |
| Publicación | GitHub Actions: CI, CodeQL, gitleaks, espejo estático y release semver `v0.1.0` |
| Principio irrenunciable | No automatizar cuentas de X, no scrapear WhatsApp Web, no almacenar datos personales |

---

## 2. Problema y principios

### 2.1 Problema real

Los proveedores de IA anuncian reinicios de cuota o créditos gratuitos en canales dispersos: X, changelogs oficiales, páginas de estado, newsletters y filtraciones. El usuario se entera cuando su límite ya está agotado o cuando el reinicio ya pasó. La información existe, pero llega tarde, incompleta o mezclada con rumores sin distinguir fuente ni confianza.

### 2.2 Principios de diseño

1. **Solo lectura:** el proyecto no modifica cuotas, no inicia sesión, no guarda cookies, no usa API keys del usuario y no escribe en servicios de terceros.
2. **Sin automatizar cuentas de X:** la API oficial es de pago y automatizar una cuenta logueada dispara desafíos anti-bot. Se usan fuentes públicas y RSS; cualquier cuenta de X es solo lectura humana ocasional.
3. **Transparencia epistémica:** cada alerta distingue `oficial`, `observado` y `rumor`, e incluye `confidence` y `source_url`.
4. **Contrato único:** todo el ecosistema consume el mismo `latest_alerts.json` versionado.
5. **Coste cero:** sin servidor ni base de datos central. Espejo estático en GitHub Pages/Releases.
6. **Seguridad por defecto:** validación estricta de esquema, URLs `http`/`https`, tamaños acotados, sin HTML dinámico, secretos solo por entorno.
7. **Sin telemetría ni datos personales:** nada de tracking, correos, teléfonos ni identificadores de usuario.

---

## 3. Arquitectura multiplataforma

```
                        ┌──────────────────────────────────────────────┐
                        │        Fuentes públicas (solo lectura)       │
                        │  changelogs · status pages · RSS · anuncios  │
                        │  búsquedas públicas · documentos oficiales   │
                        └──────────────────────┬───────────────────────┘
                                               │ HTTP GET / parseo
                                               ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                        DAEMON LOCAL (Python, $0)                             │
│  collectors → dedupe SQLite → clasificador → validador de esquema            │
│  genera: latest_alerts.json + historial local acotado                        │
│  Nunca llama a APIs autenticadas del usuario ni modifica cuotas              │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │ escribe archivo / publica en repo
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                     latest_alerts.json (contrato público)                    │
│  schema_version · generated_at · alerts[]                                    │
└───────┬───────────────────────┬───────────────────────┬──────────────────────┘
        │                       │                       │
        ▼                       ▼                       ▼
┌───────────────┐     ┌───────────────────┐     ┌──────────────────────────────┐
│ Espejo $0     │     │ Extensión MV3     │     │ Notificadores                │
│ GitHub Pages  │◄────┤ Popup + alarmas   │     │ Discord webhook              │
│ GitHub Release│     │ Notificaciones    │     │ Telegram Bot API             │
│ raw/static    │     │ storage.local     │     │ ntfy autoalojado             │
└───────────────┘     └───────────────────┘     │ WhatsApp Cloud API (opcional)│
                                                 └──────────────────────────────┘
```

### 3.1 Componentes

| Componente | Responsabilidad | Entradas | Salidas | Permisos |
|---|---|---|---|---|
| **Colector** | Leer fuentes públicas y normalizar texto | Páginas oficiales, RSS, búsquedas web públicas | Ítems con URL, fecha y fuente | Red saliente HTTP(S) de solo lectura |
| **Almacén local** | Deduplicar y conservar historial | Ítems normalizados | Claves vistas | SQLite local |
| **Clasificador** | Etiquetar tipo, severidad y confianza | Texto público acotado | Alertas candidatas | Opcional: modelo gratuito; nunca credenciales del usuario |
| **Validador** | Garantizar el contrato JSON | Alertas candidatas | `latest_alerts.json` válido | Ninguno |
| **Espejo estático** | Servir el JSON sin backend | `latest_alerts.json` | HTTPS público con CORS | Escritura solo en Pages/Release |
| **Extensión MV3** | Consultar, mostrar, deduplicar y notificar | JSON configurado | UI local + notificaciones | `alarms`, `notifications`, `storage`, host opcional |
| **Notificadores** | Reenviar alertas urgentes a un canal | JSON público + secreto por entorno | Mensaje en Discord/Telegram/ntfy/WhatsApp | Token del canal solo en entorno |

### 3.2 Fronteras de confianza

- **Local del usuario:** daemon, SQLite y `chrome.storage.local`. Nada sale salvo el JSON público y las peticiones de lectura a fuentes.
- **Público:** `latest_alerts.json` y los assets estáticos. Tratados como datos no confiables por los clientes: siempre se validan y sanean al consumir.
- **Secretos:** webhook de Discord, token de Telegram, token de Meta o credenciales de publicación viven en variables de entorno o *secrets* de GitHub Actions. Nunca en el repositorio.
- **Terceros:** cada cliente envía solo el contenido de la alerta pública al canal elegido. No se envían identificadores de usuario ni metadatos locales.

---

## 4. Contrato `latest_alerts.json`

### 4.1 Esquema

```json
{
  "schema_version": "1.0",
  "generated_at": "2026-12-19T12:00:00Z",
  "source": "ai-reset-sentinel",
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

### 4.2 Campos

| Campo | Tipo | Obligatorio | Reglas |
|---|---|---|---|
| `schema_version` | string | Sí | SemVer mayor.menor; versión actual `1.0` |
| `generated_at` | string ISO 8601 UTC | Sí | Fecha de generación del archivo |
| `source` | string | No | Identificador del emisor (`ai-reset-sentinel`) |
| `alerts` | array | Sí | Máximo 200 elementos publicados |
| `alerts[].id` | string | Sí | Estable y único por evento; `[A-Za-z0-9._:-]`, ≤ 120 |
| `alerts[].provider` | string | Sí | Slug: `gemini`, `antigravity`, `codex`, `openai`, `claude`, `anthropic`, `other` |
| `alerts[].severity` | enum | Sí | `critica` > `alta` > `media` > `baja` |
| `alerts[].title` | string | Sí | ≤ 180, texto plano |
| `alerts[].summary` | string | No | ≤ 600, texto plano |
| `alerts[].plan` | string | No | `free`, `plus`, `pro`, `team`, `unknown`… |
| `alerts[].starts_at` | string ISO 8601 | No | Inicio de la ventana o evento |
| `alerts[].ends_at` | string ISO 8601 | No | Fin estimado o confirmado |
| `alerts[].published_at` | string ISO 8601 | No | Fecha de publicación de la fuente |
| `alerts[].source_url` | string | No | Solo `http`/`https`; ≤ 2048 |
| `alerts[].source_type` | enum | Sí | `oficial`, `observado`, `rumor`, `otro` |
| `alerts[].confidence` | enum | Sí | `alta`, `media`, `baja` |
| `alerts[].tags` | array de string | No | Máximo 8, cada una ≤ 40 |

### 4.3 Semántica

- **`oficial`:** comunicado del proveedor o fuente primaria verificable.
- **`observado`:** reinicio detectado por evidencia técnica o patrón reproducible, sin anuncio formal.
- **`rumor`:** mención pública no confirmada; se muestra con confianza baja y nunca como hecho.
- **Severidad:** no implica cambio de cuota automático. `critica`/`alta` solo disparan notificaciones; la decisión final es del usuario en la fuente oficial.
- **Compatibilidad:** cambios compatibles añaden campos opcionales sin subir el número mayor. Un cambio incompatible sube a `2.0` y los clientes deben rechazar versiones mayores desconocidas.

### 4.4 Campos opcionales del emisor de referencia

El daemon de referencia añade metadatos de salud en la raíz (`last_run`, `sources_ok`, `sources_failed`, `notify_failed`) y, por alerta, campos informativos como `key`, `deadline_utc`, `deadline_local`, `categoria`, `urgencia`, `confianza`, `etiqueta` y `precision`. Los clientes deben ignorar campos desconocidos y seguir usando los campos canónicos de la tabla anterior; `severity` ya transporta el valor normalizado de urgencia y `starts_at` el de `deadline_utc`.

### 4.5 Publicación del espejo

1. **GitHub Pages:** `https://<OWNER>.github.io/ai-reset-sentinel/latest_alerts.json`, CORS abierto, `$0`.
2. **GitHub Releases:** asset adjunto a cada release o tag de datos; `$0`, versionado e inmutable.
3. **raw.githubusercontent.com:** acceso directo al archivo de la rama `main`; útil para pruebas, con caché variable.
4. **Local:** `http://localhost:<PUERTO>/latest_alerts.json` para pruebas y desarrollo.

Los clientes deben usar `cache: no-store` o revalidar con `ETag` para no mostrar datos obsoletos.

---

## 5. Daemon local de referencia

Responsabilidad: producir `latest_alerts.json` a partir de fuentes públicas sin autenticación.

- **Recolección:** changelogs oficiales, páginas de estado, RSS/Atom, feeds públicos de YouTube y búsquedas web puntuales. Sin cookies ni sesiones de X.
- **Deduplicación:** clave `id|starts_at` en SQLite local; retención acotada.
- **Clasificación:** reglas deterministas primero; clasificador gratuito opcional solo con texto público y límite de tamaño.
- **Salida:** JSON validado contra el esquema antes de escribirlo (escritura atómica con archivo temporal + `os.replace`).
- **Ejecución:** manual, `systemd --user` o tarea programada; registro acotado y sin datos sensibles.
- **Fallo controlado:** si una fuente no responde, se publica el estado disponible y se marca `generated_at`; nunca se inventan alertas.

Reglas de seguridad:

- Rechazar esquemas de URL distintos de `http`/`https`.
- Limitar el tamaño de cada respuesta descargada (por ejemplo 2 MB).
- No incrustar credenciales en URLs ni registrarlas en logs.
- No ejecutar contenido descargado; solo parsear texto.
- Separar `fixtures/` (datos sintéticos) de datos reales.

---

## 6. Extensión de navegador (Manifest V3)

Prototipo incluido en `extension/`.

- **Manifiesto endurecido:** `alarms`, `notifications`, `storage`; `optional_host_permissions` y solicitud de permiso solo para el origen configurado; CSP estricta.
- **Ciclo:** alarma cada 15 min → `fetch` sin credenciales → validación y normalización → deduplicación en `chrome.storage.local` → notificación solo para `critica`/`alta`.
- **UI:** popup oscuro, filtro por proveedor, estado de la última consulta, URL editable y botón **Comprobar ahora**.
- **DOM seguro:** solo `createElement` y `textContent`; cero `innerHTML`, cero scripts inline, cero recursos remotos.
- **Enlaces:** solo `http`/`https` validados, con `rel="noopener noreferrer"`.

Detalles de instalación, permisos y requisitos de Chrome Web Store en `extension/README.md`.

---

## 7. Notificadores

| Canal | Mecanismo | Secreto | Coste | Notas |
|---|---|---|---|---|
| Discord | Webhook `POST` con embeds y `allowed_mentions: {"parse": []}` | URL de webhook | Gratis | Ver `bots/DISCORD_WEBHOOK_BLUEPRINT.md` |
| Telegram | Bot API oficial `sendMessage` | Token del bot | Gratis | Un mensaje por lote; respetar límites |
| ntfy | Publicación en tema | Tema largo aleatorio o instancia propia | Gratis / infra propia | Ideal para uso personal |
| WhatsApp | Cloud API oficial de Meta con plantillas aprobadas | Token de Meta + phone number ID | Pago variable | Solo con opt-in; nunca WhatsApp Web no oficial |

---

## 8. Seguridad, privacidad y límites legales

- **Sin afiliación:** el proyecto no está afiliado a Google, OpenAI, Anthropic, Meta, Discord ni Telegram.
- **Sin scraping de X:** no se automatizan sesiones ni se resuelven CAPTCHAs; se usan fuentes públicas y RSS.
- **Sin scraping de WhatsApp Web:** prohibido en la documentación y en el código; riesgo de bloqueo permanente y violación de términos.
- **Datos personales:** el JSON público no debe incluir nombres, correos, teléfonos, tokens, IPs ni identificadores de cuentas.
- **Contenido de terceros:** las alertas enlazan a la fuente; el usuario debe verificar en los canales oficiales antes de tomar decisiones.
- **Sin garantía:** la información puede retrasarse o contener errores; el proyecto se distribuye con licencia MIT sin garantías.
- **Secretos:** escaneo con gitleaks, revisión de dependencias y rotación documentada ante filtración.
- **Cadena de suministro:** minimizar dependencias; fijar versiones de acciones de GitHub por tag mayor revisado y revisar cambios.

---

## 9. Publicación en GitHub paso a paso

### 9.1 Nombre y estructura

Nombre recomendado: **`ai-reset-sentinel`**. Descripción corta del repositorio:

> Read-only open-source sentinel for global quota reset alerts on Gemini, Codex and Claude. Publishes a public latest_alerts.json.

Estructura sugerida:

```
ai-reset-sentinel/
├── .github/
│   └── workflows/
│       ├── ci.yml
│       ├── codeql.yml
│       ├── gitleaks.yml
│       ├── pages.yml
│       └── release.yml
├── .gitignore
├── LICENSE
├── README.md
├── SECURITY.md
├── CONTRIBUTING.md
├── CHANGELOG.md
├── sentinel/
│   ├── __init__.py
│   ├── collectors/
│   ├── classifier.py
│   ├── schema.py
│   └── cli.py
├── fixtures/
│   └── latest_alerts.example.json
├── tests/
│   ├── test_schema.py
│   └── test_cli_fixture.py
├── extension/
│   ├── manifest.json
│   ├── background.js
│   ├── popup.html
│   ├── popup.css
│   ├── popup.js
│   ├── icons/
│   └── README.md
├── bots/
│   └── DISCORD_WEBHOOK_BLUEPRINT.md
├── docs/
│   ├── ECOSYSTEM_AND_LAUNCH.md
│   └── schema/
│       └── latest_alerts.schema.json
└── public/
    └── latest_alerts.json
```

### 9.2 Inicialización del repositorio

```bash
git init -b main
git add .
git commit -m "chore: bootstrap ai-reset-sentinel v0.1.0"
gh repo create <OWNER>/ai-reset-sentinel --public --source=. --remote=origin --push
```

Reglas de protección en `main`:

- Requerir pull request y al menos 1 revisión.
- Requerir checks de CI y CodeQL en verde.
- Bloquear force-push y borrado de la rama.
- Prohibir secretos en el historial (gitleaks en cada push).

### 9.3 Archivos base

`LICENSE`: MIT con copyright `ai-reset-sentinel contributors` (sin nombre personal ni correo).

`SECURITY.md`: canal de reporte mediante *Security Advisories* privadas de GitHub; no publicar detalles explotables en issues abiertos.

`CONTRIBUTING.md`: ejecutar pruebas locales, no incluir credenciales, añadir fixtures sintéticos, respetar el esquema JSON.

`.gitignore` mínimo:

```
__pycache__/
*.pyc
.venv/
.env
.env.*
state/
public/
*.tmp
node_modules/
```

`README.md` con badge de CI (ver 9.8), quick start, enlace al JSON, esquema y aviso de solo lectura.

### 9.4 CI + pruebas

`.github/workflows/ci.yml`:

```yaml
name: CI

on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    strategy:
      matrix:
        python-version: ["3.11", "3.12", "3.13"]
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}

      - uses: actions/setup-node@v4
        with:
          node-version: "20"

      - name: Install test tooling
        run: python -m pip install --upgrade pip pytest ruff

      - name: Lint Python
        run: ruff check .

      - name: Validate JSON fixture against schema
        run: python -m json.tool fixtures/latest_alerts.example.json > /dev/null

      - name: Run tests
        run: pytest -q

      - name: Check extension JavaScript syntax
        run: |
          node --check extension/background.js
          node --check extension/popup.js

      - name: Validate extension manifest JSON
        run: python -m json.tool extension/manifest.json > /dev/null
```

### 9.5 CodeQL

`.github/workflows/codeql.yml`:

```yaml
name: CodeQL

on:
  push:
    branches: [main]
  pull_request:
  schedule:
    - cron: "30 3 * * 1"

permissions:
  security-events: write
  contents: read

jobs:
  analyze:
    runs-on: ubuntu-latest
    strategy:
      fail-fast: false
      matrix:
        language: ["python", "javascript-typescript"]
    steps:
      - uses: actions/checkout@v4
      - uses: github/codeql-action/init@v3
        with:
          languages: ${{ matrix.language }}
      - uses: github/codeql-action/analyze@v3
```

### 9.6 Escaneo de secretos (gitleaks)

`.github/workflows/gitleaks.yml`:

```yaml
name: Secret scan

on:
  push:
  pull_request:

permissions:
  contents: read

jobs:
  gitleaks:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: gitleaks/gitleaks-action@v2
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

Alternativa sin acción de terceros: descargar el binario oficial de gitleaks en el runner y ejecutar `gitleaks detect --source . --redact --exit-code 1`. Configurar `.gitleaks.toml` para permitir fixtures sintéticos claramente falsos si hiciera falta, nunca secretos reales.

### 9.7 Espejo estático en GitHub Pages

`.github/workflows/pages.yml`:

```yaml
name: Publish JSON mirror

on:
  push:
    branches: [main]
  schedule:
    - cron: "0 * * * *"
  workflow_dispatch:

permissions:
  contents: read
  pages: write
  id-token: write

concurrency:
  group: pages
  cancel-in-progress: true

jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Generate alerts JSON
        run: python -m sentinel.cli --output public/latest_alerts.json
      - name: Copy landing page
        run: |
          mkdir -p public
          if [ -f docs/site/index.html ]; then cp docs/site/index.html public/index.html; fi
      - uses: actions/upload-pages-artifact@v3
        with:
          path: public

  deploy:
    needs: build
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    steps:
      - id: deployment
        uses: actions/deploy-pages@v4
```

En la configuración del repositorio: **Settings → Pages → Source: GitHub Actions**. El endpoint público queda en:

```
https://<OWNER>.github.io/ai-reset-sentinel/latest_alerts.json
```

Si el generador requiere secretos opcionales, pasarlos con `${{ secrets.NOMBRE }}` y documentar su ausencia como modo degradado.

### 9.8 Release `v0.1.0`

`.github/workflows/release.yml`:

```yaml
name: Release

on:
  push:
    tags: ["v*"]

permissions:
  contents: write

jobs:
  release:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Package extension
        run: |
          cd extension
          zip -r "../ai-reset-sentinel-extension-${GITHUB_REF_NAME}.zip" .
      - uses: softprops/action-gh-release@v2
        with:
          generate_release_notes: true
          files: ai-reset-sentinel-extension-*.zip
```

Pasos manuales:

```bash
git tag -a v0.1.0 -m "ai-reset-sentinel v0.1.0"
git push origin v0.1.0
gh release view v0.1.0 --web
```

Checklist del release:

- [ ] CI, CodeQL y gitleaks en verde en `main`.
- [ ] `CHANGELOG.md` con sección `v0.1.0`.
- [ ] `latest_alerts.json` de ejemplo validado contra el esquema.
- [ ] ZIP de la extensión adjunto y probado en carga descomprimida.
- [ ] Notas de release con alcance, límites y aviso de proyecto no oficial.
- [ ] `CITATION.cff` opcional si se quiere citar académicamente.

### 9.9 Badge en el README

```markdown
[![CI](https://github.com/<OWNER>/ai-reset-sentinel/actions/workflows/ci.yml/badge.svg)](https://github.com/<OWNER>/ai-reset-sentinel/actions/workflows/ci.yml)
[![CodeQL](https://github.com/<OWNER>/ai-reset-sentinel/actions/workflows/codeql.yml/badge.svg)](https://github.com/<OWNER>/ai-reset-sentinel/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
```

---

## 10. Estrategia de lanzamiento

### 10.1 Antes del lanzamiento (semana -1)

- Repositorio público con README claro, esquema JSON y fixture de ejemplo.
- `latest_alerts.json` real o de demostración accesible por HTTPS en Pages.
- Extensión cargable y ZIP del release probado.
- Issues con plantillas (`bug`, `new-source`, `false-positive`) y etiquetas.
- `SECURITY.md` y política de privacidad de la extensión publicados.
- Captura o GIF corto del popup y del JSON (sin datos personales).
- Verificación de que no hay secretos ni rutas privadas en el historial.

### 10.2 Día de lanzamiento

1. Publicar release `v0.1.0`.
2. Publicar el hilo 1 en X (versión ES y EN en el mismo hilo o en dos publicaciones separadas).
3. Compartir en comunidades técnicas relevantes (foros de IA, Reddit técnico, servidores Discord de desarrolladores) respetando las normas de autopromoción de cada comunidad.
4. Abrir un issue de discusión para propuestas de fuentes y proveedores.
5. Responder preguntas el mismo día y durante las 48 h siguientes.

### 10.3 Mensajes clave

- **Problema:** enterarse tarde de un reinicio de cuota anunciado en X.
- **Solución:** centinela local, open-source, `$0`, sin cuentas, que publica un JSON estándar.
- **Confianza:** 100 % solo lectura; no toca cuentas, cookies ni API keys; distingue oficial/observado/rumor.
- **Extensibilidad:** el JSON lo puede consumir cualquiera: extensión, daemon, bot o web estática.
- **Llamado a la acción:** probar, abrir issues, proponer fuentes y reportar falsos positivos.

### 10.4 Qué evitar

- Prometer reinicios garantizados o "cuentas gratis ilimitadas".
- Presentar rumores como confirmados.
- Spam masivo o mensajes idénticos en muchas comunidades.
- Capturas con datos personales, correos, tokens o rutas locales.
- Recomendar clientes no oficiales de WhatsApp o automatización de X.

### 10.5 Métricas de éxito (sin telemetría)

- Estrellas y forks del repositorio.
- Issues con fuentes nuevas y falsos positivos reportados.
- Descargas del release y del ZIP de la extensión.
- PRs comunitarios aceptados.
- Tiempo medio entre anuncio público y alerta publicada (medido por el propio log local del daemon).

---

## 11. Borradores de hilo para Twitter/X

Los textos usan `github.com/<OWNER>/ai-reset-sentinel` como marcador. Sustituir `<OWNER>` antes de publicar. Sin emojis, sin promesas exageradas y sin mencionar cuentas ajenas.

### Hilo 1 — Problema y solución (ES)

1/6 Perder cuota gratuita de Gemini, Codex o Claude porque el reinicio se anunció en X y te enteraste tarde. Por eso construimos ai-reset-sentinel: un centinela open-source, 100 % solo lectura, que vigila anuncios de reinicio y publica un latest_alerts.json público.

2/6 Qué hace: reúne fuentes oficiales y públicas (changelogs, páginas de estado, RSS) y avisos públicos de X sin automatizar cuentas. Clasifica cada aviso como oficial, observado o rumor, con severidad, confianza y enlace a la fuente.

3/6 Qué NO hace: no inicia sesión, no guarda cookies, no toca tu cuenta ni tus API keys, no scrapea tu feed y no cambia cuotas. Solo lee información pública y la normaliza en alertas verificables.

4/6 La salida es un único JSON estándar: latest_alerts.json. Cualquier cliente puede consumirlo: daemon local, extensión de navegador, bot de Discord o Telegram, o un espejo estático en GitHub Pages a coste $0.

5/6 Incluye una extensión Manifest V3 que consulta ese JSON cada 15 minutos, deduplica en local y notifica solo urgencias. Sin all_urls, sin innerHTML, sin scripts remotos y con permisos mínimos.

6/6 Código abierto, MIT, sin telemetría. Repo: github.com/<OWNER>/ai-reset-sentinel. Issues y fuentes nuevas son bienvenidas.

### Hilo 1 — Problem and solution (EN)

1/6 Losing free Gemini, Codex or Claude quota because the reset was announced on X and you found out too late. That is why we built ai-reset-sentinel: an open-source, 100% read-only sentinel that watches reset announcements and publishes a public latest_alerts.json.

2/6 What it does: collects official and public sources (changelogs, status pages, RSS) and public X announcements without automating any account. Each alert is tagged official, observed or rumor, with severity, confidence and a source link.

3/6 What it does NOT do: no login, no cookies, no access to your account or API keys, no feed scraping, no quota changes. It only reads public information and normalizes it into alerts you can verify.

4/6 Output is one standard JSON file: latest_alerts.json. Any client can consume it: local daemon, browser extension, Discord or Telegram bot, or a static GitHub Pages mirror at $0 cost.

5/6 Ships with a Manifest V3 extension that polls that JSON every 15 minutes, deduplicates locally and only notifies urgent alerts. No all_urls, no innerHTML, no remote scripts, minimal permissions.

6/6 Open source, MIT, no telemetry. Repo: github.com/<OWNER>/ai-reset-sentinel. Issues and new sources are welcome.

### Hilo 2 — Arquitectura (ES)

1/6 Cómo está diseñado ai-reset-sentinel: un daemon local produce latest_alerts.json y todo lo demás lo consume. Un contrato, muchos clientes.

2/6 El daemon solo lee fuentes públicas: changelogs, páginas de estado, RSS y búsquedas públicas. Nada de sesiones de X ni CAPTCHAs. Cada alerta incluye source_url, source_type (oficial/observado/rumor), severity y confidence.

3/6 El JSON se publica como espejo estático en GitHub Pages o como asset de un Release. Coste $0, sin backend, sin base de datos central y sin cuentas de usuario.

4/6 Clientes incluidos: extensión MV3 para Chrome/Edge/Brave/Firefox, blueprint de webhook para Discord y comparativa de Telegram/ntfy. WhatsApp solo mediante Cloud API oficial, nunca scraping de WhatsApp Web.

5/6 Seguridad por diseño: solo lectura, secretos fuera del repo, validación de esquema, límites de tamaño, allowlist de URLs http/https, allowed_mentions vacío en Discord y permisos opcionales por origen en la extensión.

6/6 Código, workflows de CI, CodeQL, gitleaks y release v0.1.0 en github.com/<OWNER>/ai-reset-sentinel. Pruébalo y rompe el diseño con issues.

### Hilo 2 — Architecture (EN)

1/6 How ai-reset-sentinel is designed: a local daemon produces latest_alerts.json and everything else consumes it. One contract, many clients.

2/6 The daemon only reads public sources: changelogs, status pages, RSS and public searches. No X sessions, no CAPTCHAs. Every alert includes source_url, source_type (official/observed/rumor), severity and confidence.

3/6 The JSON is mirrored as a static file on GitHub Pages or as a release asset. $0 cost, no backend, no central database, no user accounts.

4/6 Included clients: a Manifest V3 extension for Chrome/Edge/Brave/Firefox, a Discord webhook blueprint and a Telegram/ntfy comparison. WhatsApp only through the official Cloud API, never WhatsApp Web scraping.

5/6 Secure by design: read-only, secrets outside the repo, schema validation, size limits, http/https URL allowlist, empty allowed_mentions on Discord and optional per-origin permissions in the extension.

6/6 Code, CI, CodeQL, gitleaks and the v0.1.0 release at github.com/<OWNER>/ai-reset-sentinel. Try it and break the design with issues.

### Hilo 3 — Lanzamiento y llamada a feedback (ES)

1/6 Lanzamos ai-reset-sentinel v0.1.0: un radar open-source para no volver a enterarte tarde de un reinicio de cuota gratuita de Gemini, Codex o Claude.

2/6 El problema es real: el reinicio se anuncia en X o en un changelog, pero tu límite ya se agotó. Ver el aviso cuando ya da igual no sirve.

3/6 Nuestra propuesta: leer solo fuentes públicas, normalizar la información, publicar latest_alerts.json y dejar que tu cliente favorito te avise.

4/6 100 % solo lectura y sin datos personales: sin logins, sin cookies, sin API keys y sin scrapers de X. Cada alerta distingue oficial, observado y rumor.

5/6 v0.1.0 incluye daemon, extensión MV3, esquema JSON y blueprint de notificadores. Licencia MIT. Repo: github.com/<OWNER>/ai-reset-sentinel

6/6 Qué nos falta: fuentes fiables, proveedores que monitorizar y feedback sobre falsos positivos. Si usas cuotas gratuitas, abre un issue y cuéntanos tu caso.

### Hilo 3 — Launch and feedback request (EN)

1/6 We are launching ai-reset-sentinel v0.1.0: an open-source radar so you never find out late about a free Gemini, Codex or Claude quota reset again.

2/6 The problem is real: the reset is announced on X or in a changelog, but your limit is already gone. Seeing the notice when it no longer matters is useless.

3/6 Our approach: read only public sources, normalize the data, publish latest_alerts.json and let your favorite client notify you.

4/6 100% read-only and no personal data: no logins, no cookies, no API keys, no X scrapers. Every alert distinguishes official, observed and rumor.

5/6 v0.1.0 includes the daemon, a Manifest V3 extension, the JSON schema and notifier blueprints. MIT license. Repo: github.com/<OWNER>/ai-reset-sentinel

6/6 What we need: reliable sources, providers to watch and false-positive feedback. If you rely on free quotas, open an issue and share your case.

---

## 12. Propuesta para Discord Bot y WhatsApp Bot

### 12.1 Discord (webhook o bot)

| Aspecto | Webhook (recomendado v0.1) | Bot completo |
|---|---|---|
| Coste | Gratis | Gratis (hosting propio o runner) |
| Complejidad | Baja: un `POST` JSON | Media: gateway, intents, comandos slash |
| Mantenimiento | Mínimo; rotar webhook si se filtra | Alto: conexión persistente, permisos, actualizaciones |
| Privacidad | Solo se envía la alerta pública al canal | Igual, más almacenamiento de configuración por servidor |
| Riesgo | Bajo respetando límites | Medio si se añaden comandos o datos de usuarios |
| Viabilidad | Alta; blueprint listo en `bots/DISCORD_WEBHOOK_BLUEPRINT.md` | Solo si la comunidad pide suscripción por canal/proveedor |

**Decisión:** lanzar primero el webhook. Un bot completo con comandos `/suscribir`, `/estado` y filtros por proveedor se plantea en `v0.3.0` solo si hay demanda real, preferiblemente como bot sin almacenar datos personales (configuración por `guild_id` y `channel_id` mínimos).

Controles obligatorios:

- `allowed_mentions: {"parse": []}` para evitar `@everyone` accidental.
- Embeds acotados y truncados.
- Reintentos solo en `429` y `5xx` con backoff.
- URL de webhook validada contra `https://discord.com/api/webhooks/<id>/<token>` y cargada desde variable de entorno.
- Sin comandos que ejecuten código, abran URLs arbitrarias o pidan tokens.

### 12.2 WhatsApp (solo Cloud API oficial)

| Aspecto | Detalle |
|---|---|
| Vía permitida | WhatsApp Business Cloud API de Meta |
| Vía prohibida | WhatsApp Web automatizado, librerías no oficiales, scraping con cookies o sesiones |
| Coste | Variable por país y categoría; las plantillas suelen tener tarifa y las conversaciones de servicio dentro de la ventana de 24 h pueden ser gratuitas. Verificar tarifa vigente |
| Requisitos | Meta Business, app, número dedicado, verificación, token, plantilla *utility* aprobada y opt-in del destinatario |
| Mantenimiento | Alto: revisión de plantillas, calidad del número, rotación de tokens, gestión de webhooks |
| Privacidad | Meta procesa los mensajes; se requiere aviso de privacidad y consentimiento explícito |
| Viabilidad | Baja como canal por defecto; media solo si una comunidad concreta lo pide y asume coste y opt-in |

**Decisión:** no incluirlo en `v0.1.0`. Documentar la arquitectura oficial y ofrecer Telegram/ntfy como alternativas gratuitas y de menor mantenimiento. Si se implementa más adelante, debe ser un módulo opcional que:

1. Lea el mismo `latest_alerts.json`.
2. Use plantillas aprobadas con parámetros acotados.
3. Envíe solo a destinatarios con opt-in registrado.
4. Guarde tokens en un gestor de secretos.
5. Incluya una forma sencilla de baja.
6. Nunca use automatización de WhatsApp Web.

### 12.3 Matriz de decisión

| Criterio | Discord webhook | Telegram Bot | ntfy | WhatsApp Cloud API |
|---|---|---|---|---|
| Coste | $0 | $0 | $0 / infra propia | Pago variable |
| Esfuerzo inicial | Bajo | Bajo | Muy bajo | Alto |
| Mantenimiento | Bajo | Bajo | Muy bajo | Alto |
| Privacidad | Canal controlado | Servidores Telegram | Control propio si se autoaloja | Meta |
| Requiere opt-in | No (canal propio) | No (chat propio) | No | Sí, obligatorio |
| Riesgo de bloqueo | Bajo | Bajo | Muy bajo | Bajo usando API oficial |
| Prioridad | 1 | 2 | 3 | 4 |

---

## 13. Roadmap

- **v0.1.0:** daemon mínimo con fixtures, esquema `latest_alerts.json`, extensión MV3, blueprint de Discord, CI/CodeQL/gitleaks, Pages y release inicial.
- **v0.2.0:** más fuentes oficiales (changelogs y status pages), mejor deduplicación, plantillas de issues, pulido de la extensión y de la documentación de esquema.
- **v0.3.0:** notificador Telegram incluido, bot de Discord opcional solo con demanda, página de historial estática y verificación de firmas/checksums en releases.
- **Exploratorio:** módulo WhatsApp Cloud API con opt-in y plantillas, siempre separado y desactivado por defecto.

---

## 14. Checklist final de verificación

- [ ] `latest_alerts.json` cumple el esquema y no contiene datos personales.
- [ ] El daemon no usa credenciales de los proveedores ni automatiza X.
- [ ] La extensión usa solo `createElement`/`textContent` y no declara `<all_urls>`.
- [ ] Los notificadores validan la URL del webhook y envían `allowed_mentions` vacío.
- [ ] WhatsApp se documenta únicamente con Cloud API oficial y opt-in.
- [ ] No hay tokens, webhooks reales, correos ni rutas locales privadas en el repositorio.
- [ ] CI, CodeQL y gitleaks pasan en `main`.
- [ ] Release `v0.1.0` publicado con ZIP de extensión y notas.
- [ ] Badges visibles en el README.
- [ ] Hilos de lanzamiento revisados con `<OWNER>` sustituido.
