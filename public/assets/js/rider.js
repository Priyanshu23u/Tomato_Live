import { CONFIG } from "./config.js";
import { apiFetch, initThemeToggle, showToast } from "./api.js";
import { bindLogout, requireAuth } from "./auth.js";

initThemeToggle();
const user = requireAuth(["rider", "admin"]);
bindLogout();

let riderProfile = null;
let pingTimer = null;
let countdownTimer = null;
let map = null;
let riderMarker = null;

function initMap(lat = CONFIG.DEFAULT_CENTER[0], lng = CONFIG.DEFAULT_CENTER[1]) {
  const el = document.getElementById("rider-map");
  if (!el || typeof L === "undefined") return;
  if (!map) {
    map = L.map(el).setView([lat, lng], 14);
    L.tileLayer(CONFIG.OSM_TILE_URL, { attribution: CONFIG.OSM_ATTRIBUTION }).addTo(map);
    riderMarker = L.marker([lat, lng]).addTo(map).bindPopup("Your Rider Position");
  } else {
    riderMarker.setLatLng([lat, lng]);
  }
}

async function sendLocationPing(lat, lng, isOnline) {
  if (!riderProfile) return;
  try {
    const updated = await apiFetch(`/api/riders/${riderProfile.id}/location`, {
      method: "POST",
      body: { lat, lng, is_online: isOnline },
    });
    riderProfile.is_online = updated.is_online;
    riderProfile.last_lat = updated.last_lat;
    riderProfile.last_lng = updated.last_lng;
    initMap(lat, lng);
    document.getElementById("rider-status-badge").textContent = updated.is_online
      ? "ONLINE"
      : "OFFLINE";
    document.getElementById("rider-status-badge").className = updated.is_online
      ? "tl-badge tl-badge-ok"
      : "tl-badge tl-badge-muted";
  } catch (err) {
    showToast(`Location ping failed: ${err.detail}`, true);
  }
}

async function loadRiderState() {
  if (!user) return;
  try {
    const data = await apiFetch("/api/rider/orders");
    riderProfile = data.rider;
    document.getElementById("rider-cap").textContent =
      `${riderProfile.active_orders_count} / ${riderProfile.capacity}`;
    document.getElementById("rider-status-badge").textContent = riderProfile.is_online
      ? "ONLINE"
      : "OFFLINE";
    document.getElementById("rider-status-badge").className = riderProfile.is_online
      ? "tl-badge tl-badge-ok"
      : "tl-badge tl-badge-muted";

    if (riderProfile.last_lat && riderProfile.last_lng) {
      document.getElementById("lat-input").value = riderProfile.last_lat;
      document.getElementById("lng-input").value = riderProfile.last_lng;
      initMap(riderProfile.last_lat, riderProfile.last_lng);
    } else {
      initMap();
    }

    renderActiveOrders(data.orders || [], riderProfile.route_sequence || []);
    await loadPendingOffers();
  } catch (err) {
    showToast(`Failed to load rider profile: ${err.detail}`, true);
  }
}

async function loadPendingOffers() {
  if (!riderProfile) return;
  const container = document.getElementById("offers-list");
  container.textContent = "";
  try {
    const data = await apiFetch(`/api/riders/${riderProfile.id}/offers`);
    const offers = data.offers || [];
    if (!offers.length) {
      const p = document.createElement("p");
      p.className = "tl-muted mb-0";
      p.textContent = "No pending dispatch offers right now.";
      container.appendChild(p);
      return;
    }

    for (const off of offers) {
      const card = document.createElement("div");
      card.className = "border rounded p-3 mb-2 d-flex justify-content-between align-items-center flex-wrap gap-2";

      const info = document.createElement("div");
      const title = document.createElement("div");
      title.className = "fw-bold";
      title.textContent = `Order ${off.order_id.slice(0, 8)}...`;
      const timer = document.createElement("small");
      timer.className = "tl-muted offer-countdown";
      timer.dataset.expiresAt = off.expires_at || "";
      timer.textContent = "Calculating remaining time...";
      info.append(title, timer);

      const btn = document.createElement("button");
      btn.className = "btn btn-tomato btn-sm";
      btn.textContent = "Accept Offer";
      btn.onclick = async () => {
        btn.disabled = true;
        try {
          await apiFetch(`/api/riders/${riderProfile.id}/offers/${off.offer_id}/accept`, {
            method: "POST",
          });
          showToast("Offer accepted!");
          await loadRiderState();
        } catch (err) {
          showToast(err.detail, true);
          await loadRiderState();
        }
      };

      card.append(info, btn);
      container.appendChild(card);
    }
    updateCountdowns();
  } catch (err) {
    showToast(`Failed to load offers: ${err.detail}`, true);
  }
}

function updateCountdowns() {
  const els = document.querySelectorAll(".offer-countdown");
  const now = Date.now();
  for (const el of els) {
    const exp = el.dataset.expiresAt ? Date.parse(el.dataset.expiresAt) : 0;
    if (!exp) {
      el.textContent = "Server-enforced TTL";
      continue;
    }
    const rem = Math.max(0, Math.ceil((exp - now) / 1000));
    el.textContent = rem > 0 ? `Expires in ${rem}s` : "Expired (awaiting cleanup)";
  }
}

