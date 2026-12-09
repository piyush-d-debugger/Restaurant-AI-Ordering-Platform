/**
 * DARBAR — Multi-Cuisine Restaurant (Frontend Application)
 *
 * Connects to:
 * - Firebase Auth (Email/Password + Google Sign-In)
 * - Firestore (`dishes`, `cuisines`, `users/{uid}/cartItems`) + local `./assets/menu.json` preview fallback
 * - Local delivery-address parser (`./shipping-parser.js`)
 * - Cloud Run Backend (`POST /api/chat`, `POST /api/payments/create-order`, `POST /api/payments/verify`, `GET /api/orders`)
 */
import {
  GoogleAuthProvider,
  createUserWithEmailAndPassword,
  onAuthStateChanged,
  signInWithEmailAndPassword,
  signInWithPopup,
  signOut
} from "https://www.gstatic.com/firebasejs/13.4.0/firebase-auth.js";

import {
  collection,
  deleteDoc,
  doc,
  onSnapshot,
  setDoc
} from "https://www.gstatic.com/firebasejs/13.4.0/firebase-firestore.js";

import { CLOUD_RUN_URL, CUISINES_COLLECTION, DISHES_COLLECTION } from "./config.js";
import { auth, db, isConfigured } from "./firebase.js";
import { renderSafeMarkdown } from "./markdown.js";
import { parseShippingMessage } from "./shipping-parser.js";

const $ = id => document.getElementById(id);

const escapeHTML = value =>
  String(value ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[c]);

const INR = value =>
  "₹" + (Number(value) || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 });

const THEME_KEY = "darbar_theme";
const SESSION_KEY = "darbar_chat_session_id";

const state = {
  dishes: [],
  cuisines: [],
  user: null,
  cartOff: null,
  tray: [], // [{ dish_id, quantity }]
  slipMeta: {
    removedItems: [], // [{ dish_id, quantity }]
    addedIds: [],
    previousTotal: null,
    updated: false
  },
  messages: [
    {
      id: "welcome",
      sender: "bot",
      text: "Welcome to DARBAR! Tell me what you're craving, spice preference, or dietary needs — or open Menu above to browse all 25 dishes.",
      showOrderSlip: false,
      dishIds: []
    }
  ],
  sessionId: sessionStorage.getItem(SESSION_KEY) || null,
  view: "chat", // "chat" | "checkout"
  menuOpen: false,
  pureVegOnly: false,
  cuisineFilter: "all",
  menuQuery: "",
  authSignup: false,
  busyChat: false,
  toastTimer: null
};

const cleanURL = () => String(CLOUD_RUN_URL || "").replace(/\/+$/, "");

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => el.classList.remove("show"), 3200);
}

function safeImageUrl(raw, id) {
  const fallback = `./assets/dishes/${id}.jpg`;
  const val = String(raw || "").trim();
  if (!val) return fallback;
  return /^(?:\.\/assets\/|https:\/\/)/.test(val) ? val : fallback;
}

function normalizeDish(id, d) {
  return {
    ...d,
    id,
    name: String(d.name || id),
    cuisineId: String(d.cuisineId || ""),
    cuisineName: String(d.cuisineName || d.cuisineId || ""),
    description: String(d.description || ""),
    imageUrl: safeImageUrl(d.imageUrl, id),
    type: String(d.type || ""),
    isVeg: Boolean(d.isVeg),
    isVegan: Boolean(d.isVegan),
    isGlutenFree: Boolean(d.isGlutenFree),
    spice: d.spice || {},
    serving: d.serving || {},
    nutrition: d.nutrition || {},
    ingredients: Array.isArray(d.ingredients) ? d.ingredients : [],
    allergens: Array.isArray(d.allergens) ? d.allergens : [],
    info: Array.isArray(d.info) ? d.info : [],
    priceInr: d.priceInr != null ? Number(d.priceInr) : null,
    active: d.active !== false
  };
}

const findDish = id => state.dishes.find(d => d.id === id) || null;
const trayCount = () => state.tray.reduce((sum, i) => sum + Number(i.quantity || 0), 0);
const traySubtotal = (items = state.tray) =>
  items.reduce((sum, i) => sum + ((findDish(i.dish_id)?.priceInr || 0) * Number(i.quantity || 0)), 0);

// ======================================================
// DUAL THEME SYSTEM (Dark: Black + Blue | Light: White + Green)
// ======================================================

function setTheme(mode) {
  const target = mode === "light" ? "light" : "dark";
  const showLightOption = target === "dark";
  document.documentElement.setAttribute("data-theme", target);
  try { localStorage.setItem(THEME_KEY, target); } catch { /* ignore */ }
  $("themeLabel").textContent = showLightOption ? "Light" : "Dark";
  $("themeSunIcon").classList.toggle("hidden", !showLightOption);
  $("themeMoonIcon").classList.toggle("hidden", showLightOption);
  const metaTheme = document.querySelector('meta[name="theme-color"]');
  if (metaTheme) metaTheme.setAttribute("content", target === "dark" ? "#04070d" : "#f3faf5");
}

function bootTheme() {
  let saved = "dark";
  try {
    const val = localStorage.getItem(THEME_KEY);
    if (val === "light" || val === "dark") saved = val;
  } catch { /* ignore */ }
  setTheme(saved);
}

// ======================================================
// VIEW & HEADER STATE
// ======================================================

function updateHeader() {
  const countEl = $("headerItemCount");
  if (countEl) countEl.textContent = String(trayCount());

  if (state.user) {
    const label = (state.user.displayName || state.user.email || "Account").split(/[\s@]/)[0];
    $("authBtn").textContent = label;
    $("authBtn").title = state.user.email || "Manage DARBAR account";
    $("chatInput").placeholder = `Message DARBAR as ${label}…`;
  } else {
    $("authBtn").textContent = "Sign In";
    $("authBtn").title = "Sign in to chat and place orders";
    $("chatInput").placeholder = "Ask DARBAR for dishes, spice levels, or add to order…";
  }
}

function switchView(view) {
  if (view === "checkout" && !state.user) {
    openAuth(false, "Sign in to review checkout and place your order.");
    toast("Please sign in to proceed to checkout.");
    return;
  }
  state.view = view === "checkout" ? "checkout" : "chat";
  const isCheckout = state.view === "checkout";
  $("chatView").classList.toggle("hidden", isCheckout);
  $("checkoutView").classList.toggle("hidden", !isCheckout);

  if (isCheckout) {
    $("checkoutBtn").innerHTML = "<span>Chat</span>";
    renderCheckout();
  } else {
    $("checkoutBtn").innerHTML = `<span>Checkout</span><span id="headerItemCount" class="count-badge">${trayCount()}</span>`;
    renderChat();
  }
}

// ======================================================
// SAFE API CLIENT
// ======================================================

async function _buildFetchRequest(endpoint, payload = null, method = "POST", signal = undefined) {
  if (!state.user) {
    openAuth(false, "Sign in with your account to chat and place orders.");
    throw new Error("Please sign in to continue.");
  }
  const base = cleanURL();
  if (!/^https:\/\//.test(base) && !/^http:\/\/(localhost|127\.0\.0\.1):\d+/.test(base)) {
    throw new Error("Invalid Cloud Run URL in public/js/config.js");
  }
  const token = await state.user.getIdToken();
  const opts = {
    method,
    headers: { Authorization: "Bearer " + token },
    signal
  };
  if (payload !== null && method !== "GET") {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(payload);
  }
  return { url: base + endpoint, opts };
}

