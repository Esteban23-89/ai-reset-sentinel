const ALARM_NAME = "sentinel-check";
const PERIOD_MINUTES = 15;
const STORAGE = {
  endpoint: "endpoint",
  state: "state",
  seen: "seen",
  notifLinks: "notifLinks"
};
const MAX_ALERTS = 200;
const MAX_RESPONSE_CHARS = 2000000;
const MAX_SEEN = 2000;
const MAX_NOTIF_LINKS = 50;
const SEEN_TTL_MS = 30 * 24 * 60 * 60 * 1000;
const SEVERITIES = ["critica", "alta", "media", "baja"];
const URGENT = new Set(["critica", "alta"]);
const SOURCE_TYPES = ["oficial", "observado", "rumor", "otro"];
const CONFIDENCE = ["alta", "media", "baja"];

function get(keys) {
  return new Promise((resolve, reject) => {
    chrome.storage.local.get(keys, (value) => {
      const error = chrome.runtime.lastError;
      if (error) reject(new Error(error.message));
      else resolve(value || {});
    });
  });
}

function set(items) {
  return new Promise((resolve, reject) => {
    chrome.storage.local.set(items, () => {
      const error = chrome.runtime.lastError;
      if (error) reject(new Error(error.message));
      else resolve();
    });
  });
}

function cleanText(value, maxLength) {
  if (typeof value !== "string") return "";
  return value
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/[\u202A-\u202E\u2066-\u2069\u200B-\u200D\uFEFF]/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, maxLength);
}

function isHttpsUrl(value) {
  if (typeof value !== "string" || value.length > 2048) return false;
  try {
    return new URL(value).protocol === "https:";
  } catch {
    return false;
  }
}

function isIsoDate(value) {
  if (typeof value !== "string" || value.length < 10 || value.length > 40) return false;
  return Number.isFinite(Date.parse(value));
}

function hashString(value) {
  let hash = 5381;
  for (let index = 0; index < value.length; index += 1) {
    hash = ((hash << 5) + hash + value.charCodeAt(index)) >>> 0;
  }
  return hash.toString(36);
}

function normalizeEndpoint(value) {
  if (typeof value !== "string") return null;
  const candidate = value.trim();
  if (!candidate || candidate.length > 2048) return null;
  let url;
  try {
    url = new URL(candidate);
  } catch {
    return null;
  }
  if (url.username || url.password) return null;
  const local =
    url.hostname === "localhost" ||
    url.hostname === "127.0.0.1" ||
    url.hostname === "[::1]";
  if (url.protocol !== "https:" && !(url.protocol === "http:" && local)) return null;
  return url.toString();
}

function originPattern(endpoint) {
  try {
    return new URL(endpoint).origin + "/*";
  } catch {
    return null;
  }
}

function normalizeAlert(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;

  const provider =
    cleanText(raw.provider, 40).toLowerCase().replace(/[^a-z0-9_-]/g, "") || "other";
  const title = cleanText(raw.title, 180);
  if (!title) return null;

  const severityRaw = cleanText(raw.severity, 16).toLowerCase();
  const severity = SEVERITIES.includes(severityRaw) ? severityRaw : "baja";

  const sourceTypeRaw = cleanText(raw.source_type, 16).toLowerCase();
  const sourceType = SOURCE_TYPES.includes(sourceTypeRaw) ? sourceTypeRaw : "otro";

  const confidenceRaw = cleanText(raw.confidence, 16).toLowerCase();
  const confidence = CONFIDENCE.includes(confidenceRaw) ? confidenceRaw : "baja";

  const startsAt = isIsoDate(raw.starts_at) ? new Date(raw.starts_at).toISOString() : "";
  const endsAt = isIsoDate(raw.ends_at) ? new Date(raw.ends_at).toISOString() : "";
  const publishedAt = isIsoDate(raw.published_at)
    ? new Date(raw.published_at).toISOString()
    : "";

  const sourceUrl = isHttpsUrl(raw.source_url) ? raw.source_url.slice(0, 2048) : "";

  const tags = Array.isArray(raw.tags)
    ? raw.tags
        .slice(0, 8)
        .map((tag) => cleanText(tag, 40))
        .filter(Boolean)
    : [];

  const id =
    cleanText(raw.id, 120).replace(/[^A-Za-z0-9._:-]/g, "") ||
    "a-" + hashString(provider + "|" + title + "|" + startsAt);

  return {
    id,
    provider,
    severity,
    title,
    summary: cleanText(raw.summary, 600),
    plan: cleanText(raw.plan, 40),
    starts_at: startsAt,
    ends_at: endsAt,
    published_at: publishedAt,
    source_url: sourceUrl,
    source_type: sourceType,
    confidence,
    tags
  };
}

