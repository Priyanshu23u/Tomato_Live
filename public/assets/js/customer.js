import { CONFIG } from "./config.js";
import { apiFetch, initThemeToggle, showToast } from "./api.js";
import { bindLogout, requireAuth } from "./auth.js";

initThemeToggle();
const user = requireAuth(["customer", "admin"]);
bindLogout();

let currentIdemKey = crypto.randomUUID();
let map = null;
let deliveryMarker = null;

function initMap() {
  const mapEl = document.getElementById("customer-map");
  if (!mapEl || typeof L === "undefined") return;
  map = L.map(mapEl).setView(CONFIG.DEFAULT_CENTER, 13);
  L.tileLayer(CONFIG.OSM_TILE_URL, { attribution: CONFIG.OSM_ATTRIBUTION }).addTo(map);
  deliveryMarker = L.marker([12.98, 77.6]).addTo(map).bindPopup("Delivery Location");
  map.on("click", (e) => {
    const lat = Number(e.latlng.lat.toFixed(6));
    const lng = Number(e.latlng.lng.toFixed(6));
    document.getElementById("delivery_lat").value = lat;
    document.getElementById("delivery_lng").value = lng;
    deliveryMarker.setLatLng([lat, lng]);
  });
}

async function loadRestaurants() {
  const sel = document.getElementById("restaurant_id");
  sel.textContent = "";
  try {
    const data = await apiFetch("/api/restaurants");
    if (!data.restaurants.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No open restaurants (seed via Demo Center)";
      sel.appendChild(opt);
      return;
    }
    for (const r of data.restaurants) {
      const opt = document.createElement("option");
      opt.value = r.id;
      opt.textContent = `${r.name} (prep ${r.prep_time_minutes}m)`;
      sel.appendChild(opt);
    }
  } catch (err) {
    showToast(`Failed to load restaurants: ${err.detail}`, true);
  }
}

async function loadOrders() {
  const tbody = document.getElementById("orders-tbody");
  tbody.textContent = "";
  try {
    const data = await apiFetch("/api/orders?limit=25");
    if (!data.orders.length) {
      const tr = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.className = "text-center tl-muted py-4";
      td.textContent = "No orders yet. Place your first order above.";
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }
    for (const o of data.orders) {
      const tr = document.createElement("tr");

      const tdId = document.createElement("td");
      const code = document.createElement("code");
      code.textContent = o.id.slice(0, 8) + "...";
      tdId.appendChild(code);

      const tdStatus = document.createElement("td");
      const badge = document.createElement("span");
      badge.className =
        o.status === "DELIVERED"
          ? "tl-badge tl-badge-ok"
          : o.status === "CANCELLED" || o.status === "FAILED"
            ? "tl-badge tl-badge-err"
            : "tl-badge tl-badge-warn";
      badge.textContent = o.status;
      tdStatus.appendChild(badge);

      const tdPay = document.createElement("td");
      tdPay.textContent = o.payment_status;

      const tdTotal = document.createElement("td");
      tdTotal.textContent = `₹${(o.total / 100).toFixed(2)}`;

      const tdRider = document.createElement("td");
      tdRider.textContent = o.assigned_rider_id ? o.assigned_rider_id.slice(0, 8) : "Pending";

      const tdAct = document.createElement("td");
      tdAct.className = "d-flex gap-1 flex-wrap";

      if (o.payment_status === "PENDING" && o.status === "PLACED" && o.is_demo) {
        const payBtn = document.createElement("button");
        payBtn.className = "btn btn-sm btn-tomato";
        payBtn.textContent = "Demo Pay";
        payBtn.onclick = async () => {
          payBtn.disabled = true;
          try {
            await apiFetch(`/api/demo/orders/${o.id}/pay`, { method: "POST" });
            showToast("Demo payment succeeded — waiting for restaurant acceptance");
            await loadOrders();
          } catch (err) {
            showToast(err.detail, true);
            payBtn.disabled = false;
          }
        };
        tdAct.appendChild(payBtn);
      }

      const trackLink = document.createElement("a");
      trackLink.className = "btn btn-sm btn-outline-secondary";
      trackLink.href = `/tracking.html?order_id=${encodeURIComponent(o.id)}`;
      trackLink.textContent = "Track";
      tdAct.appendChild(trackLink);

      const supLink = document.createElement("a");
      supLink.className = "btn btn-sm btn-outline-secondary";
      supLink.href = `/support.html?order_id=${encodeURIComponent(o.id)}`;
      supLink.textContent = "Support";
      tdAct.appendChild(supLink);

      if (["PLACED", "PAYMENT_PENDING", "CONFIRMED", "READY", "DISPATCHING", "ACCEPTED"].includes(o.status)) {
        const cancelBtn = document.createElement("button");
        cancelBtn.className = "btn btn-sm btn-outline-danger";
        cancelBtn.textContent = "Cancel";
        cancelBtn.onclick = async () => {
          try {
            await apiFetch(`/api/orders/${o.id}/status`, {
              method: "POST",
              body: { status: "CANCELLED" },
            });
            showToast("Order cancelled");
            await loadOrders();
          } catch (err) {
            showToast(err.detail, true);
          }
        };
        tdAct.appendChild(cancelBtn);
      }

      tr.append(tdId, tdStatus, tdPay, tdTotal, tdRider, tdAct);
      tbody.appendChild(tr);
    }
  } catch (err) {
    showToast(`Failed to load orders: ${err.detail}`, true);
  }
}

if (user) {
  document.getElementById("user-email").textContent = user.email;
  document.getElementById("idem-key-display").textContent = currentIdemKey;
  initMap();
  loadRestaurants();
  loadOrders();

  document.getElementById("refresh-orders").addEventListener("click", loadOrders);
  document.getElementById("order-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const btn = document.getElementById("place-order-btn");
    btn.disabled = true;
    try {
      const restaurant_id = document.getElementById("restaurant_id").value;
      const item_name = document.getElementById("item_name").value.trim();
      const quantity = Number(document.getElementById("quantity").value);
      const price_cents = Number(document.getElementById("price_cents").value);
      const delivery_lat = Number(document.getElementById("delivery_lat").value);
      const delivery_lng = Number(document.getElementById("delivery_lng").value);
      const delivery_address = document.getElementById("delivery_address").value.trim();

      const created = await apiFetch("/api/orders", {
        method: "POST",
        headers: { "Idempotency-Key": currentIdemKey },
        body: {
          restaurant_id,
          delivery_lat,
          delivery_lng,
          delivery_address,
          items: [{ name: item_name, quantity, price_cents }],
        },
      });
      showToast(`Order ${created.id.slice(0, 8)} created (${created.status})`);
      // Rotate idempotency key only after successful creation
      currentIdemKey = crypto.randomUUID();
      document.getElementById("idem-key-display").textContent = currentIdemKey;
      await loadOrders();
    } catch (err) {
      // Preserve currentIdemKey so retrying this same request is safe
      showToast(`Order failed (idempotency key preserved): ${err.detail}`, true);
    } finally {
      btn.disabled = false;
    }
  });
}
