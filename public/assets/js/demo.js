import { apiFetch, initThemeToggle, setSession, showToast } from "./api.js";

initThemeToggle();

let demoState = { rider: null, restaurant: null, customer: null, order: null, offerId: null };

function logStep(msg) {
  const logEl = document.getElementById("demo-log");
  const line = document.createElement("div");
  line.textContent = `[${new Date().toLocaleTimeString()}] ${msg}`;
  logEl.appendChild(line);
  logEl.scrollTop = logEl.scrollHeight;
}

async function checkHealth() {
  try {
    const h = await apiFetch("/health", { auth: false });
    document.getElementById("demo-health").textContent =
      `API: ${h.status} | PG: ${h.postgres} | Redis: ${h.redis} | Worker: ${
        h.worker_active ? "active" : "inactive"
      }`;
  } catch (err) {
    document.getElementById("demo-health").textContent = `Health check failed: ${err.detail}`;
  }
}

checkHealth();

document.getElementById("step-actors").addEventListener("click", async () => {
  try {
    const res = await apiFetch("/api/eval/actors", {
      method: "POST",
      auth: false,
      body: {
        riders: 1,
        restaurants: 1,
        customers: 1,
        near: { lat: 12.9352, lng: 77.6245 },
        rider_capacity: 2,
      },
    });
    demoState.rider = res.riders[0];
    demoState.restaurant = res.restaurants[0];
    demoState.customer = res.customers[0];

    await apiFetch(`/api/riders/${demoState.rider.id}/location`, {
      method: "POST",
      headers: { Authorization: `Bearer ${demoState.rider.token}` },
      auth: false,
      body: { lat: 12.9352, lng: 77.6245, is_online: true },
    });

    logStep(
      `Actors provisioned & rider online: rider=${demoState.rider.id.slice(0, 8)} customer=${demoState.customer.id.slice(0, 8)}`,
    );
    showToast("Synthetic actors provisioned");
  } catch (err) {
    showToast(err.detail, true);
  }
});

document.getElementById("step-order").addEventListener("click", async () => {
  if (!demoState.customer) return showToast("Run Step 1 first", true);
  try {
    const ord = await apiFetch("/api/orders", {
      method: "POST",
      auth: false,
      headers: {
        Authorization: `Bearer ${demoState.customer.token}`,
        "Idempotency-Key": crypto.randomUUID(),
      },
      body: {
        restaurant_id: demoState.restaurant.id,
        delivery_lat: 12.942,
        delivery_lng: 77.63,
        delivery_address: "Demo Avenue",
        items: [{ name: "Demo Margherita", quantity: 1, price_cents: 250 }],
      },
    });
    demoState.order = ord;
    logStep(`Order created: ${ord.id} (${ord.status}, total=${ord.total})`);
  } catch (err) {
    showToast(err.detail, true);
  }
});

document.getElementById("step-pay").addEventListener("click", async () => {
  if (!demoState.order) return showToast("Run Step 2 first", true);
  try {
    const res = await apiFetch(`/api/demo/orders/${demoState.order.id}/pay`, {
      method: "POST",
      auth: false,
      headers: { Authorization: `Bearer ${demoState.customer.token}` },
    });
    const acc = await apiFetch(`/api/orders/${demoState.order.id}/status`, {
      method: "POST",
      auth: false,
      headers: { Authorization: `Bearer ${demoState.restaurant.token}` },
      body: { status: "ACCEPTED" },
    });
    const rdy = await apiFetch(`/api/orders/${demoState.order.id}/status`, {
      method: "POST",
      auth: false,
      headers: { Authorization: `Bearer ${demoState.restaurant.token}` },
      body: { status: "READY" },
    });
    logStep(
      `Demo payment (${res.payment_status}) -> ${acc.status} -> order status: ${rdy.status}`,
    );
  } catch (err) {
    showToast(err.detail, true);
  }
});

document.getElementById("step-offer").addEventListener("click", async () => {
  if (!demoState.order) return showToast("Run Step 3 first", true);
  try {
    const offs = await apiFetch(`/api/riders/${demoState.rider.id}/offers`, {
      auth: false,
      headers: { Authorization: `Bearer ${demoState.rider.token}` },
    });
    const match = (offs.offers || []).find((o) => o.order_id === demoState.order.id);
    if (!match) {
      logStep("No offer yet — worker may still be dispatching; try again in 1s.");
      return;
    }
    demoState.offerId = match.offer_id;
    const acc = await apiFetch(
      `/api/riders/${demoState.rider.id}/offers/${demoState.offerId}/accept`,
      {
        method: "POST",
        auth: false,
        headers: { Authorization: `Bearer ${demoState.rider.token}` },
      },
    );
    logStep(`Offer ${demoState.offerId.slice(0, 8)} accepted (${acc.status})`);
  } catch (err) {
    showToast(err.detail, true);
  }
});

document.getElementById("step-complete").addEventListener("click", async () => {
  if (!demoState.order) return showToast("Run Step 4 first", true);
  try {
    await apiFetch(`/api/riders/${demoState.rider.id}/location`, {
      method: "POST",
      auth: false,
      headers: { Authorization: `Bearer ${demoState.rider.token}` },
      body: { lat: 12.939, lng: 77.628, is_online: true },
    });
    await apiFetch(`/api/orders/${demoState.order.id}/status`, {
      method: "POST",
      auth: false,
      headers: { Authorization: `Bearer ${demoState.rider.token}` },
      body: { status: "PICKED_UP" },
    });
    await apiFetch(`/api/orders/${demoState.order.id}/status`, {
      method: "POST",
      auth: false,
      headers: { Authorization: `Bearer ${demoState.rider.token}` },
      body: { status: "DELIVERED" },
    });
    const sup = await apiFetch("/api/support/ask", {
      method: "POST",
      auth: false,
      headers: { Authorization: `Bearer ${demoState.customer.token}` },
      body: { question: "Where is my order?", order_id: demoState.order.id },
    });
    logStep(`Picked up, delivered & AI support verified (${sup.mode}): ${sup.answer}`);
  } catch (err) {
    showToast(err.detail, true);
  }
});
