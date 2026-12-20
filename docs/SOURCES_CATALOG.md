# Catálogo de fuentes — `ai-reset-sentinel`

*Proyecto open-source de solo lectura. Actualizado: 2026-12-19.*

> **Nota de rigor:** Fuentes públicas contrastadas de forma manual y documental. No se usa scraping evasivo, cookies, login ni bypass de CAPTCHAs. Las fuentes no verificadas en vivo quedan marcadas explícitamente.

---

## 1. Tabla maestra por proveedor

| Proveedor | Cuentas X oficiales *(solo enlace manual)* | Página de estado oficial | Changelog / Releases *(público)* | Rastreador público *(agregador)* | Docs de reinicios / uso |
|---|---|---|---|---|---|
| **Google Gemini / Antigravity / Gemini CLI** | `@_mohansolo` (Varun Mohan · Antigravity), `@GoogleDeepMind`, `@GeminiApp` | `https://status.cloud.google.com/` *(Web pública · oficial)* | `https://antigravity.google/docs/changelog` *(Web)* · `https://github.com/google-gemini/gemini-cli/releases.atom` *(Atom público)* | `https://airesetalert.com/en/gemini/` *(HTML público · confianza media)* · `https://geminireset.com/feed.xml` *(RSS público · confianza media)* | `https://antigravity.google/pricing` · `https://discuss.ai.google.dev/` *(Foro oficial)* |
| **OpenAI Codex / ChatGPT Work** | `@thsottiaux` (Thibault "Tibo" Sottiaux · Codex), `@OpenAI` | `https://status.openai.com/` *(Web / RSS oficial)* | `https://github.com/openai/codex/releases.atom` *(Atom público)* · `https://developers.openai.com/codex/changelog` *(Web)* | `https://airesetalert.com/en/` *(HTML público · confianza media)* | `https://help.openai.com/help/center/articles/how-resets-work-in-codex` · `https://chatgpt.com/codex/settings/usage` *(requiere sesión)* |
| **Anthropic Claude / Claude Code** | `@ClaudeDevs`, `@AnthropicAI` | `https://status.anthropic.com/` *(Web / RSS oficial)* | `https://github.com/anthropics/claude-code/releases.atom` *(Atom público)* | `https://airesetalert.com/en/claude-code/` *(HTML público · confianza media)* | `https://support.anthropic.com/en/articles/11013725-what-is-a-limit-reset` · `https://claude.ai/settings/usage` *(requiere sesión)* |

> **Nota sobre corrección:** los identificadores de cuenta X (`@_mohansolo` = Antigravity, `@thsottiaux` = Codex) y las rutas exactas de `airesetalert.com` (`/en/`, `/en/gemini/`, `/en/claude-code/`) están verificadas en vivo contra el servicio actual; las páginas de panel de uso requieren navegador con sesión y nunca se automatizan.

### Leyenda de estado y confianza

| Etiqueta | Significado |
|---|---|
| `RSS/Atom público` | Feed legible sin cookies ni tokens. |
| `API pública sin auth` | Endpoint JSON público sin credenciales. |
| `Web pública` | HTML público accesible por GET pasivo. |
| `Solo referencia manual / sesión` | Exige sesión o bloquea automatización (p. ej. X, paneles de uso). |
| `Confianza alta` | Comunicación oficial del proveedor o estado verificado. |
| `Confianza media` | Rastreador/agregador comunitario con enlace a fuente primaria. |
| `Confianza baja` | Pista o rumor comunitario pendiente de corroborar. |

---

## 2. Detección temprana de pistas / rumores (100 % pasivo)

