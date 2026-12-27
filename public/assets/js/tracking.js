import { CONFIG } from "./config.js";
import { apiFetch, initThemeToggle, showToast, streamSSE } from "./api.js";
import { bindLogout, requireAuth } from "./auth.js";

initThemeToggle();
const user = requireAuth();
bindLogout();

const STEPS = ["PAYMENT_PENDING", "READY", "PICKED_UP", "DELIVERED"];
let map = null;
let riderMarker = null;
let routeLine = null;
let sseController = null;
let reconnectAttempt = 0;

function initMap(lat = CONFIG.DEFAULT_CENTER[0], lng = CONFIG.DEFAULT_CENTER[1]) {
  const el = document.getElementById("track-map");
  if (!el || typeof L === "undefined") return;
  if (!map) {
    map = L.map(el).setView([lat, lng], 14);
    L.tileLayer(CONFIG.OSM_TILE_URL, { attribution: CONFIG.OSM_ATTRIBUTION }).addTo(map);
  }
}

function updateTimeline(status) {
  const container = document.getElementById("status-timeline");
  container.textContent = "";
  const idx = STEPS.indexOf(status);
  for (let i = 0; i < STEPS.length; i++) {
    const div = document.createElement("div");
    div.className = "tl-step";
    if (status === "CANCELLED" || status === "FAILED") {
      if (i === 0) div.classList.add("done");
    } else if (i < idx || status === "DELIVERED") {
      div.classList.add("done");
    } else if (i === idx) {
      div.classList.add("active");
    }
    div.textContent = STEPS[i];
    container.appendChild(div);
  }
}

function updateRiderMarker(lat, lng) {
  if (!map || lat == null || lng == null) return;
  if (!riderMarker) {
    riderMarker = L.marker([lat, lng]).addTo(map).bindPopup("Assigned Rider (Live GPS)");
    map.setView([lat, lng], 14);
  } else {
    riderMarker.setLatLng([lat, lng]);
  }
}

function applyTrackingSnapshot(data) {
  document.getElementById("track-status").textContent = data.status || "UNKNOWN";
  document.getElementById("track-rider").textContent = data.assigned_rider_id || "Pending";
  document.getElementById("track-eta").textContent =
    data.eta_available === false
      ? "Unavailable (stale/missing GPS)"
      : data.eta_minutes != null
        ? `${data.eta_minutes} min (Haversine est.)`
        : "Pending";
  document.getElementById("track-loc-status").textContent = data.location_status || "unknown";
  updateTimeline(data.status);
  if (data.rider_lat != null && data.rider_lng != null) {
    updateRiderMarker(data.rider_lat, data.rider_lng);
  }
}

async function connectSSE(orderId) {
  if (sseController) sseController.abort();
  sseController = new AbortController();
  const statusEl = document.getElementById("sse-conn-status");
  statusEl.textContent = "Connecting SSE...";

  try {
    await streamSSE(`/api/orders/${orderId}/track`, {
      signal: sseController.signal,
      onStatus: () => {
        reconnectAttempt = 0;
        statusEl.textContent = "SSE Live Connected";
        statusEl.className = "tl-badge tl-badge-ok";
      },
      onEvent: async (evName, payload) => {
        if (evName === "snapshot") {
          applyTrackingSnapshot(payload);
        } else if (evName === "update") {
          if (payload.lat != null && payload.lng != null) {
            updateRiderMarker(payload.lat, payload.lng);
            document.getElementById("track-last-ping").textContent =
              payload.ts || new Date().toISOString();
          }
          if (payload.status) {
            document.getElementById("track-status").textContent = payload.status;
            updateTimeline(payload.status);
            if (payload.status === "DELIVERED" || payload.status === "CANCELLED") {
              statusEl.textContent = `Completed (${payload.status})`;
              sseController.abort();
            }
          }
          // Refresh authoritative ETA on updates
          try {
            const trk = await apiFetch(`/api/v1/orders/${orderId}/tracking`);
            applyTrackingSnapshot(trk);
          } catch {
            // ignore transient ETA refresh error
          }
        } else if (evName === "reconnect") {
          statusEl.textContent = "Reconnecting SSE window...";
          sseController.abort();
          setTimeout(() => connectSSE(orderId), 400);
        }
      },
    });
  } catch (err) {
    if (err.status === 408) return;
    statusEl.textContent = "SSE Reconnecting...";
    statusEl.className = "tl-badge tl-badge-warn";
    reconnectAttempt += 1;
    const delay = Math.min(8000, 1000 * reconnectAttempt);
    setTimeout(() => connectSSE(orderId), delay);
  }
}

async function startTracking(orderId) {
  if (!orderId) return;
  document.getElementById("track-order-id").textContent = orderId;
  document.getElementById("support-link").href = `/support.html?order_id=${encodeURIComponent(orderId)}`;
  initMap();
  try {
    const ord = await apiFetch(`/api/orders/${orderId}`);
    if (map && !routeLine) {
      L.marker([ord.delivery_lat, ord.delivery_lng]).addTo(map).bindPopup("Delivery Destination");
    }
  } catch (err) {
    showToast(err.detail, true);
    return;
  }
  await connectSSE(orderId);
}

if (user) {
  const params = new URLSearchParams(window.location.search);
  const initialOid = params.get("order_id") || "";
  const input = document.getElementById("order-id-input");
  input.value = initialOid;
  if (initialOid) startTracking(initialOid);

  document.getElementById("track-form").addEventListener("submit", (e) => {
    e.preventDefault();
    startTracking(input.value.trim());
  });
  window.addEventListener("beforeunload", () => {
    if (sseController) sseController.abort();
  });
}