function renderActiveOrders(orders, routeSequence) {
  const container = document.getElementById("active-orders-list");
  container.textContent = "";
  if (!orders.length) {
    const p = document.createElement("p");
    p.className = "tl-muted mb-0";
    p.textContent = "No active assigned deliveries.";
    container.appendChild(p);
  } else {
    for (const o of orders) {
      const card = document.createElement("div");
      card.className = "border rounded p-3 mb-2";
      const header = document.createElement("div");
      header.className = "d-flex justify-content-between align-items-center mb-2";
      const lbl = document.createElement("strong");
      lbl.textContent = `Order ${o.id.slice(0, 8)}... (${o.status})`;
      header.appendChild(lbl);

      const addr = document.createElement("div");
      addr.className = "small tl-muted mb-2";
      addr.textContent = `Dropoff: (${o.delivery_lat.toFixed(4)}, ${o.delivery_lng.toFixed(4)})`;

      const actions = document.createElement("div");
      actions.className = "d-flex gap-2";
      if (o.status === "READY" || o.status === "ACCEPTED" || o.status === "ASSIGNED") {
        const pBtn = document.createElement("button");
        pBtn.className = "btn btn-sm btn-warning";
        pBtn.textContent = "Confirm Pickup";
        pBtn.onclick = async () => {
          await apiFetch(`/api/orders/${o.id}/status`, {
            method: "POST",
            body: { status: "PICKED_UP" },
          });
          showToast("Order picked up");
          await loadRiderState();
        };
        actions.appendChild(pBtn);
      }
      if (o.status === "PICKED_UP") {
        const dBtn = document.createElement("button");
        dBtn.className = "btn btn-sm btn-success";
        dBtn.textContent = "Confirm Delivery";
        dBtn.onclick = async () => {
          await apiFetch(`/api/orders/${o.id}/status`, {
            method: "POST",
            body: { status: "DELIVERED" },
          });
          showToast("Order delivered! Capacity slot released.");
          await loadRiderState();
        };
        actions.appendChild(dBtn);
      }
      card.append(header, addr, actions);
      container.appendChild(card);
    }
  }

  const routeEl = document.getElementById("route-sequence");
  routeEl.textContent = "";
  if (!routeSequence.length) {
    routeEl.textContent = "No queued stops.";
  } else {
    routeSequence.forEach((st, i) => {
      const div = document.createElement("div");
      div.className = "small";
      div.textContent = `${i + 1}. ${st.type.toUpperCase()} — Order ${st.order_id.slice(0, 8)} (${Number(st.lat).toFixed(4)}, ${Number(st.lng).toFixed(4)})`;
      routeEl.appendChild(div);
    });
  }
}

if (user) {
  document.getElementById("user-email").textContent = user.email;
  loadRiderState();
  countdownTimer = setInterval(updateCountdowns, 1000);

  document.getElementById("go-online-btn").addEventListener("click", async () => {
    const lat = Number(document.getElementById("lat-input").value);
    const lng = Number(document.getElementById("lng-input").value);
    await sendLocationPing(lat, lng, true);
    showToast("Rider is now ONLINE");
  });

  document.getElementById("go-offline-btn").addEventListener("click", async () => {
    const lat = Number(document.getElementById("lat-input").value);
    const lng = Number(document.getElementById("lng-input").value);
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
      document.getElementById("sim-ping-btn").textContent = "Start 5s Synthetic Pings";
    }
    await sendLocationPing(lat, lng, false);
    showToast("Rider is now OFFLINE");
  });

  document.getElementById("use-gps-btn").addEventListener("click", () => {
    if (!navigator.geolocation) {
      showToast("Browser geolocation is not supported", true);
      return;
    }
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const lat = Number(pos.coords.latitude.toFixed(6));
        const lng = Number(pos.coords.longitude.toFixed(6));
        document.getElementById("lat-input").value = lat;
        document.getElementById("lng-input").value = lng;
        await sendLocationPing(lat, lng, true);
        showToast("Updated from browser GPS");
      },
      (err) => showToast(`Geolocation denied/failed: ${err.message}`, true),
    );
  });

  document.getElementById("sim-ping-btn").addEventListener("click", () => {
    const btn = document.getElementById("sim-ping-btn");
    if (pingTimer) {
      clearInterval(pingTimer);
      pingTimer = null;
      btn.textContent = "Start 5s Synthetic Pings";
      return;
    }
    btn.textContent = "Stop 5s Synthetic Pings";
    pingTimer = setInterval(async () => {
      const lat = Number(document.getElementById("lat-input").value) + (Math.random() - 0.5) * 0.001;
      const lng = Number(document.getElementById("lng-input").value) + (Math.random() - 0.5) * 0.001;
      document.getElementById("lat-input").value = lat.toFixed(6);
      document.getElementById("lng-input").value = lng.toFixed(6);
      await sendLocationPing(Number(lat.toFixed(6)), Number(lng.toFixed(6)), true);
      await loadPendingOffers();
    }, CONFIG.RIDER_PING_INTERVAL_MS);
  });

  document.getElementById("refresh-rider").addEventListener("click", loadRiderState);
  window.addEventListener("beforeunload", () => {
    if (pingTimer) clearInterval(pingTimer);
    if (countdownTimer) clearInterval(countdownTimer);
  });
}