async function callAPI(endpoint, payload = null, method = "POST") {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 110000);
  try {
    const { url, opts } = await _buildFetchRequest(endpoint, payload, method, controller.signal);
    const response = await fetch(url, opts);
    let result = {};
    try { result = await response.json(); } catch { /* non-JSON */ }
    if (!response.ok) {
      const reason = typeof result.detail === "string"
        ? result.detail
        : typeof result.message === "string"
          ? result.message
          : `Request failed (${response.status})`;
      throw new Error(reason);
    }
    return result;
  } catch (err) {
    if (err.name === "AbortError") throw new Error("Request timed out. Please retry.");
    if (err instanceof TypeError) throw new Error("Network error reaching server.");
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

async function streamChat(payload, handlers = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 110000);
  try {
    const { url, opts } = await _buildFetchRequest("/api/chat/stream", payload, "POST", controller.signal);
    opts.headers.Accept = "text/event-stream";
    const response = await fetch(url, opts);
    if (response.status === 404 || response.status === 405) {
      return await callAPI("/api/chat", payload, "POST");
    }
    if (!response.ok || !response.body) {
      let result = {};
      try { result = await response.json(); } catch { /* non-JSON */ }
      throw new Error(typeof result.detail === "string" ? result.detail : `Request failed (${response.status})`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalPayload = null;

    const dispatchBlock = block => {
      const lines = block.split(/\r?\n/);
      let eventName = "message";
      const dataLines = [];
      for (const line of lines) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      if (!dataLines.length) return;
      let parsed = {};
      try { parsed = JSON.parse(dataLines.join("\n")); } catch { return; }

      if (eventName === "session") handlers.onSession?.(parsed);
      else if (eventName === "status") handlers.onStatus?.(parsed);
      else if (eventName === "state") handlers.onState?.(parsed);
      else if (eventName === "delta") handlers.onDelta?.(parsed);
      else if (eventName === "done") finalPayload = parsed;
      else if (eventName === "error") throw new Error(parsed.detail || "AI service temporarily unavailable");
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let match;
      while ((match = /\r?\n\r?\n/.exec(buffer)) !== null) {
        const block = buffer.slice(0, match.index);
        buffer = buffer.slice(match.index + match[0].length);
        if (block.trim()) dispatchBlock(block);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) dispatchBlock(buffer.trim());
    return finalPayload || {};
  } catch (err) {
    if (err.name === "AbortError") throw new Error("Request timed out. Please retry.");
    if (err instanceof TypeError) throw new Error("Network error reaching server.");
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

// ======================================================
// ORDER TRAY & DIFF SLIP HELPERS
// ======================================================

function diffAndApplyTray(nextItems) {
  const prevItems = state.tray.map(t => ({ ...t }));
  const prevTotal = traySubtotal(prevItems);
  const nextNormalized = (Array.isArray(nextItems) ? nextItems : [])
    .filter(i => i?.dish_id)
    .map(i => ({
      dish_id: i.dish_id,
      quantity: Math.min(10, Math.max(1, Number(i.quantity) || 1))
    }));

  const prevMap = new Map(prevItems.map(i => [i.dish_id, i.quantity]));
  const nextMap = new Map(nextNormalized.map(i => [i.dish_id, i.quantity]));

  const removedItems = prevItems.filter(i => !nextMap.has(i.dish_id));
  const addedIds = nextNormalized
    .filter(i => (nextMap.get(i.dish_id) || 0) > (prevMap.get(i.dish_id) || 0))
    .map(i => i.dish_id);

  state.tray = nextNormalized;
  state.slipMeta = {
    removedItems,
    addedIds,
    previousTotal: prevItems.length ? prevTotal : null,
    updated: true
  };
  updateHeader();
  if (state.view === "checkout") renderCheckout();
}

async function syncCartDoc(dishId, quantity) {
  if (!isConfigured || !state.user || !db) return;
  try {
    const ref = doc(db, "users", state.user.uid, "cartItems", dishId);
    if (quantity <= 0) await deleteDoc(ref);
    else await setDoc(ref, { dishId, quantity, updatedAt: new Date().toISOString() });
  } catch { /* non-fatal */ }
}

function adjustTrayDish(dishId, delta, pushSlipMessage = false) {
  if (!state.user) {
    openAuth(false, "Sign in to add dishes to your order.");
    toast("Please sign in first to add dishes to your order.");
    return false;
  }
  const dish = findDish(dishId);
  if (!dish || !dish.priceInr) {
    toast("Dish price is unavailable.");
    return false;
  }
  const existing = state.tray.find(t => t.dish_id === dishId);
  const nextQty = (existing ? existing.quantity : 0) + delta;
  if (nextQty > 10) {
    toast("Maximum 10 per dish.");
    return false;
  }
  const nextItems = state.tray.map(t => ({ ...t }));
  const idx = nextItems.findIndex(t => t.dish_id === dishId);
  if (nextQty <= 0) {
    if (idx >= 0) nextItems.splice(idx, 1);
  } else if (idx >= 0) {
    nextItems[idx].quantity = nextQty;
  } else {
    nextItems.push({ dish_id: dishId, quantity: nextQty });
  }

  diffAndApplyTray(nextItems);
  syncCartDoc(dishId, Math.max(0, nextQty));

  if (pushSlipMessage) {
    state.messages.push({
      id: "slip-" + Date.now(),
      sender: "bot",
      text: `Added ${dish.name} (${INR(dish.priceInr)}). Here's your updated order:`,
      showOrderSlip: true,
      dishIds: []
    });
  }
  renderChat();
  return true;
}

// ======================================================
// CHAT RENDERER & INLINE ORDER SLIP CARD
// ======================================================

function createOrderSlipElement() {
  const slip = document.createElement("div");
  slip.className = "order-slip";

  const currentTotal = traySubtotal();
  const prevTotal = state.slipMeta.previousTotal;

  slip.innerHTML = `
    <div class="slip-head">
      <span>Your order</span>
      ${state.slipMeta.updated ? '<span class="slip-badge">Updated</span>' : ""}
    </div>
    <div class="slip-items"></div>
    <div class="slip-total">
      <span>Total</span>
      <div>
        ${prevTotal !== null && prevTotal !== currentTotal ? `<span class="slip-old-total">${INR(prevTotal)}</span>` : ""}
        <span>${INR(currentTotal)}</span>
      </div>
    </div>
  `;

  const list = slip.querySelector(".slip-items");
  for (const rem of state.slipMeta.removedItems || []) {
    const d = findDish(rem.dish_id);
    const row = document.createElement("div");
    row.className = "slip-row removed";
    row.innerHTML = `<span>${escapeHTML(d?.name || rem.dish_id)} × ${rem.quantity}</span><span>${INR((d?.priceInr || 0) * rem.quantity)}</span>`;
    list.append(row);
  }

  const addedSet = new Set(state.slipMeta.addedIds || []);
  for (const item of state.tray) {
    const d = findDish(item.dish_id);
    const isAdded = addedSet.has(item.dish_id);
    const row = document.createElement("div");
    row.className = "slip-row" + (isAdded ? " added" : "");
    row.innerHTML = `<span>${isAdded ? "+ " : ""}${escapeHTML(d?.name || item.dish_id)} × ${item.quantity}</span><span>${INR((d?.priceInr || 0) * item.quantity)}</span>`;
    list.append(row);
  }

  if (!state.tray.length) {
    const empty = document.createElement("div");
    empty.className = "muted-xs";
    empty.textContent = "No dishes in order yet.";
    list.append(empty);
  }

  const cta = document.createElement("button");
  cta.type = "button";
  cta.className = "slip-cta";
  cta.disabled = !state.tray.length;
  cta.textContent = "Place order";
  cta.addEventListener("click", () => switchView("checkout"));
  slip.append(cta);

  return slip;
}

function createRecGridElement(dishIds) {
  const dishes = (Array.isArray(dishIds) ? dishIds : []).map(findDish).filter(Boolean).slice(0, 6);
  if (!dishes.length) return null;

  const grid = document.createElement("div");
  grid.className = "chat-recs";
  grid.innerHTML = dishes.map(d => `
    <article class="rec-chip-card">
      <img src="${escapeHTML(d.imageUrl)}" alt="${escapeHTML(d.name)}" loading="lazy" />
      <div class="rec-chip-body">
        <div class="rec-chip-title">
          <span>${escapeHTML(d.name)}</span>
          <span class="veg-dot ${d.isVeg ? "veg" : "nonveg"}"></span>
        </div>
        <div class="rec-chip-meta">${escapeHTML(d.cuisineName)} · ${d.priceInr ? INR(d.priceInr) : "N/A"}</div>
        <div class="rec-chip-actions">
          <button type="button" class="primary${!state.user ? " locked-add" : ""}" data-rec-add="${escapeHTML(d.id)}" ${!d.priceInr ? "disabled" : ""} title="${!state.user ? "Sign in to add dishes" : "Add to order"}">${!state.user ? "🔒 Add" : "+ Add"}</button>
          <button type="button" data-rec-info="${escapeHTML(d.id)}">Info</button>
        </div>
      </div>
    </article>
  `).join("");
  return grid;
}

function scrollChatToBottom(force = false) {
  const stream = $("chatStream");
  if (!stream) return;
  const nearBottom = stream.scrollHeight - stream.scrollTop - stream.clientHeight < 140;
  if (force || nearBottom) {
    stream.scrollTop = stream.scrollHeight;
  }
}

function formatElapsed(ms) {
  const sec = Math.max(0, Number(ms) || 0) / 1000;
  return `${sec.toFixed(1)}s`;
}

function updateTraceElement(details, msg) {
  const steps = Array.isArray(msg.steps) ? msg.steps : [];
  const isLive = Boolean(msg.pending || msg.streaming);
  const hasError = steps.some(s => s.status === "error");
  const activeStep = [...steps].reverse().find(s => s.status === "active");

  details.className = "agent-trace" + (isLive ? " live" : "") + (hasError ? " error" : "");
  const wantOpen = Boolean(msg.traceOpen);
  if (details.open !== wantOpen) {
    details.open = wantOpen;
  }

  let titleText = "Agent activity";
  if (isLive && activeStep?.label) {
    titleText = activeStep.label;
  } else if (hasError) {
    titleText = "Interrupted · view steps";
  } else {
    const count = steps.length;
    const noun = count === 1 ? "step" : "steps";
    titleText = `Agent activity · ${count} ${noun}`;
  }

  const timeText = isLive
    ? formatElapsed(Date.now() - (msg.startedAt || Date.now()))
    : msg.elapsedMs != null
      ? formatElapsed(msg.elapsedMs)
      : "";

  const sparkMarkup = isLive
    ? `<span class="thinking-dot" aria-hidden="true"></span>`
    : `<span class="trace-spark" aria-hidden="true">${hasError ? "!" : "✦"}</span>`;

  const stepsMarkup = steps
    .map(step => {
      const st = step.status || "done";
      const icon = st === "done" ? "✓" : st === "error" ? "!" : "";
      const dur = step.durationMs != null ? `<span class="trace-step-dur">${escapeHTML(formatElapsed(step.durationMs))}</span>` : "";
      return `
        <li class="trace-step ${escapeHTML(st)}">
          <span class="trace-node" aria-hidden="true">${icon}</span>
          <span class="trace-step-label">${escapeHTML(step.label)}</span>
          ${dur}
        </li>
      `;
    })
    .join("");

  details.innerHTML = `
    <summary class="trace-summary">
      ${sparkMarkup}
      <span class="trace-title">${escapeHTML(titleText)}</span>
      <span class="trace-meta">
        <span class="trace-time">${escapeHTML(timeText)}</span>
        <svg class="trace-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M6 9l6 6 6-6"></path>
        </svg>
      </span>
    </summary>
    <ul class="trace-list">${stepsMarkup}</ul>
  `;
}

function createTraceElement(msg) {
  const details = document.createElement("details");
  details.addEventListener("toggle", () => {
    msg.traceOpen = details.open;
  });
  updateTraceElement(details, msg);
  return details;
}

function renderBotBubbleContent(row, bubble, msg) {
  const hasSteps = Array.isArray(msg.steps) && msg.steps.length > 0;
  row.classList.toggle("pending", Boolean(msg.pending));
  if (hasSteps && !msg.text) {
    bubble.hidden = true;
    bubble.innerHTML = "";
    return;
  }
  bubble.hidden = false;
  if (msg.pending) {
    bubble.innerHTML = `<span class="thinking-dot" aria-hidden="true"></span><span>${escapeHTML(msg.text)}</span>`;
  } else {
    bubble.innerHTML = renderSafeMarkdown(msg.text, Boolean(msg.streaming));
  }
}

function renderChat(forceScroll = false) {
  const stream = $("chatStream");
  stream.innerHTML = "";

  let lastSlipIdx = -1;
  for (let i = state.messages.length - 1; i >= 0; i--) {
    if (state.messages[i].showOrderSlip) {
      lastSlipIdx = i;
      break;
    }
  }

  state.messages.forEach((msg, idx) => {
    const row = document.createElement("div");
    row.className = `msg-row ${msg.sender}${msg.pending ? " pending" : ""} msg-anim`;
    row.dataset.msgId = String(msg.id);

    if (msg.sender === "user") {
      const bubble = document.createElement("div");
      bubble.className = "bubble";
      bubble.textContent = msg.text;
      row.append(bubble);
    } else {
      const col = document.createElement("div");
      col.className = "msg-col";

      if (msg.steps?.length) {
        col.append(createTraceElement(msg));
      }

      const bubble = document.createElement("div");
      bubble.className = "bubble";
      renderBotBubbleContent(row, bubble, msg);
      col.append(bubble);

      if (msg.dishIds?.length) {
        const recs = createRecGridElement(msg.dishIds);
        if (recs) col.append(recs);
      }

      if (msg.showOrderSlip && idx === lastSlipIdx) {
        col.append(createOrderSlipElement());
      }

      row.append(col);
    }

    stream.append(row);
  });

  scrollChatToBottom(forceScroll);
}

// ======================================================
// LOCAL ADDRESS AUTOFILL + CHAT SUBMISSION
// ======================================================

function applyParsedShipping(found) {
  const map = {
    name: "shipName",
    phone: "shipPhone",
    address: "shipAddress",
    city: "shipCity",
    state: "shipState",
    pincode: "shipPincode"
  };
  const updated = [];
  for (const [k, v] of Object.entries(found || {})) {
    const input = $(map[k]);
    if (!input || !v) continue;
    input.value = v;
    updated.push(k);
  }
  if (updated.length) {
    $("shippingForm").classList.add("autofilled");
    toast(`Auto-filled ${updated.length} delivery field(s) locally.`);
  }
  return updated;
}

async function sendChat(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.busyChat) return;

  const parsedShipping = parseShippingMessage(text);
  const parsedCount = Object.keys(parsedShipping).length;
  if (parsedCount >= 2 && (parsedShipping.pincode || parsedShipping.phone || parsedCount >= 3)) {
    const localFields = applyParsedShipping(parsedShipping);
    state.messages.push({ id: "u-" + Date.now(), sender: "user", text });
    state.messages.push({
      id: "b-" + Date.now(),
      sender: "bot",
      text: `Auto-filled ${localFields.join(", ")} locally in Express Checkout. Open Checkout to review and confirm.`,
      showOrderSlip: state.tray.length > 0,
      dishIds: []
    });
    renderChat();
    return;
  }

  if (!state.user) {
    openAuth(false, "Sign in to chat with DARBAR and update your order.");
    return;
  }

  state.messages.push({ id: "u-" + Date.now(), sender: "user", text });
  const startedAt = Date.now();
  const pendingMsg = {
    id: "p-" + startedAt,
    sender: "bot",
    text: "",
    pending: true,
    streaming: false,
    showOrderSlip: false,
    dishIds: [],
    startedAt,
    elapsedMs: null,
    traceOpen: true,
    steps: [{ stage: "thinking", label: "Thinking…", status: "active", startedAt, durationMs: null }]
  };
  state.messages.push(pendingMsg);
  renderChat(true);

  state.busyChat = true;
  $("chatSendBtn").disabled = true;

  let targetText = "";
  let shownLen = 0;
  let rafId = null;
  let orderChanged = false;
  let finishResolve = null;

  const paintActiveTrace = () => {
    const row = $("chatStream").querySelector(`[data-msg-id="${CSS.escape(String(pendingMsg.id))}"]`);
    if (row) {
      const traceEl = row.querySelector(".agent-trace");
      if (traceEl) {
        updateTraceElement(traceEl, pendingMsg);
        scrollChatToBottom();
        return;
      }
    }
    renderChat();
  };

  const pushAgentStep = (stage, label) => {
    const now = Date.now();
    const last = pendingMsg.steps[pendingMsg.steps.length - 1];
    if (last && last.stage === stage && last.label === label) return;
    for (const s of pendingMsg.steps) {
      if (s.status === "active") {
        s.status = "done";
        s.durationMs = Math.max(0, now - (s.startedAt || now));
      }
    }
    pendingMsg.steps.push({ stage, label, status: "active", startedAt: now, durationMs: null });
    paintActiveTrace();
  };

  const finishAgentSteps = (isError = false) => {
    const now = Date.now();
    pendingMsg.elapsedMs = Math.max(0, now - pendingMsg.startedAt);
    for (const s of pendingMsg.steps) {
      if (s.status === "active") {
        s.status = isError ? "error" : "done";
        s.durationMs = Math.max(0, now - (s.startedAt || now));
      }
    }
    pendingMsg.traceOpen = Boolean(isError);
  };

  const traceTimer = setInterval(() => {
    const row = $("chatStream").querySelector(`[data-msg-id="${CSS.escape(String(pendingMsg.id))}"]`);
    const timeEl = row?.querySelector(".agent-trace .trace-time");
    if (timeEl && (pendingMsg.pending || pendingMsg.streaming)) {
      timeEl.textContent = formatElapsed(Date.now() - pendingMsg.startedAt);
    }
  }, 150);

  const paintActiveBubble = () => {
    const row = $("chatStream").querySelector(`[data-msg-id="${CSS.escape(String(pendingMsg.id))}"]`);
    if (row) {
      const bubble = row.querySelector(".bubble");
      if (bubble) renderBotBubbleContent(row, bubble, pendingMsg);
      scrollChatToBottom();
    } else {
      renderChat();
    }
  };

  const syncRowExtras = () => {
    const row = $("chatStream").querySelector(`[data-msg-id="${CSS.escape(String(pendingMsg.id))}"]`);
    if (!row) {
      renderChat();
      return;
    }
    const col = row.querySelector(".msg-col");
    if (!col) return;
    col.querySelector(".chat-recs")?.remove();
    col.querySelector(".order-slip")?.remove();
    if (pendingMsg.dishIds?.length) {
      const recs = createRecGridElement(pendingMsg.dishIds);
      if (recs) col.append(recs);
    }
    if (pendingMsg.showOrderSlip) {
      col.append(createOrderSlipElement());
    }
    scrollChatToBottom();
  };

  const stepReveal = () => {
    rafId = null;
    if (shownLen < targetText.length) {
      const remaining = targetText.length - shownLen;
      const step = Math.max(2, Math.ceil(remaining * 0.24));
      shownLen = Math.min(targetText.length, shownLen + step);
      pendingMsg.text = targetText.slice(0, shownLen);
      pendingMsg.pending = false;
      paintActiveBubble();
    }
    if (shownLen < targetText.length) {
      rafId = requestAnimationFrame(stepReveal);
    } else if (finishResolve) {
      const done = finishResolve;
      finishResolve = null;
      done();
    }
  };

  const ensureRevealing = () => {
    if (!rafId) rafId = requestAnimationFrame(stepReveal);
  };

  const waitRevealFlush = () => {
    if (shownLen >= targetText.length) return Promise.resolve();
    return new Promise(resolve => {
      finishResolve = resolve;
      ensureRevealing();
      setTimeout(() => {
        if (finishResolve) {
          const done = finishResolve;
          finishResolve = null;
          done();
        }
      }, 360);
    });
  };

  try {
    const result = await streamChat(
      { message: text, sessionId: state.sessionId },
      {
        onSession: ({ sessionId }) => {
          if (sessionId) {
            state.sessionId = sessionId;
            sessionStorage.setItem(SESSION_KEY, sessionId);
          }
        },
        onStatus: ({ stage, label }) => {
          if (label) {
            pushAgentStep(stage || "working", label);
          }
        },
        onState: payload => {
          let changed = false;
          if (Array.isArray(payload.dish_ids) && payload.dish_ids.length) {
            pendingMsg.dishIds = payload.dish_ids;
            changed = true;
          }
          if (payload.ui_action?.type === "CHECKOUT_REVIEW" && Array.isArray(payload.ui_action.items)) {
            diffAndApplyTray(payload.ui_action.items);
            orderChanged = true;
            changed = true;
          } else if (payload.order && Array.isArray(payload.order.items)) {
            diffAndApplyTray(payload.order.items);
            orderChanged = true;
            changed = true;
          }
          if (changed) {
            pendingMsg.showOrderSlip = orderChanged || (state.tray.length > 0 && payload.ui_action?.type === "CHECKOUT_REVIEW");
            syncRowExtras();
          }
        },
        onDelta: ({ text: chunk }) => {
          if (!chunk) return;
          if (!targetText && !pendingMsg.steps.some(s => s.stage === "writing")) {
            pushAgentStep("writing", "Writing response…");
          }
          targetText += chunk;
          pendingMsg.pending = false;
          pendingMsg.streaming = true;
          ensureRevealing();
        }
      }
    );

    if (result.sessionId) {
      state.sessionId = result.sessionId;
      sessionStorage.setItem(SESSION_KEY, result.sessionId);
    }

    if (result.ui_action?.type === "CHECKOUT_REVIEW" && Array.isArray(result.ui_action.items)) {
      if (!orderChanged) diffAndApplyTray(result.ui_action.items);
      orderChanged = true;
    } else if (result.order && Array.isArray(result.order.items) && !orderChanged) {
      diffAndApplyTray(result.order.items);
      orderChanged = true;
    }

    const finalText = result.reply || result.message || targetText || "How else can I help?";
    if (finalText.length > targetText.length && finalText.startsWith(targetText)) {
      targetText = finalText;
      pendingMsg.pending = false;
      pendingMsg.streaming = true;
    }
    if (targetText) {
      await waitRevealFlush();
    }
    if (rafId) {
      cancelAnimationFrame(rafId);
      rafId = null;
    }

    finishAgentSteps(false);
    pendingMsg.pending = false;
    pendingMsg.streaming = false;
    pendingMsg.text = finalText;
    if (Array.isArray(result.dish_ids)) {
      pendingMsg.dishIds = result.dish_ids;
    }
    pendingMsg.showOrderSlip = orderChanged || (state.tray.length > 0 && result.ui_action?.type === "CHECKOUT_REVIEW");

    if (result.ui_action?.type === "CHECKOUT_REVIEW") {
      toast("Order ready for checkout review!");
    }
  } catch (err) {
    if (rafId) cancelAnimationFrame(rafId);
    finishAgentSteps(true);
    pendingMsg.pending = false;
    pendingMsg.streaming = false;
    pendingMsg.text = "⚠ " + err.message;
  } finally {
    clearInterval(traceTimer);
    if (rafId) cancelAnimationFrame(rafId);
    state.busyChat = false;
    $("chatSendBtn").disabled = false;
    renderChat(true);
  }
}

// ======================================================
// MENU MODAL & DISH DETAILS
// ======================================================

function setMenuOpen(open) {
  state.menuOpen = Boolean(open);
  $("menuModal").classList.toggle("hidden", !state.menuOpen);
  if (state.menuOpen) {
    renderMenuCards();
  } else {
    $("cuisinesDropdown").classList.add("hidden");
  }
}

function renderMenuCards() {
  $("pureVegBtn").classList.toggle("active", state.pureVegOnly);
  const cuisineLabel = {
    all: "Cuisines",
    "tandoor-mughlai": "Tandoor & Mughlai",
    "north-indian": "North Indian",
    "south-indian": "South Indian",
    "indo-chinese": "Indo-Chinese",
    italian: "Italian"
  }[state.cuisineFilter] || "Cuisines";

  $("cuisinesBtnLabel").textContent = cuisineLabel;
  $("cuisinesBtn").classList.toggle("active", state.cuisineFilter !== "all");

  const q = state.menuQuery.trim().toLowerCase();
  const filtered = state.dishes.filter(d => {
    if (!d.active) return false;
    if (state.pureVegOnly && !d.isVeg) return false;
    if (state.cuisineFilter !== "all" && d.cuisineId !== state.cuisineFilter) return false;
    if (q) {
      const hay = [d.name, d.cuisineName, d.description, d.type, ...d.allergens, ...d.ingredients].join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  $("menuCount").textContent = `${filtered.length} of ${state.dishes.length} dishes`;
  $("menuCardsContainer").innerHTML = filtered.map(d => `
    <article class="catalog-card">
      <div class="catalog-thumb" data-dish-info="${escapeHTML(d.id)}">
        <img src="${escapeHTML(d.imageUrl)}" alt="${escapeHTML(d.name)}" loading="lazy" />
      </div>
      <div class="catalog-meta">
        <span>${escapeHTML(d.cuisineName)} · ${escapeHTML(d.type || (d.isVeg ? "Veg" : "Non-veg"))}</span>
        <span class="veg-dot ${d.isVeg ? "veg" : "nonveg"}" title="${d.isVeg ? "Vegetarian" : "Non-Vegetarian"}"></span>
      </div>
      <h4 data-dish-info="${escapeHTML(d.id)}">${escapeHTML(d.name)}</h4>
      <p class="catalog-desc">${escapeHTML(d.description)}</p>
      <div class="pill-row">
        <span class="tag">${escapeHTML(d.spice?.label || "Mild")} spice</span>
        <span class="tag">${d.nutrition?.calories ?? "—"} kcal</span>
        ${d.isGlutenFree ? '<span class="tag">Gluten-free</span>' : ""}
        ${d.allergens.length ? `<span class="tag">Contains: ${escapeHTML(d.allergens.join(", "))}</span>` : ""}
      </div>
      <div class="catalog-price">${d.priceInr ? INR(d.priceInr) : "Price N/A"}</div>
      <div class="catalog-buttons">
        <button type="button" class="primary-add${!state.user ? " locked-add" : ""}" data-menu-add="${escapeHTML(d.id)}" ${!d.priceInr ? "disabled" : ""} title="${!state.user ? "Sign in to add to order" : "Add to order"}">${!state.user ? "🔒 Sign in to order" : "+ Add to order"}</button>
        <button type="button" data-dish-info="${escapeHTML(d.id)}">Info</button>
      </div>
    </article>
  `).join("") || '<p class="muted-sm">No dishes match your filter.</p>';
}

function openDishModal(dishId) {
  const d = findDish(dishId);
  if (!d) return;
  const n = d.nutrition || {};
  $("dishModalBody").innerHTML = `
    <span class="badge-soft">${escapeHTML(d.cuisineName)} · ${d.isVeg ? "Vegetarian" : "Non-Vegetarian"}</span>
    <h3 id="dishModalTitle" style="margin:0.45rem 0 0;">${escapeHTML(d.name)} — ${d.priceInr ? INR(d.priceInr) : "N/A"}</h3>
    <img class="modal-dish-img" src="${escapeHTML(d.imageUrl)}" alt="${escapeHTML(d.name)}" />
    <p class="muted-sm" style="margin-bottom:0.65rem;">${escapeHTML(d.description)}</p>
    <div class="nutrition-grid">
      <div><strong>${n.calories ?? "—"} kcal</strong>Calories</div>
      <div><strong>${n.protein ?? "—"} g</strong>Protein</div>
      <div><strong>${n.carbs ?? "—"} g</strong>Carbs</div>
      <div><strong>${n.fat ?? "—"} g</strong>Fat</div>
      <div><strong>${n.fiber ?? "—"} g</strong>Fibre</div>
      <div><strong>${n.sodium ?? "—"} mg</strong>Sodium</div>
    </div>
    <p class="muted-xs"><strong>Ingredients:</strong> ${escapeHTML(d.ingredients.join(", ") || "—")}</p>
    <p class="muted-xs"><strong>Allergens:</strong> ${escapeHTML(d.allergens.join(", ") || "None common")} (approximate; confirm with kitchen)</p>
    ${d.servedWith ? `<p class="muted-xs"><strong>Best served with:</strong> ${escapeHTML(d.servedWith)}</p>` : ""}
    <div style="display:flex;gap:0.5rem;margin-top:0.9rem;">
      <button type="button" class="btn-primary${!state.user ? " locked-add" : ""}" id="modalAddDishBtn" data-dish="${escapeHTML(d.id)}" ${!d.priceInr ? "disabled" : ""} title="${!state.user ? "Sign in to add to order" : "Add to order"}">${!state.user ? "🔒 Sign in to order" : "+ Add to order"}</button>
      <button type="button" class="btn-secondary" id="modalAskAiBtn" data-dish="${escapeHTML(d.name)}">Ask AI host</button>
    </div>
  `;
  $("dishModal").classList.remove("hidden");
}

// ======================================================
// EXPRESS CHECKOUT & RAZORPAY TEST CHECKOUT
// ======================================================

function renderCheckout() {
  const count = trayCount();
  const subtotal = traySubtotal();
  $("checkoutHeadline").textContent = `${count} item${count === 1 ? "" : "s"} in your order`;
  $("checkoutSubline").textContent = count
    ? `Subtotal ${INR(subtotal)} · Adjust quantities or swap in chat`
    : "Open Menu or ask DARBAR in chat to add dishes";
  $("checkoutGrandTotal").textContent = INR(subtotal);

  const list = $("checkoutItemsList");
  const allergensBox = $("checkoutAllergens");
  if (!state.tray.length) {
    list.innerHTML = '<p class="muted-sm">No dishes in your order yet.</p>';
    allergensBox.classList.add("hidden");
    return;
  }

  const allergenSet = new Set();
  list.innerHTML = state.tray.map(entry => {
    const d = findDish(entry.dish_id);
    const price = d?.priceInr || 0;
    (d?.allergens || []).forEach(a => allergenSet.add(a));
    return `
      <div class="checkout-item-row">
        <div class="checkout-item-left">
          <img src="${escapeHTML(d?.imageUrl || `./assets/dishes/${entry.dish_id}.jpg`)}" alt="${escapeHTML(d?.name || entry.dish_id)}" />
          <div style="min-width:0;">
            <div class="checkout-item-title">${escapeHTML(d?.name || entry.dish_id)}</div>
            <div class="muted-xs">${escapeHTML(d?.cuisineName || "")} · ${INR(price)} each</div>
          </div>
        </div>
        <div class="qty-group">
          <button type="button" class="qty-btn" data-qty-id="${escapeHTML(entry.dish_id)}" data-qty-delta="-1">−</button>
          <span class="qty-val">${entry.quantity}</span>
          <button type="button" class="qty-btn plus" data-qty-id="${escapeHTML(entry.dish_id)}" data-qty-delta="1">+</button>
          <span class="line-price">${INR(price * entry.quantity)}</span>
        </div>
      </div>`;
  }).join("");

  if (allergenSet.size) {
    allergensBox.textContent = `Allergens in order: ${[...allergenSet].sort().join(", ")} (approximate; confirm severe allergies with kitchen).`;
    allergensBox.classList.remove("hidden");
  } else {
    allergensBox.classList.add("hidden");
  }
}

let paymentInProgress = false;
const setPayStatus = (text, type = "") => {
  const el = $("payStatus");
  el.textContent = text;
  el.className = "pay-status " + type;
};

function openReceiptModal(kind, { reference = "", items = [], shipping = null, total = 0, message = "" } = {}) {
  const ok = kind === "success";
  const pending = kind === "pending";
  $("receiptEyebrow").textContent = ok ? "RAZORPAY TEST MODE · PAID" : pending ? "VERIFICATION NEEDED" : "CHECKOUT NOT COMPLETED";
  $("receiptTitle").textContent = ok ? "Your DARBAR order is confirmed!" : pending ? "Payment status needs checking" : "Payment not completed";
  $("receiptDesc").textContent = ok
    ? "Payment verified and sent to our kitchen."
    : pending
      ? "Check My Orders before trying again."
      : message || "No order was charged.";

  const box = $("receiptDetailsBox");
  box.classList.toggle("hidden", !ok);
  if (ok) {
    $("receiptItems").innerHTML = items.map(i => `
      <div class="receipt-item-row">
        <span>${escapeHTML(i.name)} × ${i.quantity}</span>
        <strong>${INR(i.price * i.quantity)}</strong>
      </div>
    `).join("");
    $("receiptRef").textContent = String(reference);
    $("receiptAddress").textContent = shipping
      ? [shipping.name, shipping.address, shipping.city, shipping.state, shipping.pincode].filter(Boolean).join(", ")
      : "";
    $("receiptTotal").textContent = INR(total);
  }
  $("receiptNote").textContent = ok ? "Test-mode payment receipt." : "";
  $("receiptModal").classList.remove("hidden");
}

async function payWithRazorpay() {
  if (paymentInProgress) return;
  if (!state.user) {
    openAuth(false, "Please sign in to place your DARBAR order.");
    return;
  }
  if (!state.tray.length) {
    toast("Add at least one dish before paying.");
    return;
  }
  if (!$("shippingForm").reportValidity()) return;

  const shipping = {
    name: $("shipName").value.trim(),
    phone: $("shipPhone").value.trim(),
    address: $("shipAddress").value.trim(),
    city: $("shipCity").value.trim(),
    state: $("shipState").value.trim(),
    pincode: $("shipPincode").value.trim()
  };

  if (!/^[+\d\s()-]{10,17}$/.test(shipping.phone) || !/^[0-9]{6}$/.test(shipping.pincode)) {
    setPayStatus("Enter a valid mobile number and 6-digit pincode.", "error");
    return;
  }

  const lineSummary = state.tray.map(t => {
    const d = findDish(t.dish_id);
    return { name: d?.name || t.dish_id, quantity: t.quantity, price: d?.priceInr || 0 };
  });
  const subtotal = traySubtotal();
  const descText = lineSummary.map(i => `${i.name} × ${i.quantity}`).join(", ");

  if (!window.confirm(`Review DARBAR order (${descText}). Estimated total: ${INR(subtotal)}. Open Razorpay checkout?`)) {
    return;
  }

  paymentInProgress = true;
  $("payRazorpayBtn").disabled = true;
  const release = () => { paymentInProgress = false; $("payRazorpayBtn").disabled = false; };
  setPayStatus("Creating secure order…");

  try {
    const order = await callAPI("/api/payments/create-order", { items: state.tray, shipping });
    if (typeof window.Razorpay !== "function") {
      throw new Error("Razorpay Checkout script failed to load.");
    }

    let handled = false;
    const rzp = new window.Razorpay({
      key: order.key_id,
      amount: order.amount_paise,
      currency: "INR",
      name: "DARBAR",
      description: descText.slice(0, 120),
      order_id: order.razorpay_order_id,
      prefill: { name: shipping.name, contact: shipping.phone },
      notes: { checkout_intent_id: order.checkout_intent_id },
      theme: { color: "#2563eb" },
      modal: {
        ondismiss: () => {
          if (handled) return;
          handled = true;
          setPayStatus("Checkout closed before payment confirmation.");
          openReceiptModal("failed", { message: "Checkout window was closed before payment completed." });
          release();
        }
      },
      handler: async response => {
        if (handled) return;
        handled = true;
        setPayStatus("Verifying payment…");
        try {
          const verified = await callAPI("/api/payments/verify", {
            checkout_intent_id: order.checkout_intent_id,
            razorpay_order_id: response.razorpay_order_id,
            razorpay_payment_id: response.razorpay_payment_id,
            razorpay_signature: response.razorpay_signature
          });
          if (verified.status === "paid" && verified.order_id) {
            setPayStatus(`✓ Order confirmed (${verified.order_id})`, "success");
            diffAndApplyTray([]);
            renderCheckout();
            openReceiptModal("success", {
              reference: verified.order_id,
              items: lineSummary,
              shipping,
              total: subtotal
            });
          } else {
            setPayStatus("Payment verification pending.", "error");
            openReceiptModal("pending");
          }
        } catch {
          setPayStatus("Could not verify payment. Check Orders before retrying.", "error");
          openReceiptModal("pending");
        } finally {
          release();
        }
      }
    });
    rzp.on("payment.failed", () => {
      if (handled) return;
      handled = true;
      setPayStatus("Payment failed or declined.", "error");
      openReceiptModal("failed", { message: "Razorpay reported the test payment failed or was declined." });
      release();
    });
    rzp.open();
  } catch (err) {
    setPayStatus("Checkout failed: " + err.message, "error");
    openReceiptModal("failed", { message: err.message });
    release();
  }
}

// ======================================================
// ORDERS HISTORY & AUTH MODALS
// ======================================================

async function loadOrders() {
  const list = $("ordersList");
  if (!state.user) {
    list.innerHTML = '<p class="muted-sm">Sign in to view your DARBAR order history.</p>';
    return;
  }
  list.innerHTML = '<p class="muted-sm">Loading orders…</p>';
  try {
    const data = await callAPI("/api/orders", null, "GET");
    const orders = Array.isArray(data.orders) ? data.orders : [];
    if (!orders.length) {
      list.innerHTML = '<p class="muted-sm">No orders placed yet.</p>';
      return;
    }
    list.innerHTML = orders.map(o => `
      <article class="order-card">
        <div class="order-card-head">
          <strong>Order #${escapeHTML(o.order_id)}</strong>
          <span class="order-status-pill">${escapeHTML(o.order_status || "confirmed")}</span>
        </div>
        <div>${(o.items || []).map(i => `${escapeHTML(i.name || i.dish_id)} × ${i.quantity}`).join(", ")}</div>
        <div style="display:flex;justify-content:space-between;color:var(--text-secondary);">
          <span>${escapeHTML(o.shipping?.name || "")}, ${escapeHTML(o.shipping?.city || "")} ${escapeHTML(o.shipping?.pincode || "")}</span>
          <strong style="color:var(--accent-text);">${INR(o.subtotal_inr || (o.amount_paise || 0) / 100)}</strong>
        </div>
      </article>
    `).join("");
  } catch (err) {
    list.innerHTML = `<p class="error-text">${escapeHTML(err.message)}</p>`;
  }
}

function openAuth(signup = false, promptText = "Sign in to order dishes and chat with our host.") {
  state.authSignup = Boolean(signup);
  $("authHeading").textContent = state.authSignup ? "Join DARBAR." : "Welcome back.";
  $("authModalPrompt").textContent = promptText;
  $("emailAuthSubmitBtn").textContent = state.authSignup ? "Create account" : "Sign in with email ↗";
  $("authSwitchLabel").textContent = state.authSignup ? "Already have an account?" : "New here?";
  $("authSwitchBtn").textContent = state.authSignup ? "Sign in" : "Create account";
  $("authErrorMsg").classList.add("hidden");

  const signedIn = Boolean(state.user);
  $("signedInPanel").classList.toggle("hidden", !signedIn);
  $("signInPanel").classList.toggle("hidden", signedIn);
  if (signedIn) {
    $("accountNameDisplay").textContent = state.user.displayName || "DARBAR Guest";
    $("accountEmailDisplay").textContent = state.user.email || "";
  }
  $("authModal").classList.remove("hidden");
}

// ======================================================
// FIREBASE BINDINGS & FALLBACK LOCAL MENU
// ======================================================

async function loadFallbackMenu() {
  try {
    const res = await fetch("./assets/menu.json");
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    state.dishes = (data.dishes || []).map(d => normalizeDish(d.id, d)).sort((a, b) => a.name.localeCompare(b.name));
    state.cuisines = Array.isArray(data.cuisines) ? data.cuisines : [];
    if (state.menuOpen) renderMenuCards();
    if (state.view === "checkout") renderCheckout();
  } catch { /* non-fatal */ }
}

async function warmChatSession() {
  if (!state.user || state.sessionId) return;
  try {
    const res = await callAPI("/api/chat/session", {}, "POST");
    if (res?.sessionId) {
      state.sessionId = res.sessionId;
      sessionStorage.setItem(SESSION_KEY, res.sessionId);
    }
  } catch { /* non-fatal */ }
}

function bindFirebase() {
  if (!isConfigured) {
    loadFallbackMenu();
    return;
  }

  onAuthStateChanged(auth, user => {
    const prevUid = state.user?.uid;
    state.user = user;
    if (!user || (prevUid && prevUid !== user.uid)) {
      state.sessionId = null;
      sessionStorage.removeItem(SESSION_KEY);
    }
    updateHeader();
    if (state.menuOpen) renderMenuCards();
    renderChat();
    if (state.cartOff) { state.cartOff(); state.cartOff = null; }
    if (user) {
      warmChatSession();
      state.cartOff = onSnapshot(
        collection(db, "users", user.uid, "cartItems"),
        snap => {
          if (!state.tray.length && snap.docs.length) {
            diffAndApplyTray(snap.docs.map(d => ({ dish_id: d.data().dishId, quantity: d.data().quantity })));
          }
        }
      );
    }
  });

  onSnapshot(
    collection(db, DISHES_COLLECTION),
    snap => {
      state.dishes = snap.docs.map(d => normalizeDish(d.id, d.data())).sort((a, b) => a.name.localeCompare(b.name));
      if (state.menuOpen) renderMenuCards();
      if (state.view === "checkout") renderCheckout();
      renderChat();
    },
    err => toast("Menu sync error: " + err.message)
  );

  onSnapshot(collection(db, CUISINES_COLLECTION), snap => {
    state.cuisines = snap.docs.map(d => ({ id: d.id, ...d.data() }));
  });
}

// ======================================================
// EVENT BINDINGS
// ======================================================

function bindUI() {
  $("themeBtn").addEventListener("click", () => {
    const curr = document.documentElement.getAttribute("data-theme");
    setTheme(curr === "dark" ? "light" : "dark");
  });

  $("menuBtn").addEventListener("click", () => setMenuOpen(!state.menuOpen));
  $("closeMenuBtn").addEventListener("click", () => setMenuOpen(false));
  $("menuModal").addEventListener("click", e => {
    if (e.target.id === "menuModal") setMenuOpen(false);
  });

  $("checkoutBtn").addEventListener("click", () => switchView(state.view === "checkout" ? "chat" : "checkout"));
  $("backToChatBtn").addEventListener("click", () => switchView("chat"));
  $("editOrderInChatBtn").addEventListener("click", () => switchView("chat"));

  $("ordersBtn").addEventListener("click", () => {
    $("ordersModal").classList.remove("hidden");
    loadOrders();
  });
  $("refreshOrdersBtn").addEventListener("click", loadOrders);
  $("closeOrdersBtn").addEventListener("click", () => $("ordersModal").classList.add("hidden"));
  $("ordersModal").addEventListener("click", e => {
    if (e.target.id === "ordersModal") $("ordersModal").classList.add("hidden");
  });

  $("pureVegBtn").addEventListener("click", () => {
    state.pureVegOnly = !state.pureVegOnly;
    renderMenuCards();
  });
  $("cuisinesBtn").addEventListener("click", e => {
    e.stopPropagation();
    $("cuisinesDropdown").classList.toggle("hidden");
  });
  $("cuisinesDropdown").addEventListener("click", e => {
    const btn = e.target.closest("[data-cuisine-opt]");
    if (!btn) return;
    e.stopPropagation();
    state.cuisineFilter = btn.dataset.cuisineOpt;
    $("cuisinesDropdown").classList.add("hidden");
    renderMenuCards();
  });
  document.addEventListener("click", () => $("cuisinesDropdown").classList.add("hidden"));
  $("menuSearch").addEventListener("input", e => {
    state.menuQuery = e.target.value;
    renderMenuCards();
  });

  $("menuCardsContainer").addEventListener("click", e => {
    const addBtn = e.target.closest("[data-menu-add]");
    if (addBtn) {
      if (adjustTrayDish(addBtn.dataset.menuAdd, 1, true)) {
        setMenuOpen(false);
        switchView("chat");
        toast(`Added ${findDish(addBtn.dataset.menuAdd)?.name || "dish"}`);
      }
      return;
    }
    const infoEl = e.target.closest("[data-dish-info]");
    if (infoEl) openDishModal(infoEl.dataset.dishInfo);
  });

  $("chatStream").addEventListener("click", e => {
    const addBtn = e.target.closest("[data-rec-add]");
    if (addBtn) {
      adjustTrayDish(addBtn.dataset.recAdd, 1, true);
      return;
    }
    const infoBtn = e.target.closest("[data-rec-info]");
    if (infoBtn) openDishModal(infoBtn.dataset.recInfo);
  });

  $("closeDishBtn").addEventListener("click", () => $("dishModal").classList.add("hidden"));
  $("dishModal").addEventListener("click", e => {
    if (e.target.id === "dishModal") $("dishModal").classList.add("hidden");
  });
  $("dishModalBody").addEventListener("click", e => {
    if (e.target.id === "modalAddDishBtn") {
      if (adjustTrayDish(e.target.dataset.dish, 1, true)) {
        $("dishModal").classList.add("hidden");
        setMenuOpen(false);
        switchView("chat");
      }
    } else if (e.target.id === "modalAskAiBtn") {
      $("dishModal").classList.add("hidden");
      setMenuOpen(false);
      switchView("chat");
      sendChat(`Tell me about ${e.target.dataset.dish} (ingredients, allergens, calories)`);
    }
  });

  $("checkoutItemsList").addEventListener("click", e => {
    const btn = e.target.closest("[data-qty-id]");
    if (!btn) return;
    adjustTrayDish(btn.dataset.qtyId, Number(btn.dataset.qtyDelta), false);
  });

  $("autofillSentenceBtn").addEventListener("click", () => {
    const found = parseShippingMessage($("sentenceAddressInput").value);
    const updated = applyParsedShipping(found);
    if (!updated.length) toast("Include address details, 10-digit mobile, or 6-digit PIN.");
  });
  $("payRazorpayBtn").addEventListener("click", payWithRazorpay);

  $("closeReceiptBtn").addEventListener("click", () => $("receiptModal").classList.add("hidden"));
  $("doneReceiptBtn").addEventListener("click", () => $("receiptModal").classList.add("hidden"));
  $("receiptModal").addEventListener("click", e => {
    if (e.target.id === "receiptModal") $("receiptModal").classList.add("hidden");
  });

  $("authBtn").addEventListener("click", () => openAuth(false));
  $("closeAuthBtn").addEventListener("click", () => $("authModal").classList.add("hidden"));
  $("authModal").addEventListener("click", e => {
    if (e.target.id === "authModal") $("authModal").classList.add("hidden");
  });
  $("authSwitchBtn").addEventListener("click", () => openAuth(!state.authSignup));

  $("emailAuthForm").addEventListener("submit", async e => {
    e.preventDefault();
    if (!isConfigured || !auth) {
      $("authErrorMsg").textContent = "Add Firebase Web Config (apiKey & appId) in public/js/config.js first.";
      $("authErrorMsg").classList.remove("hidden");
      return;
    }
    try {
      if (state.authSignup) {
        await createUserWithEmailAndPassword(auth, $("authEmailInput").value.trim(), $("authPasswordInput").value);
      } else {
        await signInWithEmailAndPassword(auth, $("authEmailInput").value.trim(), $("authPasswordInput").value);
      }
      $("authModal").classList.add("hidden");
      toast("Signed in to DARBAR.");
    } catch (err) {
      $("authErrorMsg").textContent = err.message;
      $("authErrorMsg").classList.remove("hidden");
    }
  });

  $("googleSignInBtn").addEventListener("click", async () => {
    if (!isConfigured || !auth) {
      $("authErrorMsg").textContent = "Add Firebase Web Config (apiKey & appId) in public/js/config.js first.";
      $("authErrorMsg").classList.remove("hidden");
      return;
    }
    try {
      await signInWithPopup(auth, new GoogleAuthProvider());
      $("authModal").classList.add("hidden");
      toast("Signed in with Google.");
    } catch (err) {
      $("authErrorMsg").textContent = err.message;
      $("authErrorMsg").classList.remove("hidden");
    }
  });

  $("signOutBtn").addEventListener("click", async () => {
    if (auth) await signOut(auth).catch(err => toast(err.message));
    $("authModal").classList.add("hidden");
    toast("Signed out.");
  });

  document.querySelectorAll("[data-prompt]").forEach(btn => {
    btn.addEventListener("click", () => sendChat(btn.dataset.prompt));
  });

  $("chatForm").addEventListener("submit", e => {
    e.preventDefault();
    const val = $("chatInput").value.trim();
    if (!val) return;
    $("chatInput").value = "";
    sendChat(val);
  });

  document.addEventListener("keydown", e => {
    if (e.key === "Escape") {
      ["menuModal", "ordersModal", "dishModal", "authModal", "receiptModal"].forEach(id => $(id).classList.add("hidden"));
      state.menuOpen = false;
    }
  });
}

bootTheme();
bindUI();
bindFirebase();
updateHeader();
renderChat();
