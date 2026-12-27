import { apiFetch, initThemeToggle, showToast } from "./api.js";
import { bindLogout, requireAuth } from "./auth.js";

initThemeToggle();
const user = requireAuth();
bindLogout();

const MAX_HISTORY = 6;
let conversationHistory = [];
let activeOrderId = null;
let isSending = false;

function getSelectedOrderId() {
  const manual = document.getElementById("manual-order-id").value.trim();
  const selected = document.getElementById("order-select").value;
  return manual || selected || null;
}

function updateModeBadge(meta) {
  const badge = document.getElementById("support-mode");
  if (!meta) return;
  const isAiOnline = meta.mode === "groq_tool_calling" || meta.mode === "llm_tool_calling";
  badge.textContent = isAiOnline ? "AI Assistant Online" : "Basic Support Mode";
  badge.className = isAiOnline ? "tl-badge tl-badge-ok" : "tl-badge tl-badge-muted";

  const diagEl = document.getElementById("support-diagnostics");
  if (diagEl) {
    const parts = [`Mode: ${meta.mode || "unknown"}`];
    if (meta.provider) parts.push(`Provider: ${meta.provider}`);
    if (meta.model) parts.push(`Model: ${meta.model}`);
    if (meta.rounds) parts.push(`Rounds: ${meta.rounds}`);
    if (meta.latency_ms != null) parts.push(`Latency: ${meta.latency_ms} ms`);
    if (meta.fallback_reason) parts.push(`Fallback: ${meta.fallback_reason}`);
    diagEl.textContent = parts.join(" | ");
  }
}

function appendMessage(text, isUser = false, meta = null) {
  const box = document.getElementById("chat-box");
  const msg = document.createElement("div");
  msg.className = isUser ? "tl-msg tl-msg-user" : "tl-msg tl-msg-bot";
  msg.textContent = text;
  box.appendChild(msg);

  if (meta) {
    updateModeBadge(meta);
    const factsEl = document.getElementById("support-facts");
    factsEl.textContent = JSON.stringify(
      {
        facts: meta.facts || {},
        tool_calls: (meta.tool_calls || []).map((t) => ({
          tool: t.tool_name,
          arguments: t.arguments,
        })),
      },
      null,
      2
    );
  }
  box.scrollTop = box.scrollHeight;
  return msg;
}

function showTypingIndicator() {
  const box = document.getElementById("chat-box");
  const el = document.createElement("div");
  el.id = "typing-indicator";
  el.className = "tl-msg tl-msg-bot tl-muted fst-italic";
  el.textContent = "Tomato Assistant is checking your order...";
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el;
}

function resetContextForOrder(newOrderId) {
  if (newOrderId === activeOrderId) return;
  activeOrderId = newOrderId;
  conversationHistory = [];
  const box = document.getElementById("chat-box");
  box.textContent = "";
  document.getElementById("support-facts").textContent = "{}";
  const diagEl = document.getElementById("support-diagnostics");
  if (diagEl) diagEl.textContent = "";
  appendMessage(
    newOrderId
      ? "Hi! I'm Tomato Assistant. Ask me anything about your selected order."
      : "Hi! I'm Tomato Assistant. Select or paste an order ID to get started.",
    false
  );
}

function setFormBusy(busy) {
  isSending = busy;
  document.getElementById("send-btn").disabled = busy;
  document.getElementById("question-input").disabled = busy;
  document.querySelectorAll(".suggested-q").forEach((b) => {
    b.disabled = busy;
  });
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
  resetContextForOrder(getSelectedOrderId());
}

async function askSupport(question) {
  if (isSending) return;
  const order_id = getSelectedOrderId();
  if (order_id !== activeOrderId) {
    resetContextForOrder(order_id);
  }

  appendMessage(question, true);
  setFormBusy(true);
  const typingEl = showTypingIndicator();

  try {
    const resp = await apiFetch("/api/support/ask", {
      method: "POST",
      body: {
        question,
        order_id,
        history: conversationHistory.slice(-MAX_HISTORY),
      },
    });
    typingEl.remove();
    const answerText = resp.answer || resp.reply || "No response available.";
    appendMessage(answerText, false, resp);
    conversationHistory.push({ role: "user", content: question });
    conversationHistory.push({ role: "assistant", content: answerText });
    if (conversationHistory.length > MAX_HISTORY) {
      conversationHistory = conversationHistory.slice(-MAX_HISTORY);
    }
  } catch (err) {
    typingEl.remove();
    const detail = err?.detail || "Support service is temporarily unavailable.";
    showToast(`Support error: ${detail}`, true);
    appendMessage(`Sorry, I couldn't reach support right now: ${detail}`, false);
  } finally {
    setFormBusy(false);
    document.getElementById("question-input").focus();
  }
}

if (user) {
  const params = new URLSearchParams(window.location.search);
  const oid = params.get("order_id") || "";
  if (oid) document.getElementById("manual-order-id").value = oid;
  populateOrders(oid);

  document.getElementById("order-select").addEventListener("change", () => {
    document.getElementById("manual-order-id").value = "";
    resetContextForOrder(getSelectedOrderId());
  });
  document.getElementById("manual-order-id").addEventListener("change", () => {
    resetContextForOrder(getSelectedOrderId());
  });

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
