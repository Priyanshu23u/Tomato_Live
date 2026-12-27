import { CONFIG } from "./config.js";
import { apiFetch, initThemeToggle, showToast } from "./api.js";
import { bindLogout, requireAuth } from "./auth.js";

initThemeToggle();
const user = requireAuth(["admin"]);
bindLogout();

let map = null;
let markerLayer = null;
let ordersChart = null;
let refreshTimer = null;

function initMap() {
  const el = document.getElementById("admin-map");
  if (!el || typeof L === "undefined") return;
  map = L.map(el).setView(CONFIG.DEFAULT_CENTER, 12);
  L.tileLayer(CONFIG.OSM_TILE_URL, { attribution: CONFIG.OSM_ATTRIBUTION }).addTo(map);
  markerLayer = L.layerGroup().addTo(map);
}

function updateChart(metrics) {
  const ctx = document.getElementById("ops-chart");
  if (!ctx || typeof Chart === "undefined") return;
  const values = [
    metrics.delivered_orders || 0,
    metrics.active_assignments || 0,
    metrics.pending_offers || 0,
    metrics.ready_orders || 0,
    metrics.expired_offers || 0,
    metrics.dlq_length || 0,
  ];
  if (ordersChart) {
    ordersChart.data.datasets[0].data = values;
    ordersChart.update();
    return;
  }
  ordersChart = new Chart(ctx, {
    type: "bar",
    data: {
      labels: ["Delivered", "Active Assign", "Pending Offers", "Ready", "Expired Offers", "DLQ"],
      datasets: [
        {
          label: "Live Counts",
          data: values,
          backgroundColor: ["#16a34a", "#e53935", "#d97706", "#2563eb", "#64748b", "#dc2626"],
        },
      ],
    },
    options: { responsive: true, plugins: { legend: { display: false } } },
  });
}

async function loadAdminData() {
  if (document.hidden) return;
  try {
    const [health, metrics, surge, overview] = await Promise.all([
      apiFetch("/health", { auth: false }),
      apiFetch("/api/v1/dispatch/metrics"),
      apiFetch("/api/dispatch/surge"),
      apiFetch("/api/admin/overview"),
    ]);

    document.getElementById("kpi-total-orders").textContent = metrics.total_orders;
    document.getElementById("kpi-ready-orders").textContent = metrics.ready_orders;
    document.getElementById("kpi-online-riders").textContent = metrics.online_riders;
    document.getElementById("kpi-avail-slots").textContent = metrics.available_capacity_slots;
    document.getElementById("kpi-outbox").textContent = metrics.outbox_pending;
    document.getElementById("kpi-dlq").textContent = metrics.dlq_length;
    document.getElementById("kpi-p95").textContent =
      metrics.dispatch_latency_ms?.p95_ms !== undefined
        ? `${metrics.dispatch_latency_ms.p95_ms} ms`
        : "N/A";
    document.getElementById("kpi-surge").textContent = surge.surge_active
      ? `ACTIVE (${surge.demand_capacity_ratio}x)`
      : `Normal (${surge.demand_capacity_ratio}x)`;

    document.getElementById("sys-health").textContent =
      `API: ${health.status} | PG: ${health.postgres} | Redis: ${health.redis} | Worker: ${
        health.worker_active ? "active" : "inactive"
      }`;

    updateChart(metrics);

    if (markerLayer) {
      markerLayer.clearLayers();
      for (const r of overview.riders || []) {
        if (r.last_lat != null && r.last_lng != null) {
          L.circleMarker([r.last_lat, r.last_lng], {
            radius: 6,
            color: r.is_online ? "#16a34a" : "#64748b",
          })
            .bindPopup(`${r.name} (${r.active_orders_count}/${r.capacity})`)
            .addTo(markerLayer);
        }
      }
    }

    const tbody = document.getElementById("admin-orders-tbody");
    tbody.textContent = "";
    for (const o of overview.recent_orders || []) {
      const tr = document.createElement("tr");
      const cols = [
        o.id.slice(0, 8) + "...",
        o.status,
        o.payment_status,
        `₹${(o.total / 100).toFixed(2)}`,
        o.assigned_rider_id ? o.assigned_rider_id.slice(0, 8) : "None",
        String(o.dispatch_attempts),
      ];
      for (const c of cols) {
        const td = document.createElement("td");
        td.textContent = c;
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
  } catch (err) {
    showToast(`Admin refresh error: ${err.detail}`, true);
  }
}

if (user) {
  document.getElementById("user-email").textContent = user.email;
  initMap();
  loadAdminData();
  refreshTimer = setInterval(loadAdminData, 8000);
  document.getElementById("refresh-admin").addEventListener("click", loadAdminData);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) loadAdminData();
  });
  window.addEventListener("beforeunload", () => {
    if (refreshTimer) clearInterval(refreshTimer);
  });
}
