const DEFAULT_ENDPOINT = "";

const PROVIDER_LABELS = {
  gemini: "Gemini",
  antigravity: "Antigravity",
  codex: "Codex",
  openai: "OpenAI",
  claude: "Claude",
  anthropic: "Anthropic",
  other: "Otros"
};

const SEVERITY_LABELS = {
  critica: "Crítica",
  alta: "Alta",
  media: "Media",
  baja: "Baja"
};

const els = {
  dot: document.getElementById("statusDot"),
  statusLine: document.getElementById("statusLine"),
  statusDetail: document.getElementById("statusDetail"),
  endpointInput: document.getElementById("endpointInput"),
  saveButton: document.getElementById("saveButton"),
  configMessage: document.getElementById("configMessage"),
  providerFilter: document.getElementById("providerFilter"),
  checkButton: document.getElementById("checkButton"),
  alertList: document.getElementById("alertList"),
  alertCount: document.getElementById("alertCount"),
  emptyState: document.getElementById("emptyState")
};

let currentAlerts = [];
let currentEndpoint = "";

function sendMessage(payload) {
  return new Promise((resolve) => {
    chrome.runtime.sendMessage(payload, (response) => {
      const error = chrome.runtime.lastError;
      if (error) resolve({ ok: false, error: error.message });
      else resolve(response || { ok: false, error: "Sin respuesta" });
    });
  });
}

function isValidEndpoint(value) {
  if (typeof value !== "string") return null;
  const candidate = value.trim();
  if (!candidate) return null;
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
  return url;
}