| Fuente | Tipo | Uso permitido | Notas |
|---|---|---|---|
| **Hacker News Algolia API** (`https://hn.algolia.com/api/v1/search_by_date`) | `API pública sin auth` | **Sí** *(15 min)* | Pistas de la comunidad (`codex reset`, `antigravity reset`, `claude reset`). Siempre etiquetar como `rumor_o_pista` (`confianza: baja`). |
| **Google AI Developers Forum** (`https://discuss.ai.google.dev/`) | `Web pública` | **Sí** *(enlace/consulta respetuosa)* | Reportes de degradación o solicitudes de reset. |
| **GitHub Releases Atom** (`openai/codex`, `anthropics/claude-code`, `google-gemini/gemini-cli`) | `RSS/Atom público` | **Sí** *(15–30 min con ETag)* | Nuevas versiones suelen preceder o acompañar cambios de límites y resets. |
| **Blogs oficiales** (`blog.google/technology/google-deepmind/rss/`, `blog.google/technology/ai/rss/`, `openai.com/blog`, `anthropic.com/news`) | `RSS/Web pública` | **Sí** *(30 min)* | Revisar disponibilidad real de feed RSS antes de activarlo (sin inventar endpoints). |
| **X / Twitter directo (`x.com/<handle>`)** | `Solo referencia manual / sesión` | **No automatizar** | Requiere cookies/sesión y dispara desafíos anti-bot/CAPTCHA. Conservar solo como enlace de verificación manual tras alerta. |
| **Reddit / foros protegidos por Cloudflare** | `Protegida` | **No automatizar** | Prohibido sortear anti-bot, rate-limits o CAPTCHAs. |

---

## 3. Fuentes de ofertas y créditos gratuitos oficiales

Solo incluir promociones **verificables en dominios oficiales del proveedor** (sin enlaces de referidos ni promesas no comprobadas):

- **Google:** `https://antigravity.google/pricing`, `https://cloud.google.com/free` *(sin verificar en vivo monto/plazo vigente en esta revisión)* y `https://aistudio.google.com/`.
- **OpenAI:** `https://openai.com/pricing` y programas oficiales publicados en `https://developers.openai.com/` *(verificar condiciones vigentes antes de anunciar)*.
- **Anthropic:** `https://www.anthropic.com/pricing` y `https://support.anthropic.com/` *(los bonos únicos aparecen también como tarjetas de reinicio en `claude.ai/settings/usage`)*.
- **Agregadores de reinicios y bonos:** `https://airesetalert.com/en/` (Codex), `/en/gemini/` (Antigravity) y `/en/claude-code/` (Claude Code), que diferencian reinicio global vs *reset card*/bono.

> Las cifras concretas de créditos de prueba (ej. montos promocionales o becas OSS/académicas) cambian con frecuencia: **no fijar montos en código ni en alertas** sin enlace oficial vigente y fecha de comprobación.

---

## 4. Reglas de verificación anti-humo

| Estado | Criterio | Nivel de alerta |
|---|---|---|
| `anuncio_oficial_confirmado` | Enlace directo del proveedor (status, docs, changelog, release o post oficial verificado en `x.com/<handle>/status/...`). | **Crítica / Alta** (con plazo convertido a zona local). |
| `rastreador_secundario` | Publicación en `airesetalert.com` o `geminireset.com/feed.xml` con fecha UTC y enlace al tuit/fuente. | **Alta** (marcando *"verificar en el enlace oficial"*). |
| `pista_sin_confirmar` | Mención única en Hacker News o foro comunitario sin respaldo oficial ni rastreador. | **Media** (etiquetar explícitamente *"Rumor / sin confirmar"*). |
| `falso_positivo` | Anuncio desmentido, repetido o fuera de ventana sin efecto real. | **Descartada** (solo registro histórico). |

---

## 5. Frecuencia de consulta respetuosa

| Tipo de fuente | Intervalo recomendado | Control HTTP |
|---|---|---|
| **Rastreadores de reinicios (`airesetalert`, `geminireset`)** | **15 min** (+ `OnBootSec=90s`) | `ETag` / `If-None-Match` cuando el servidor lo soporte; timeout 8 s; máx. 1,5 MiB. |
| **Páginas de estado / RSS oficiales** | **15 min** | `If-Modified-Since` / `ETag`; ignorar `304 Not Modified`. |
| **GitHub Releases Atom** | **15–30 min** | `ETag`; evitar ráfagas. |
| **Hacker News Algolia API** | **15–30 min** | `hitsPerPage<=10`; backoff exponencial ante `429`/`5xx`. |

**Backoff ante errores:** `429` o `5xx` → respetar `Retry-After` si existe; en ausencia, backoff exponencial (`30 s → 60 s → 120 s → máx. 10 min`) y, tras fallos repetidos, pausar esa fuente manteniendo vivas las demás (nunca dejar caer todo el boletín por una sola fuente).