function parsePayload(text) {
  if (typeof text !== "string") throw new Error("Respuesta vacia");
  if (text.length > MAX_RESPONSE_CHARS) throw new Error("Respuesta demasiado grande");
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    throw new Error("El endpoint no devolvio JSON valido");
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) {
    throw new Error("El JSON raiz debe ser un objeto");
  }
  if (!Array.isArray(data.alerts)) {
    throw new Error("Falta el array 'alerts'");
  }
  const alerts = [];
  for (const item of data.alerts.slice(0, MAX_ALERTS)) {
    const alert = normalizeAlert(item);
    if (alert) alerts.push(alert);
  }
  alerts.sort((a, b) => {
    const rank = SEVERITIES.indexOf(a.severity) - SEVERITIES.indexOf(b.severity);
    if (rank !== 0) return rank;
    return (Date.parse(b.starts_at) || 0) - (Date.parse(a.starts_at) || 0);
  });
  return {
    schemaVersion: cleanText(data.schema_version, 20) || "1.0",
    generatedAt: isIsoDate(data.generated_at) ? new Date(data.generated_at).toISOString() : "",
    alerts
  };
}

function pruneSeen(seen) {
  const now = Date.now();
  const entries = Object.entries(seen)
    .filter(([, stamp]) => typeof stamp === "number" && now - stamp < SEEN_TTL_MS)
    .sort((a, b) => b[1] - a[1])
    .slice(0, MAX_SEEN);
  const next = {};
  for (const [key, stamp] of entries) next[key] = stamp;
  return next;
}

function pruneLinks(linkMap) {
  const keys = Object.keys(linkMap);
  if (keys.length <= MAX_NOTIF_LINKS) return linkMap;
  const next = {};
  for (const key of keys.slice(keys.length - MAX_NOTIF_LINKS)) {
    next[key] = linkMap[key];
  }
  return next;
}

async function notifyUrgent(alert, linkMap) {
  const notificationId = "sentinel-" + hashString(alert.id + "|" + alert.starts_at);
  const providerLabel = alert.provider.toUpperCase();
  const title = providerLabel + " | " + alert.severity.toUpperCase() + " | " + alert.title;
  const body = alert.summary || alert.title;
  const ok = await new Promise((resolve) => {
    chrome.notifications.create(
      notificationId,
      {
        type: "basic",
        iconUrl: "icons/icon128.png",
        title: title.slice(0, 180),
        message: body.slice(0, 400),
        priority: alert.severity === "critica" ? 2 : 1,
        requireInteraction: alert.severity === "critica",
        silent: false
      },
      () => {
        const error = chrome.runtime.lastError;
        resolve(!error);
      }
    );
  });
  if (ok && alert.source_url) {
    linkMap[notificationId] = alert.source_url;
  }
  return { notificationId, ok };
}