function formatDate(iso) {
  if (typeof iso !== "string" || !iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  try {
    return new Intl.DateTimeFormat("es", {
      dateStyle: "medium",
      timeStyle: "short"
    }).format(date);
  } catch {
    return date.toISOString().slice(0, 16).replace("T", " ");
  }
}

function providerLabel(provider) {
  if (!provider) return "Otros";
  if (PROVIDER_LABELS[provider]) return PROVIDER_LABELS[provider];
  return provider.charAt(0).toUpperCase() + provider.slice(1).replace(/[_-]/g, " ");
}

function setDot(kind) {
  els.dot.className = "dot dot-" + kind;
}

function renderStatus(state, endpoint) {
  if (!endpoint) {
    setDot("idle");
    els.statusLine.textContent = "Sin endpoint configurado";
    els.statusDetail.textContent =
      "Pega la URL del latest_alerts.json en un espejo publico HTTPS o localhost.";
    return;
  }
  if (!state) {
    setDot("idle");
    els.statusLine.textContent = "Sin comprobaciones todavia";
    els.statusDetail.textContent = "Pulsa Comprobar ahora para consultar el endpoint.";
    return;
  }
  if (state.ok) {
    setDot("ok");
    els.statusLine.textContent = "Ultima comprobacion: " + (formatDate(state.lastCheck) || "ahora");
    const parts = [String((state.alerts || []).length) + " alertas"];
    if (state.generatedAt) parts.push("generado " + formatDate(state.generatedAt));
    if (state.schemaVersion) parts.push("esquema " + state.schemaVersion);
    els.statusDetail.textContent = parts.join(" · ");
  } else {
    setDot("error");
    els.statusLine.textContent = "Error al consultar el endpoint";
    const parts = [];
    if (state.error) parts.push(state.error);
    if (state.lastCheck) parts.push("intento " + formatDate(state.lastCheck));
    els.statusDetail.textContent = parts.join(" · ");
  }
}

function rebuildProviderFilter(alerts) {
  const selected = els.providerFilter.value || "all";
  const providers = [];
  for (const alert of alerts) {
    if (alert.provider && !providers.includes(alert.provider)) {
      providers.push(alert.provider);
    }
  }
  providers.sort();

  while (els.providerFilter.firstChild) {
    els.providerFilter.removeChild(els.providerFilter.firstChild);
  }

  const allOption = document.createElement("option");
  allOption.value = "all";
  allOption.textContent = "Todos los proveedores";
  els.providerFilter.appendChild(allOption);

  for (const provider of providers) {
    const option = document.createElement("option");
    option.value = provider;
    option.textContent = providerLabel(provider);
    els.providerFilter.appendChild(option);
  }

  if (selected !== "all" && providers.includes(selected)) {
    els.providerFilter.value = selected;
  } else {
    els.providerFilter.value = "all";
  }
}

function buildAlertCard(alert) {
  const item = document.createElement("li");
  item.className = "alert-card sev-" + alert.severity;

  const meta = document.createElement("div");
  meta.className = "alert-meta";

  const severity = document.createElement("span");
  severity.className = "badge badge-" + alert.severity;
  severity.textContent = SEVERITY_LABELS[alert.severity] || alert.severity;
  meta.appendChild(severity);

  const provider = document.createElement("span");
  provider.className = "chip";
  provider.textContent = providerLabel(alert.provider);
  meta.appendChild(provider);

  if (alert.source_type) {
    const sourceType = document.createElement("span");
    sourceType.className = "chip";
    sourceType.textContent = alert.source_type;
    meta.appendChild(sourceType);
  }

  if (alert.confidence) {
    const confidence = document.createElement("span");
    confidence.className = "chip";
    confidence.textContent = "confianza " + alert.confidence;
    meta.appendChild(confidence);
  }

  item.appendChild(meta);

  const title = document.createElement("h3");
  title.className = "alert-title";
  title.textContent = alert.title;
  item.appendChild(title);

  if (alert.summary) {
    const summary = document.createElement("p");
    summary.className = "alert-summary";
    summary.textContent = alert.summary;
    item.appendChild(summary);
  }

  if (Array.isArray(alert.tags) && alert.tags.length > 0) {
    const tagRow = document.createElement("div");
    tagRow.className = "alert-meta";
    for (const tag of alert.tags.slice(0, 3)) {
      const chip = document.createElement("span");
      chip.className = "chip";
      chip.textContent = "#" + tag;
      tagRow.appendChild(chip);
    }
    item.appendChild(tagRow);
  }

  const foot = document.createElement("div");
  foot.className = "alert-foot";

  const when = document.createElement("span");
  const stamp = alert.starts_at || alert.published_at || alert.ends_at;
  when.textContent = stamp ? formatDate(stamp) : "Sin fecha";
  foot.appendChild(when);

  if (alert.source_url) {
    const link = document.createElement("a");
    link.href = alert.source_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Ver fuente";
    foot.appendChild(link);
  }

  item.appendChild(foot);
  return item;
}

function renderAlerts() {
  const filter = els.providerFilter.value || "all";
  const visible =
    filter === "all"
      ? currentAlerts
      : currentAlerts.filter((alert) => alert.provider === filter);

  while (els.alertList.firstChild) {
    els.alertList.removeChild(els.alertList.firstChild);
  }

  for (const alert of visible) {
    els.alertList.appendChild(buildAlertCard(alert));
  }

  els.alertCount.textContent = String(visible.length);
  els.emptyState.hidden = visible.length > 0;
}

function showConfigMessage(text, isError) {
  els.configMessage.textContent = text || "";
  els.configMessage.className = isError ? "message error" : "message";
}

async function loadState() {
  const response = await sendMessage({ type: "GET_STATE" });
  if (response.ok === false && response.error) {
    renderStatus(null, "");
    return;
  }
  currentEndpoint = response.endpoint || "";
  const state = response.state || null;
  const alerts = state && Array.isArray(state.alerts) ? state.alerts : [];
  currentAlerts = alerts;
  els.endpointInput.value = currentEndpoint || DEFAULT_ENDPOINT;
  rebuildProviderFilter(currentAlerts);
  renderStatus(state, currentEndpoint);
  renderAlerts();
  void sendMessage({ type: "ACK_BADGE" });
}

async function runCheck() {
  els.checkButton.disabled = true;
  els.checkButton.textContent = "Comprobando...";
  try {
    const response = await sendMessage({ type: "CHECK_NOW" });
    if (response.ok === false) {
      showConfigMessage(response.error || "No se pudo comprobar.", true);
    } else {
      showConfigMessage("", false);
    }
  } finally {
    els.checkButton.disabled = false;
    els.checkButton.textContent = "Comprobar ahora";
    await loadState();
  }
}

function requestOriginPermission(origin) {
  return new Promise((resolve) => {
    if (!chrome.permissions || !origin) {
      resolve(false);
      return;
    }
    chrome.permissions.request({ origins: [origin] }, (granted) => {
      void chrome.runtime.lastError;
      resolve(Boolean(granted));
    });
  });
}

async function saveEndpoint() {
  const parsed = isValidEndpoint(els.endpointInput.value);
  if (!parsed) {
    showConfigMessage("URL no valida. Usa HTTPS o localhost.", true);
    return;
  }
  const origin = parsed.origin + "/*";
  const granted = await requestOriginPermission(origin);
  const saved = await sendMessage({ type: "SET_ENDPOINT", endpoint: parsed.toString() });
  if (!saved.ok) {
    showConfigMessage(saved.error || "No se pudo guardar.", true);
    return;
  }
  showConfigMessage(
    granted ? "Endpoint guardado con permiso para su origen." : "Endpoint guardado. El fetch dependera de CORS.",
    false
  );
  await runCheck();
}

els.saveButton.addEventListener("click", () => {
  void saveEndpoint();
});

els.checkButton.addEventListener("click", () => {
  void runCheck();
});

els.endpointInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    void saveEndpoint();
  }
});

els.providerFilter.addEventListener("change", () => {
  renderAlerts();
});

document.addEventListener("DOMContentLoaded", () => {
  void loadState();
});
