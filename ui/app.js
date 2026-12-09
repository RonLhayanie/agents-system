// Agents UI for desktop and phone. Talks to the local server over HTTP; engine events arrive over
// Server-Sent Events. Inside the desktop window, window.pywebview.api adds desktop-only actions.

(function () {
  "use strict";

  const LABELS = {
    manager: "מנהל",
    assistant: "תשובה ישירה",
    strategist: "אסטרטג",
    critic: "מבקר",
    researcher: "חוקר",
    builder: "בונה",
    qa: "בודק QA",
  };
  const COLORS = {
    manager: "#a78bfa",
    assistant: "#a78bfa",
    strategist: "#5b9dff",
    critic: "#f26d6d",
    researcher: "#3ecf8e",
    builder: "#f5a524",
    qa: "#f472b6",
  };
  const color = (name) => COLORS[name] || "#8b93a3";

  const ROLES = {
    "routing": "ניתוב",
    "direct answer": "תשובה ישירה",
    "direct": "שיחה ישירה",
    "lead": "טיוטה",
    "lead revision": "תשובה עם הקלט",
    "review": "ביקורת",
    "final after review": "תיקון אחרי ביקורת",
    "recon": "סיור באפליקציה",
    "scenarios": "כתיבת תרחישים",
    "execute": "הרצת תרחישים",
  };

  const el = (id) => document.getElementById(id);
  const messages = el("messages");
  const input = el("input");
  const sendButton = el("send");
  const targetSelect = el("target");
  const modelSelect = el("model");
  const stepsList = el("steps");
  const status = el("status");
  const statusText = el("status-text");
  const statusTimer = el("status-timer");
  const map = el("map");
  const emptyState = el("empty");

  let ready = false;
  let busy = false;
  let claudeUsageUrl = "";
  let events = null;
  let eventsBroken = false;
  let timerHandle = null;
  let startedAt = 0;
  let mapNodes = {};
  let mapEdges = {};
  let currentLead = null;
  const liveSteps = {};

  const desktop = () => (window.pywebview && window.pywebview.api) || null;

  async function call(method, path, body) {
    const options = { method: method, credentials: "same-origin", headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    if (response.status === 401 && path !== "/api/login") {
      showLogin();
      throw new Error("login required");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok && path !== "/api/login") throw new Error(data.error || ("HTTP " + response.status));
    data.__status = response.status;
    return data;
  }

  function openExternal(url) {
    if (!/^https?:\/\//.test(url)) return;
    const d = desktop();
    if (d) d.open_url(url);
    else window.open(url, "_blank", "noopener");
  }

  const label = (name) => LABELS[name] || name;
  const roleLabel = (role) => {
    if (role && role.startsWith("consulted by ")) return "התייעצות עבור " + label(role.slice(13));
    return ROLES[role] || role;
  };

  // ---------- map ----------

  function buildMap(agents) {
    const NS = "http://www.w3.org/2000/svg";
    map.innerHTML = "";
    mapNodes = {};
    mapEdges = {};
    const cx = 180, cy = 150, r = 112;
    const positions = { manager: { x: cx, y: cy } };
    agents.forEach((name, i) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * i) / agents.length;
      positions[name] = { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) };
    });

    const edgeLayer = document.createElementNS(NS, "g");
    const nodeLayer = document.createElementNS(NS, "g");
    map.appendChild(edgeLayer);
    map.appendChild(nodeLayer);

    function addEdge(a, b, dim) {
      const line = document.createElementNS(NS, "line");
      line.setAttribute("x1", positions[a].x); line.setAttribute("y1", positions[a].y);
      line.setAttribute("x2", positions[b].x); line.setAttribute("y2", positions[b].y);
      line.setAttribute("class", "edge");
      if (dim) line.style.opacity = "0.25";
      edgeLayer.appendChild(line);
      mapEdges[[a, b].sort().join("|")] = line;
    }
    agents.forEach((name) => addEdge("manager", name, false));
    for (let i = 0; i < agents.length; i++) {
      for (let j = i + 1; j < agents.length; j++) addEdge(agents[i], agents[j], true);
    }

    Object.entries(positions).forEach(([name, p]) => {
      const g = document.createElementNS(NS, "g");
      g.setAttribute("class", "node");
      g.setAttribute("data-agent", name);
      g.style.setProperty("--agent-color", color(name));
      const circle = document.createElementNS(NS, "circle");
      circle.setAttribute("cx", p.x); circle.setAttribute("cy", p.y);
      circle.setAttribute("r", name === "manager" ? 34 : 30);
      const title = document.createElementNS(NS, "text");
      title.setAttribute("x", p.x); title.setAttribute("y", p.y + 4);
      title.textContent = label(name);
      const sub = document.createElementNS(NS, "text");
      sub.setAttribute("class", "sub");
      sub.setAttribute("x", p.x); sub.setAttribute("y", p.y + (name === "manager" ? 54 : 50));
      sub.textContent = "";
      g.appendChild(circle); g.appendChild(title); g.appendChild(sub);
      nodeLayer.appendChild(g);
      mapNodes[name] = { group: g, sub: sub };
    });
  }

  function resetMap() {
    Object.values(mapNodes).forEach((n) => { n.group.setAttribute("class", "node"); n.sub.textContent = ""; });
    Object.entries(mapEdges).forEach(([key, e]) => {
      e.classList.remove("active", "used");
      e.style.opacity = key.includes("manager") ? "1" : "0.25";
    });
    currentLead = null;
  }

  function edge(a, b) { return mapEdges[[a, b].sort().join("|")]; }

  function updateMap(step) {
    const nodeName = step.agent === "assistant" ? "manager" : step.agent;
    const node = mapNodes[nodeName];
    if (!node) return;

    let link = null;
    if (step.role === "lead" || step.role === "direct") currentLead = step.agent;
    if (step.role && step.role.startsWith("consulted by ")) link = edge(step.role.slice(13), step.agent);
    else if (step.role === "review" && currentLead) link = edge(currentLead, "critic");
    else if (nodeName !== "manager") link = edge("manager", nodeName);

    if (step.phase === "start") {
      node.group.setAttribute("class", "node working");
      node.sub.textContent = "...";
      if (link) { link.classList.add("active"); link.style.opacity = "1"; }
    } else {
      node.group.setAttribute("class", "node " + (step.ok ? "done" : "failed"));
      node.sub.textContent = (step.model || "-") + " · " + step.duration + "s";
      if (link) { link.classList.remove("active"); link.classList.add("used"); }
    }
  }

  // ---------- step log ----------

  function stepKey(step) { return step.agent + "|" + step.role; }

  function updateSteps(step) {
    const key = stepKey(step);
    let li = liveSteps[key];
    if (step.phase === "start" || !li) {
      li = document.createElement("li");
      stepsList.appendChild(li);
      liveSteps[key] = li;
    }
    li.className = step.phase === "start" ? "working" : (step.ok ? "" : "failed");
    li.innerHTML = "";
    const what = document.createElement("span");
    what.className = "what";
    what.style.setProperty("--agent-color", color(step.agent));
    what.textContent = label(step.agent) + " · " + roleLabel(step.role);
    const time = document.createElement("span");
    time.className = "time";
    time.textContent = step.phase === "start" ? "" : step.duration + "s";
    li.appendChild(what); li.appendChild(time);
    if (step.model) {
      const model = document.createElement("span");
      model.className = "model";
      model.textContent = step.model;
      li.appendChild(model);
    }
    if (step.note) {
      const why = document.createElement("span");
      why.className = "why";
      why.textContent = step.note;
      li.appendChild(why);
    }
    stepsList.parentElement.scrollTop = stepsList.parentElement.scrollHeight;
    if (step.phase === "start") statusText.textContent = label(step.agent) + " · " + roleLabel(step.role);
  }

  // ---------- messages ----------

  function copyText(text, button) {
    const done = () => {
      button.textContent = "הועתק";
      button.classList.add("done");
      setTimeout(() => { button.textContent = "העתק"; button.classList.remove("done"); }, 1500);
    };
    const fallback = () => {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); done(); } catch (e) { /* nothing else to try */ }
      area.remove();
    };
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, fallback);
    } else {
      fallback();
    }
  }

  function addMessage(kind, who, html, notes, rawText, agentName) {
    const empty = el("empty");
    if (empty) empty.remove();
    const wrap = document.createElement("div");
    wrap.className = "msg " + kind;
    if (agentName) wrap.style.setProperty("--agent-color", color(agentName));
    const whoLine = document.createElement("div");
    whoLine.className = "who";
    const whoName = document.createElement("span");
    whoName.textContent = who;
    whoLine.appendChild(whoName);
    if (rawText) {
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "copy";
      copy.textContent = "העתק";
      copy.addEventListener("click", () => copyText(rawText, copy));
      whoLine.appendChild(copy);
    }
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubble.setAttribute("dir", "auto");
    bubble.innerHTML = html;
    wrap.appendChild(whoLine);
    wrap.appendChild(bubble);
    if (notes && notes.length) {
      const box = document.createElement("div");
      box.className = "notes";
      notes.forEach(([cls, text]) => {
        const n = document.createElement("span");
        n.className = "note " + cls;
        n.textContent = text;
        box.appendChild(n);
      });
      wrap.appendChild(box);
    }
    messages.appendChild(wrap);
    messages.scrollTop = messages.scrollHeight;
    return wrap;
  }

  // ---------- live draft ----------

  let draftBox = null;

  function showDraft(agent, text) {
    if (!text) return;
    if (!draftBox) {
      draftBox = addMessage("agent draft", label(agent) + " · כותב...", "", null, null, agent);
    }
    draftBox.querySelector(".who span").textContent = label(agent) + " · כותב...";
    const nearBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 80;
    draftBox.querySelector(".bubble").innerHTML = Markdown.render(text);
    if (nearBottom) messages.scrollTop = messages.scrollHeight;
  }

  function markDraft(note) {
    if (draftBox) draftBox.querySelector(".who span").textContent = note;
  }

  function clearDraft() {
    if (draftBox) { draftBox.remove(); draftBox = null; }
  }

  function setBusy(value) {
    busy = value;
    sendButton.disabled = value;
    targetSelect.disabled = value;
    modelSelect.disabled = value;
    status.classList.toggle("hidden", !value);
    clearInterval(timerHandle);
    if (value) {
      startedAt = Date.now();
      statusText.textContent = "עובד";
      statusTimer.textContent = "0s";
      timerHandle = setInterval(() => {
        statusTimer.textContent = Math.round((Date.now() - startedAt) / 1000) + "s";
      }, 1000);
    }
  }

  // ---------- events from Python ----------

  window.onEngineEvent = function (name, payload) {
    if (name === "turn_started") {
      setBusy(true);
      resetMap();
      stepsList.innerHTML = "";
      Object.keys(liveSteps).forEach((k) => delete liveSteps[k]);
    } else if (name === "user_message") {
      addUserMessage(payload);
    } else if (name === "draft") {
      showDraft(payload.agent, payload.text);
    } else if (name === "step") {
      updateMap(payload);
      updateSteps(payload);
      if (payload.phase === "start" && payload.role === "review") markDraft("טיוטה · המבקר בודק");
      if (payload.phase === "start" && payload.role && payload.role.startsWith("consulted by ")) markDraft("טיוטה · מתייעץ עם " + label(payload.agent));
    } else if (name === "answer") {
      clearDraft();
      addAnswer(payload);
    } else if (name === "error") {
      clearDraft();
      addMessage("error", "שגיאה", Markdown.escapeHtml(payload.message));
    } else if (name === "lesson_saved") {
      addLesson(payload);
    } else if (name === "turn_finished") {
      clearDraft();
      setBusy(false);
      if (!isPhone()) input.focus();
    }
  };

  function addUserMessage(m) {
    const who = m.target && m.target !== "manager" ? "אתה → " + label(m.target) : "אתה";
    addMessage("user", who, Markdown.escapeHtml(m.text), null, m.text);
  }

  function addAnswer(payload) {
    const notes = [];
    (payload.saved_ideas || []).forEach((n) => notes.push(["idea", "רעיון נשמר: " + n]));
    (payload.decisions || []).forEach((d) => notes.push(["decision", "החלטה: " + d]));
    (payload.lessons || []).forEach((l) => notes.push(["lesson", "לקח: " + l]));
    if (payload.warning) notes.push(["", payload.warning]);
    addMessage("agent", label(payload.speaker) + " · " + (payload.model || ""), Markdown.render(payload.text), notes, payload.text, payload.speaker);
  }

  function addLesson(payload) {
    addMessage("agent", label(payload.agent), "", [["lesson", "לקח נשמר: " + payload.lesson]]);
  }

  function renderHistory(list) {
    messages.innerHTML = "";
    draftBox = null;
    if (!list.length) {
      messages.appendChild(emptyState);
      return;
    }
    list.forEach((m) => {
      if (m.kind === "user") addUserMessage(m);
      else if (m.kind === "answer") addAnswer(m);
      else if (m.kind === "error") addMessage("error", "שגיאה", Markdown.escapeHtml(m.message));
      else if (m.kind === "lesson") addLesson(m);
    });
  }

  const isPhone = () => window.matchMedia("(max-width: 760px)").matches;

  // ---------- sending ----------

  async function send() {
    const text = input.value.trim();
    if (!text || busy || !ready) return;
    input.value = "";
    let result;
    try {
      result = await call("POST", "/api/send", { text: text, target: targetSelect.value, model: modelSelect.value });
    } catch (e) {
      input.value = text;
      if (e.message !== "login required") addMessage("error", "שגיאה", Markdown.escapeHtml("ההודעה לא נשלחה: " + e.message));
      return;
    }
    if (!result.accepted && result.reason === "busy") {
      input.value = text;
      addMessage("error", "שגיאה", "המערכת עדיין עובדת על ההודעה הקודמת.");
    } else if (!result.accepted && result.reason !== "empty") {
      addMessage("error", "שגיאה", Markdown.escapeHtml(result.reason || "ההודעה לא נשלחה"));
    }
  }

  el("composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !isPhone()) { e.preventDefault(); send(); }
  });
  el("open-memory").addEventListener("click", () => { const d = desktop(); if (d) d.open_memory(); });
  messages.addEventListener("click", (e) => {
    const link = e.target.closest("a[data-external]");
    if (link) { e.preventDefault(); openExternal(link.getAttribute("href")); }
  });

  // ---------- text size ----------

  const ZOOM_KEY = "agents.chatSize";
  const ZOOM_MIN = 12, ZOOM_MAX = 24, ZOOM_DEFAULT = 15;

  function readZoom() {
    try { return Number(localStorage.getItem(ZOOM_KEY)) || ZOOM_DEFAULT; } catch (e) { return ZOOM_DEFAULT; }
  }
  function setZoom(size) {
    const clamped = Math.max(ZOOM_MIN, Math.min(ZOOM_MAX, size));
    document.documentElement.style.setProperty("--chat-size", clamped + "px");
    try { localStorage.setItem(ZOOM_KEY, String(clamped)); } catch (e) { /* storage unavailable: size lasts this session */ }
    return clamped;
  }
  let chatSize = setZoom(readZoom());

  el("zoom-in").addEventListener("click", () => { chatSize = setZoom(chatSize + 1); });
  el("zoom-out").addEventListener("click", () => { chatSize = setZoom(chatSize - 1); });
  document.addEventListener("keydown", (e) => {
    if (!e.ctrlKey) return;
    if (e.key === "=" || e.key === "+") { e.preventDefault(); chatSize = setZoom(chatSize + 1); }
    else if (e.key === "-") { e.preventDefault(); chatSize = setZoom(chatSize - 1); }
    else if (e.key === "0") { e.preventDefault(); chatSize = setZoom(ZOOM_DEFAULT); }
  });
  document.addEventListener("wheel", (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    chatSize = setZoom(chatSize + (e.deltaY < 0 ? 1 : -1));
  }, { passive: false });

  // ---------- quota ----------

  const quotaPanel = el("quota-panel");
  const MODEL_NAMES = {
    "claude-opus": "Opus", "claude-sonnet": "Sonnet", "claude-haiku": "Haiku",
    "claude-opus-via-agy": "Opus דרך Google", "claude-sonnet-via-agy": "Sonnet דרך Google",
    "gemini-deep": "Gemini Carbon", "gemini-pro": "Gemini Neon", "gemini-fast": "Gemini Hydrogen",
  };

  function usageTable(windows) {
    const models = Array.from(new Set(Object.keys(windows["7d"] || {}).concat(Object.keys(windows["5h"] || {}))));
    if (!models.length) return '<p class="muted">המערכת עוד לא השתמשה במודלים.</p>';
    const cell = (w, m, key) => ((windows[w] || {})[m] || {})[key] || 0;
    const rows = models.sort().map((m) =>
      "<tr><td>" + Markdown.escapeHtml(MODEL_NAMES[m] || m) + "</td>" +
      '<td class="num">' + cell("5h", m, "calls") + "</td>" +
      '<td class="num">' + cell("7d", m, "calls") + "</td>" +
      '<td class="num">' + Math.round(cell("7d", m, "seconds") / 60) + "m</td></tr>").join("");
    return '<table class="usage-table"><thead><tr><th>מודל</th><th>קריאות ב-5 שעות</th><th>קריאות בשבוע</th><th>זמן בשבוע</th></tr></thead><tbody>' +
      rows + "</tbody></table>";
  }

  async function loadQuota() {
    el("quota-agy").textContent = "טוען...";
    el("quota-local").innerHTML = "";
    let data;
    try { data = await call("GET", "/api/quota"); } catch (e) { el("quota-agy").textContent = "שגיאה: " + e.message; return; }
    el("quota-local").innerHTML = usageTable(data.local.windows);
    const hit = data.local.last_quota_hit;
    const alert = el("quota-alert");
    if (hit) {
      alert.textContent = "פגיעה אחרונה במכסה: " + hit.time.replace("T", " ") + " (" + (MODEL_NAMES[hit.model] || hit.model) + ")";
      alert.classList.remove("hidden");
    } else {
      alert.classList.add("hidden");
    }
    const agy = data.antigravity;
    el("quota-agy").textContent = agy.text + (agy.hint ? "\n\n" + agy.hint : "");
    el("quota-time").textContent = "נבדק: " + data.checked_at.replace("T", " ");
  }

  el("open-quota").addEventListener("click", () => {
    if (!ready) return;
    quotaPanel.classList.remove("hidden");
    loadQuota();
  });
  el("quota-refresh").addEventListener("click", () => ready && loadQuota());
  el("quota-close").addEventListener("click", () => quotaPanel.classList.add("hidden"));
  quotaPanel.addEventListener("click", (e) => { if (e.target === quotaPanel) quotaPanel.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") quotaPanel.classList.add("hidden"); });
  el("claude-usage").addEventListener("click", () => {
    const d = desktop();
    if (d) d.open_claude_usage();
    else if (claudeUsageUrl) window.open(claudeUsageUrl, "_blank", "noopener");
  });

  // ---------- startup ----------

  function fillSelect(select, values, labelFn) {
    select.innerHTML = "";
    values.forEach((v) => {
      const option = document.createElement("option");
      option.value = v;
      option.textContent = labelFn(v);
      select.appendChild(option);
    });
  }

  // ---------- side panel on phone ----------

  const side = el("side");
  el("toggle-side").addEventListener("click", () => side.classList.toggle("open"));
  el("close-side").addEventListener("click", () => side.classList.remove("open"));
  el("toggle-more").addEventListener("click", () => {
    const open = document.querySelector(".topbar").classList.toggle("more-open");
    el("toggle-more").setAttribute("aria-expanded", String(open));
  });

  // ---------- login ----------

  const loginPanel = el("login-panel");
  const loginError = el("login-error");

  function showLogin() {
    ready = false;
    if (events) { events.close(); events = null; }
    loginPanel.classList.remove("hidden");
    el("password").focus();
  }

  el("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    loginError.textContent = "";
    const result = await call("POST", "/api/login", { password: el("password").value }).catch((err) => ({ error: err.message }));
    if (result.ok) {
      el("password").value = "";
      loginPanel.classList.add("hidden");
      init();
    } else {
      const messagesByStatus = { 401: "סיסמה שגויה", 429: "יותר מדי ניסיונות, חכה 10 דקות", 503: "עוד לא הוגדרה סיסמה במחשב" };
      loginError.textContent = messagesByStatus[result.__status] || result.error || "הכניסה נכשלה";
    }
  });

  // ---------- startup ----------

  function connectEvents() {
    if (events) events.close();
    events = new EventSource("/api/events");
    events.onmessage = (e) => {
      try {
        const message = JSON.parse(e.data);
        window.onEngineEvent(message.name, message.payload);
      } catch (err) { /* ignore a malformed event */ }
    };
    events.onerror = () => {
      eventsBroken = true;
      el("offline").classList.remove("hidden");
    };
    events.onopen = () => {
      el("offline").classList.add("hidden");
      if (eventsBroken) { eventsBroken = false; resync(); }
    };
  }

  async function resync() {
    try {
      const [state, history] = await Promise.all([call("GET", "/api/state"), call("GET", "/api/history")]);
      renderHistory(history.messages || []);
      setBusy(Boolean(state.busy));
    } catch (e) { /* the next reconnect tries again */ }
  }

  async function init() {
    let state, history;
    try {
      [state, history] = await Promise.all([call("GET", "/api/state"), call("GET", "/api/history")]);
    } catch (e) {
      return;
    }
    fillSelect(targetSelect, state.targets, (v) => label(v));
    fillSelect(modelSelect, state.models, (v) => (v === "auto" ? "אוטומטי" : v));
    buildMap(state.agents);
    claudeUsageUrl = state.claude_usage_url || "";
    renderHistory(history.messages || []);
    setBusy(Boolean(state.busy));
    connectEvents();
    ready = true;
    window.__ready = true;
  }

  function markDesktop() { document.body.classList.toggle("desktop", Boolean(desktop())); }
  window.addEventListener("pywebviewready", markDesktop);
  markDesktop();

  window.__test = {
    render: (s) => Markdown.render(s),
    nodes: () => Object.keys(mapNodes),
    targets: () => Array.from(targetSelect.options).map((o) => o.value),
    zoom: () => chatSize,
  };

  init();
})();
