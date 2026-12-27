import { apiFetch, initThemeToggle, showToast } from "./api.js";
import { bindLogout, requireAuth } from "./auth.js";

initThemeToggle();
const user = requireAuth(["restaurant", "admin"]);
bindLogout();

let allOrders = [];

function renderOrders() {
  const filter = document.getElementById("status-filter").value;
  const search = document.getElementById("search-input").value.trim().toLowerCase();
  const tbody = document.getElementById("rest-orders-tbody");
  tbody.textContent = "";

  const filtered = allOrders.filter((o) => {
    if (filter && o.status !== filter) return false;
    if (search && !o.id.toLowerCase().includes(search)) return false;
    return true;
  });

  if (!filtered.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "text-center tl-muted py-4";
    td.textContent = "No matching orders.";
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const o of filtered) {
    const tr = document.createElement("tr");

    const tdId = document.createElement("td");
    const code = document.createElement("code");
    code.textContent = o.id.slice(0, 8) + "...";
    tdId.appendChild(code);

    const tdStatus = document.createElement("td");
    tdStatus.textContent = o.status;

    const tdPay = document.createElement("td");
    tdPay.textContent = o.payment_status;

    const tdTotal = document.createElement("td");
    tdTotal.textContent = `₹${(o.total / 100).toFixed(2)}`;

    const tdRider = document.createElement("td");
    tdRider.textContent = o.assigned_rider_id ? o.assigned_rider_id.slice(0, 8) : "Unassigned";

    const tdAct = document.createElement("td");
    tdAct.className = "d-flex gap-1 flex-wrap";

    const addAction = (label, targetStatus, cls) => {
      const btn = document.createElement("button");
      btn.className = `btn btn-sm ${cls}`;
      btn.textContent = label;
      btn.onclick = async () => {
        try {
          await apiFetch(`/api/orders/${o.id}/status`, {
            method: "POST",
            body: { status: targetStatus },
          });
          showToast(`Order moved to ${targetStatus}`);
          await loadRestaurantOrders();
        } catch (err) {
          showToast(err.detail, true);
        }
      };
      tdAct.appendChild(btn);
    };

    if ((o.status === "PLACED" || o.status === "PAYMENT_PENDING") && o.payment_status === "SUCCEEDED") {
      addAction("Accept", "ACCEPTED", "btn-tomato");
    }
    if (o.status === "ACCEPTED" || o.status === "CONFIRMED") {
      addAction("Mark READY", "READY", "btn-success");
    }
    if (["PLACED", "PAYMENT_PENDING", "ACCEPTED", "READY", "DISPATCHING"].includes(o.status)) {
      addAction("Cancel", "CANCELLED", "btn-outline-danger");
    }

    tr.append(tdId, tdStatus, tdPay, tdTotal, tdRider, tdAct);
    tbody.appendChild(tr);
  }
}

async function loadRestaurantOrders() {
  try {
    const data = await apiFetch("/api/restaurant/orders");
    allOrders = data.orders || [];
    renderOrders();
  } catch (err) {
    showToast(`Failed to load restaurant orders: ${err.detail}`, true);
  }
}

if (user) {
  document.getElementById("user-email").textContent = user.email;
  loadRestaurantOrders();
  document.getElementById("refresh-rest").addEventListener("click", loadRestaurantOrders);
  document.getElementById("status-filter").addEventListener("change", renderOrders);
  document.getElementById("search-input").addEventListener("input", renderOrders);
}
