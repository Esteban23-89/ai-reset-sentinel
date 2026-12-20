# Guía de contribución — `ai-reset-sentinel`

¡Gracias por ayudar a que nadie vuelva a perder un reinicio global de cuota o una ventana de créditos oficiales por culpa de las zonas horarias!

`ai-reset-sentinel` mantiene principios muy estrictos: **solo lectura**, **cero dependencias externas en el núcleo (`sentinel/`)**, **privacidad por diseño** y **fuentes verificables con evidencia**.

## Cómo añadir una nueva fuente verificable

Antes de abrir un Pull Request para agregar una fuente a `sentinel/ai_reset_sentinel/sources.py` y [`docs/SOURCES_CATALOG.md`](docs/SOURCES_CATALOG.md), asegúrate de cumplir estos criterios:

### 1. Evidencia obligatoria y nivel de confianza
Toda fuente nueva debe documentar en el PR:
- **Proveedor o ámbito cubierto** (`antigravity`, `codex`, `claude`, u otro proveedor con alcance aprobado).
- **Nivel de confianza explícito:**
  - `oficial`: changelogs oficiales, páginas de estado (`status.*.com`) o blogs/releases oficiales (Atom/RSS).
  - `rastreador`: agregadores públicos dedicados a monitorear reinicios con salida estructurada estable (RSS/JSON/HTML público ligero).
  - `comunidad`: señales tempranas de discusión pública (p. ej. APIs públicas de solo lectura); nunca deben etiquetarse ni promoverse como confirmación oficial de reinicio de cuota personal.
- **Ejemplo real de anuncio histórico o estructura observable** que demuestre que la fuente efectivamente publica información útil sobre reinicios, límites o créditos.

### 2. Cero scraping invasivo (regla no negociable)
- **Solo HTTPS público y abierto** (`GET` de solo lectura).
- **Prohibido** requerir login, cookies, API keys privadas, tokens de sesión o cabeceras que suplanten navegadores humanos.
- **Prohibido** añadir dominios `x.com` / `twitter.com` directamente o fuentes protegidas por muros CAPTCHA/anti-bot.
- Respeta los límites de red del núcleo: tamaño máximo descargado (`1,5 MiB` comprimidos / `3 MiB` descomprimidos), timeout acotado y frecuencia conservadora.

### 3. Pruebas con fixtures offline (obligatorio)
Ninguna prueba automatizada puede depender de internet en vivo:
- Guarda un **fixture sintético o anonimizado** (HTML, XML/Atom o JSON reducido) dentro del directorio de pruebas.
- Añade casos de prueba `unittest` que verifiquen:
  1. Extracción correcta de título, proveedor, fecha/hora y enlace.
  2. Conversión correcta de zona horaria (incluyendo `PST`/`PDT`/`UTC` → zona local IANA) cuando el anuncio incluya marca horaria.
  3. Deduplicación idempotente (ejecutar dos veces el mismo fixture no genera alertas duplicadas).
  4. Manejo seguro de respuestas malformadas, vacías o con HTML peligroso (escape estricto).

## Flujo de desarrollo y pruebas locales

1. Haz un *fork* del repositorio y crea una rama descriptiva:
   ```bash
   git checkout -b feat/source-nombre-fuente
   ```
2. Mantén el núcleo en `sentinel/` **100 % Python 3.11+ biblioteca estándar** (`dependencies = []` en `sentinel/pyproject.toml`).
3. Ejecuta la batería completa de pruebas offline sin generar bytecode ni tocar red externa:
   ```bash
   PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=sentinel python3 -B -m unittest discover -s tests -v
   ```
4. Verifica antes de hacer commit que no incluyes artefactos locales ni datos personales:
   - Sin `state.json`, `latest_alerts.json`, `dashboard.html`, `.env` ni `*.gpg`.
   - Sin rutas absolutas de tu equipo, correos personales ni tokens en fixtures o logs.

## Convenciones para Pull Requests

- **PRs pequeños y enfocados:** un cambio lógico por PR (una fuente, una corrección del parser, una mejora de la extensión o un conector de `bots/`).
- **Describe el «qué» y el «por qué»:** incluye la salida de `unittest` en la descripción del PR.
- **Documentación sincronizada:** si cambias argumentos CLI, fuentes o garantías de seguridad, actualiza en el mismo PR [`README.md`](README.md), [`docs/SOURCES_CATALOG.md`](docs/SOURCES_CATALOG.md) y [`docs/SECURITY_ARCHITECTURE.md`](docs/SECURITY_ARCHITECTURE.md) según corresponda.

## Código de conducta

Mantén un trato respetuoso, técnico y constructivo en issues, revisiones y discusiones. Los reportes de seguridad deben enviarse en privado siguiendo [`SECURITY.md`](SECURITY.md).
