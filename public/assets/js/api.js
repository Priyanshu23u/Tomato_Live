import { CONFIG } from "./config.js";

const TOKEN_KEY = "tl_access_token";
const USER_KEY = "tl_user_info";

export function getToken() {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function setSession(token, userInfo) {
  sessionStorage.setItem(TOKEN_KEY, token);
  sessionStorage.setItem(USER_KEY, JSON.stringify(userInfo));
}

export function getUserInfo() {
  const raw = sessionStorage.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function clearSession() {
  sessionStorage.removeItem(TOKEN_KEY);
  sessionStorage.removeItem(USER_KEY);
}

export function showToast(message, isError = false) {
  let container = document.getElementById("tl-toast-container");
  if (!container) {
    container = document.createElement("div");
    container.id = "tl-toast-container";
    container.className = "tl-toast-container";
    document.body.appendChild(container);
  }
  const el = document.createElement("div");
  el.className = "tl-toast";
  if (isError) {
    el.style.borderLeftColor = "var(--tl-error)";
  }
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

export function initThemeToggle() {
  const saved = localStorage.getItem("tl_theme") || "light";
  document.documentElement.setAttribute("data-theme", saved);
  const btn = document.getElementById("theme-toggle");
  if (btn) {
    btn.addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "light";
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("tl_theme", next);
    });
  }
}

export class ApiError extends Error {
  constructor(status, detail, retryAfter = null) {
    super(detail);
    this.status = status;
    this.detail = detail;
    this.retryAfter = retryAfter;
  }
}

export async function apiFetch(path, options = {}) {
  const {
    method = "GET",
    body = null,
    headers = {},
    auth = true,
    timeoutMs = CONFIG.REQUEST_TIMEOUT_MS,
    signal = null,
  } = options;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  if (signal) {
    signal.addEventListener("abort", () => controller.abort(), { once: true });
  }

  const reqHeaders = { ...headers };
  if (body !== null && !reqHeaders["Content-Type"]) {
    reqHeaders["Content-Type"] = "application/json";
  }
  if (auth) {
    const token = getToken();
    if (token) {
      reqHeaders["Authorization"] = `Bearer ${token}`;
    }
  }

  try {
    const resp = await fetch(`${CONFIG.API_BASE_URL}${path}`, {
      method,
      headers: reqHeaders,
      body: body !== null ? (typeof body === "string" ? body : JSON.stringify(body)) : null,
      signal: controller.signal,
    });

    const text = await resp.text();
    let data = {};
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        data = { detail: text };
      }
    }

    if (!resp.ok) {
      const detail =
        typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data);
      if (resp.status === 401 && auth) {
        clearSession();
      }
      throw new ApiError(resp.status, detail, resp.headers.get("Retry-After"));
    }
    return data;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err.name === "AbortError") throw new ApiError(408, "Request timed out or aborted");
    throw new ApiError(0, err.message || "Network error");
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Authenticated SSE stream consumer using Fetch + ReadableStream.
 * Supports partial chunks, multi-line data, event names, reconnect events, and AbortController.
 */
export async function streamSSE(path, { onEvent, onStatus, signal }) {
  const token = getToken();
  const resp = await fetch(`${CONFIG.API_BASE_URL}${path}`, {
    method: "GET",
    headers: token ? { Authorization: `Bearer ${token}` } : {},
    signal,
  });

  if (!resp.ok || !resp.body) {
    throw new ApiError(resp.status, `SSE connection failed (${resp.status})`);
  }
  if (onStatus) onStatus("connected");

  const reader = resp.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let eventName = "message";
  let dataLines = [];

  const dispatchEvent = () => {
    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");
    let parsed = rawData;
    try {
      parsed = JSON.parse(rawData);
    } catch {
      // keep raw string
    }
    onEvent(eventName, parsed);
    eventName = "message";
    dataLines = [];
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? "";

    for (const line of lines) {
      if (line === "") {
        dispatchEvent();
      } else if (line.startsWith("event:")) {
        eventName = line.slice(6).trim();
      } else if (line.startsWith("data:")) {
        dataLines.push(line.slice(5).trim());
      }
    }
  }
}