async function runCheck() {
  const stored = await get([STORAGE.endpoint, STORAGE.seen, STORAGE.notifLinks]);
  const endpoint = normalizeEndpoint(stored[STORAGE.endpoint] || "");
  if (!endpoint) {
    const state = {
      endpoint: "",
      lastCheck: new Date().toISOString(),
      ok: false,
      error: "Configura un endpoint JSON HTTPS o localhost.",
      schemaVersion: "",
      generatedAt: "",
      alerts: [],
      newUrgent: 0
    };
    await set({ [STORAGE.state]: state });
    await updateBadge(0);
    return state;
  }

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  let state;
  try {
    const response = await fetch(endpoint, {
      method: "GET",
      cache: "no-store",
      credentials: "omit",
      redirect: "error",
      signal: controller.signal,
      headers: { Accept: "application/json" }
    });
    if (!response.ok) {
      throw new Error("HTTP " + response.status);
    }
    const text = await response.text();
    const parsed = parsePayload(text);

    const seen = pruneSeen(stored[STORAGE.seen] || {});
    const linkMap = Object.assign({}, stored[STORAGE.notifLinks] || {});
    const now = Date.now();
    const urgent = [];
    for (const alert of parsed.alerts) {
      const key = alert.id + "|" + alert.starts_at;
      if (URGENT.has(alert.severity) && !seen[key]) {
        urgent.push(alert);
      }
    }

    const toNotify = urgent.slice(0, 5);
    for (const alert of toNotify) {
      const result = await notifyUrgent(alert, linkMap);
      if (result.ok) {
        seen[alert.id + "|" + alert.starts_at] = now;
      }
    }

    state = {
      endpoint,
      lastCheck: new Date().toISOString(),
      ok: true,
      error: "",
      schemaVersion: parsed.schemaVersion,
      generatedAt: parsed.generatedAt,
      alerts: parsed.alerts,
      newUrgent: urgent.length
    };

    await set({
      [STORAGE.state]: state,
      [STORAGE.seen]: seen,
      [STORAGE.notifLinks]: pruneLinks(linkMap)
    });
    await updateBadge(urgent.length);
    return state;
  } catch (error) {
    const message =
      error && error.name === "AbortError"
        ? "Tiempo de espera agotado al consultar el endpoint."
        : cleanText(error && error.message ? error.message : "Error desconocido", 200);
    state = {
      endpoint,
      lastCheck: new Date().toISOString(),
      ok: false,
      error: message,
      schemaVersion: "",
      generatedAt: "",
      alerts: [],
      newUrgent: 0
    };
    await set({ [STORAGE.state]: state });
    return state;
  } finally {
    clearTimeout(timeout);
  }
}

async function updateBadge(count) {
  try {
    await new Promise((resolve) => {
      chrome.action.setBadgeBackgroundColor({ color: "#ffb224" }, () => {
        void chrome.runtime.lastError;
        resolve();
      });
    });
    await new Promise((resolve) => {
      chrome.action.setBadgeText({ text: count > 0 ? String(count) : "" }, () => {
        void chrome.runtime.lastError;
        resolve();
      });
    });
  } catch {
    void 0;
  }
}

function ensureAlarm() {
  chrome.alarms.get(ALARM_NAME, (alarm) => {
    if (chrome.runtime.lastError) return;
    if (!alarm) {
      chrome.alarms.create(ALARM_NAME, {
        delayInMinutes: 1,
        periodInMinutes: PERIOD_MINUTES
      });
    }
  });
}

chrome.runtime.onInstalled.addListener(() => {
  ensureAlarm();
  void get([STORAGE.endpoint]).then((stored) => {
    if (typeof stored[STORAGE.endpoint] !== "string") {
      return set({ [STORAGE.endpoint]: "" });
    }
    return undefined;
  });
});

chrome.runtime.onStartup.addListener(() => {
  ensureAlarm();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === ALARM_NAME) {
    void runCheck();
  }
});

chrome.notifications.onClicked.addListener((notificationId) => {
  void get([STORAGE.notifLinks]).then((stored) => {
    const links = stored[STORAGE.notifLinks] || {};
    const target = links[notificationId];
    if (isHttpsUrl(target)) {
      chrome.tabs.create({ url: target });
    }
    delete links[notificationId];
    return set({ [STORAGE.notifLinks]: links });
  });
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message.type !== "string") return false;

  if (message.type === "GET_STATE") {
    void get([STORAGE.state, STORAGE.endpoint]).then((stored) => {
      sendResponse({
        state: stored[STORAGE.state] || null,
        endpoint: stored[STORAGE.endpoint] || ""
      });
    });
    return true;
  }

  if (message.type === "CHECK_NOW") {
    void runCheck().then(
      (state) => sendResponse({ ok: true, state }),
      (error) => sendResponse({ ok: false, error: cleanText(String(error), 200) })
    );
    return true;
  }

  if (message.type === "SET_ENDPOINT") {
    const endpoint = normalizeEndpoint(message.endpoint);
    if (!endpoint) {
      sendResponse({ ok: false, error: "URL no valida. Usa HTTPS o localhost." });
      return false;
    }
    void set({ [STORAGE.endpoint]: endpoint }).then(
      () => sendResponse({ ok: true, endpoint }),
      () => sendResponse({ ok: false, error: "No se pudo guardar el endpoint." })
    );
    return true;
  }

  if (message.type === "ACK_BADGE") {
    void updateBadge(0);
    sendResponse({ ok: true });
    return false;
  }

  if (message.type === "GET_PERMISSION_PATTERN") {
    sendResponse({ pattern: originPattern(message.endpoint || "") });
    return false;
  }

  return false;
});
