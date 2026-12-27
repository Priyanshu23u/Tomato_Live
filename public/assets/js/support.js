import { apiFetch, initThemeToggle, showToast } from "./api.js";
import { bindLogout, requireAuth } from "./auth.js";

initThemeToggle();
const user = requireAuth();
bindLogout();

function appendMessage(text, isUser = false, meta = null) {
  const box = document.getElementById("chat-box");
  const msg = document.createElement("div");
  msg.className = isUser ? "tl-msg tl-msg-user" : "tl-msg tl-msg-bot";
  msg.textContent = text;
  box.appendChild(msg);

  if (meta) {
    document.getElementById("support-mode").textContent = meta.mode || "unknown";
    const factsEl = document.getElementById("support-facts");
    factsEl.textContent = JSON.stringify(meta.facts || {}, null, 2);
  }
  box.scrollTop = box.scrollHeight;
}

async function populateOrders(preselected) {
  const sel = document.getElementById("order-select");
  sel.textContent = "";
  try {
    const data = await apiFetch("/api/orders?limit=20");
    for (const o of data.orders || []) {
      const opt = document.createElement("option");
      opt.value = o.id;
      opt.textContent = `${o.id.slice(0, 8)}... (${o.status})`;
      if (o.id === preselected) opt.selected = true;
      sel.appendChild(opt);
    }
  } catch {
    // non-customer roles can paste order_id directly
  }
  if (preselected && !sel.value) {
    const opt = document.createElement("option");
    opt.value = preselected;
    opt.textContent = preselected;
    opt.selected = true;
    sel.appendChild(opt);
  }
}

async function askSupport(question) {
  const order_id =
    document.getElementById("manual-order-id").value.trim() ||
    document.getElementById("order-select").value ||
    null;
  appendMessage(question, true);

  const btn = document.getElementById("send-btn");
  btn.disabled = true;
  try {
    const resp = await apiFetch("/api/support/ask", {
      method: "POST",
      body: { question, order_id },
    });
    appendMessage(resp.answer || resp.reply, false, resp);
  } catch (err) {
    showToast(`Support error: ${err.detail}`, true);
    appendMessage(`Error: ${err.detail}`, false);
  } finally {
    btn.disabled = false;
  }
}

if (user) {
  const params = new URLSearchParams(window.location.search);
  const oid = params.get("order_id") || "";
  if (oid) document.getElementById("manual-order-id").value = oid;
  populateOrders(oid);

  document.getElementById("support-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = document.getElementById("question-input");
    const q = input.value.trim();
    if (!q) return;
    input.value = "";
    await askSupport(q);
  });

  document.querySelectorAll(".suggested-q").forEach((btn) => {
    btn.addEventListener("click", () => askSupport(btn.textContent.trim()));
  });
}
