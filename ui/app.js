// Agents UI for desktop and phone. Talks to the local server over HTTP; engine events arrive over
// Server-Sent Events. Inside the desktop window, window.pywebview.api adds desktop-only actions.

(function () {
  "use strict";

  const LABELS = {
    manager: "מנהל",
    assistant: "מנהל",
    strategist: "יועץ עסקי",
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
  const ICONS = {
    manager: "M12 3v3M12 18v3M3 12h3M18 12h3M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
    strategist: "M4 18l5-6 4 3 7-8M15 7h5v5",
    critic: "M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14ZM16 16l4 4",
    researcher: "M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18ZM3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18",
    builder: "M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14",
    qa: "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3ZM9 12l2 2 4-4",
  };
  ICONS.assistant = ICONS.manager;

  const ABOUT = {
    manager: "מקבל כל הודעה ומעביר לסוכן הנכון",
    strategist: "תמחור, אסטרטגיה והחלטות עסקיות",
    critic: "בודק טיוטות ומוצא חורים לפני שהן מגיעות אליך",
    researcher: "מחפש ברשת ומביא מידע עדכני עם מקורות",
    builder: "כותב קוד בפרויקטים, פותח PR ומחכה לאישור שלך",
    qa: "מריץ בדיקות על האפליקציה ומחזיר דוח באגים",
  };
  const STARTERS = {
    strategist: ["כמה לגבות על אתר תדמית לעסק קטן?", "מה הכי כדאי לי לעשות השבוע?"],
    critic: ["תתקוף את הרעיון העסקי שלי", "מה החור הכי גדול בתוכנית?"],
    researcher: ["מי המתחרים של מערכת סוכנים לעסקים בישראל?", "כמה עולה בוט AI לעסק קטן בישראל?"],
    builder: ["מה הדבר הכי שבור בקוד עכשיו?", "איך היית בונה את הפיצ'ר הבא?"],
    qa: ["תריץ בדיקת QA על האפליקציה", "מה הבאג הכי חמור שמצאת?"],
  };

  const ROLES = {
    "routing": "ניתוב",
    "direct answer": "תשובה ישירה",
    "direct": "שיחה ישירה",
    "triage": "מבין מה ביקשת",
    "lead": "כותב טיוטה",
    "lead revision": "משלב את הקלט",
    "review": "ביקורת",
    "final after review": "מתקן אחרי ביקורת",
    "recon": "סיור באפליקציה",
    "scenarios": "כתיבת תרחישים",
    "execute": "הרצת תרחישים",
    "prepare": "הכנת בראנץ'",
    "build": "כתיבת קוד",
    "check": "בדיקת השינויים",
    "push": "commit ו-push",
    "pr": "pull request",
    "preview": "preview ב-Vercel",
    "qa": "בדיקת QA",
  };

  const el = (id) => document.getElementById(id);
  const messages = el("messages");
  const input = el("input");
  const sendButton = el("send");
  const modelSelect = el("model");
  const stepsList = el("steps");
  const status = el("status");
  const statusText = el("status-text");
  const statusTimer = el("status-timer");
  let statusAvatar = el("status-avatar");
  const map = el("map");
  const emptyState = el("empty");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let ready = false;
  let busy = false;
  let claudeUsageUrl = "";
  let events = null;
  let eventsBroken = false;
  let pendingJobs = new Set();
  let thread = "general";
  let target = "manager";
  const TARGET_KEY = "agents.target";
  const agentUnread = new Set();
  let projectsById = {};
  const unread = new Set();
  const THREAD_KEY = "agents.thread";
  const THREAD_EVENTS = new Set(["user_message", "answer", "error", "decision", "lesson_saved"]);
  let timerHandle = null;
  let startedAt = 0;
  let currentLead = null;
  const liveSteps = {};

  const label = (name) => LABELS[name] || name;
  const color = (name) => COLORS[name] || "#8f99b7";
  const roleLabel = (role) => {
    if (role && role.startsWith("consulted by ")) return "עונה ל" + label(role.slice(13));
    return ROLES[role] || role;
  };
  const desktop = () => (window.pywebview && window.pywebview.api) || null;
  const isPhone = () => window.matchMedia("(max-width: 760px)").matches;

  // ---------- server ----------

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

  // ---------- avatars ----------

  function avatar(name, size) {
    const span = document.createElement("span");
    span.className = "avatar" + (size === "small" ? " small" : "");
    span.style.setProperty("--agent-color", color(name));
    const path = ICONS[name];
    if (path) span.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg>';
    return span;
  }

  // ---------- team constellation ----------

  const NS = "http://www.w3.org/2000/svg";
  let nodes = {};
  let positions = {};
  let edges = {};

  function svg(tag, attrs, parent) {
    const node = document.createElementNS(NS, tag);
    Object.entries(attrs || {}).forEach(([k, v]) => node.setAttribute(k, v));
    if (parent) parent.appendChild(node);
    return node;
  }

  function buildMap(agents) {
    map.innerHTML = "";
    nodes = {};
    edges = {};
    const cx = 190, cy = 158, r = 122;
    positions = { manager: { x: cx, y: cy } };
    agents.forEach((name, i) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * i) / agents.length;
      positions[name] = { x: cx + r * Math.cos(angle), y: cy + r * Math.sin(angle) };
    });

    const stars = svg("g", {}, map);
    let seed = 7;
    const rand = () => { seed = (seed * 9301 + 49297) % 233280; return seed / 233280; };
    for (let i = 0; i < 46; i++) {
      svg("circle", { class: "star", cx: (rand() * 380).toFixed(1), cy: (rand() * 330).toFixed(1),
        r: (0.4 + rand() * 0.9).toFixed(2), opacity: (0.15 + rand() * 0.35).toFixed(2) }, stars);
    }

    const edgeLayer = svg("g", {}, map);
    const all = ["manager"].concat(agents);
    for (let i = 0; i < all.length; i++) {
      for (let j = i + 1; j < all.length; j++) {
        const a = all[i], b = all[j];
        const line = svg("line", { class: "edge", x1: positions[a].x, y1: positions[a].y, x2: positions[b].x, y2: positions[b].y }, edgeLayer);
        if (a !== "manager") line.style.opacity = "0.18";
        edges[[a, b].sort().join("|")] = line;
      }
    }
    map.pulseLayer = svg("g", {}, map);

    all.forEach((name) => {
      const p = positions[name];
      const big = name === "manager";
      const g = svg("g", { class: "node", "data-agent": name, tabindex: "0", role: "button",
                           "aria-label": (big ? "המנהל, חזרה לשיחה עם הצוות" : "דבר עם " + label(name)) }, map);
      g.style.setProperty("--agent-color", color(name));
      const rr = big ? 27 : 23;
      svg("circle", { class: "halo", cx: p.x, cy: p.y, r: rr + 9 }, g);
      svg("circle", { class: "ring", cx: p.x, cy: p.y, r: rr }, g);
      svg("circle", { class: "ring r2", cx: p.x, cy: p.y, r: rr }, g);
      svg("circle", { class: "core", cx: p.x, cy: p.y, r: rr }, g);
      const s = big ? 1.15 : 0.95;
      const icon = svg("path", { class: "icon", d: ICONS[name] || "", transform: `translate(${p.x - 12 * s} ${p.y - 12 * s}) scale(${s})` }, g);
      icon.setAttribute("vector-effect", "non-scaling-stroke");
      const title = svg("text", { x: p.x, y: p.y + rr + 17 }, g);
      title.textContent = label(name);
      const sub = svg("text", { class: "sub", x: p.x, y: p.y + rr + 31 }, g);
      svg("circle", { class: "badge", cx: p.x + rr * 0.72, cy: p.y - rr * 0.72, r: 4.5 }, g);
      nodes[name] = { group: g, sub: sub, core: g.querySelector(".core") };
      bindNode(g, name);
    });
    markTalking();
  }

  // ---------- talking to one agent directly ----------

  const card = el("agent-card");
  let cardFor = null;
  let lastPointer = "mouse";
  let pointerAt = 0;

  function nodeRect(name) {
    const n = nodes[name];
    if (!n) return null;
    const r = n.core.getBoundingClientRect();
    return r.width ? r : null;
  }

  function showCard(name) {
    const rect = nodeRect(name);
    if (!rect) return;
    cardFor = name;
    const n = nodes[name];
    const working = n.group.classList.contains("working");
    const talking = name === target || (name === "manager" && target === "manager");
    const touch = lastPointer !== "mouse";
    card.style.setProperty("--agent-color", color(name));
    card.innerHTML = "";
    const head = document.createElement("div");
    head.className = "card-head";
    head.appendChild(avatar(name, "small"));
    const title = document.createElement("b");
    title.textContent = name === "manager" ? "המנהל" : label(name);
    head.appendChild(title);
    const about = document.createElement("p");
    about.textContent = ABOUT[name] || "";
    const state = document.createElement("div");
    state.className = "card-state" + (working ? " working" : "");
    state.textContent = working ? "עובד עכשיו" : (agentUnread.has(name) ? "יש תשובה חדשה" : "פנוי");
    const hint = document.createElement("div");
    hint.className = "card-hint";
    if (talking) hint.textContent = "אתה מדבר איתו עכשיו";
    else if (name === "manager") hint.textContent = touch ? "לחץ שוב כדי לחזור לצוות" : "לחץ כדי לחזור לשיחה עם הצוות";
    else hint.textContent = touch ? "לחץ שוב כדי לדבר איתו" : "לחץ כדי לדבר איתו ישירות";
    card.append(head, about, state, hint);
    card.classList.remove("hidden");
    const w = card.offsetWidth, h = card.offsetHeight;
    let left = rect.left + rect.width / 2 - w / 2;
    left = Math.max(8, Math.min(window.innerWidth - w - 8, left));
    let top = rect.top - h - 12;
    if (top < 8) top = rect.bottom + 12;
    card.style.left = left + "px";
    card.style.top = top + "px";
    card.classList.remove("show");
    void card.offsetWidth;
    card.classList.add("show");
  }

  function hideCard() {
    cardFor = null;
    card.classList.add("hidden");
    card.classList.remove("show");
  }

  function bindNode(g, name) {
    g.addEventListener("pointerdown", (e) => { lastPointer = e.pointerType || "mouse"; pointerAt = Date.now(); });
    g.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") { lastPointer = "mouse"; showCard(name); } });
    g.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hideCard(); });
    g.addEventListener("focus", () => { if (Date.now() - pointerAt > 600) { lastPointer = "mouse"; showCard(name); } });
    g.addEventListener("blur", () => { if (cardFor === name) hideCard(); });
    g.addEventListener("click", () => {
      if (lastPointer !== "mouse" && cardFor !== name) { showCard(name); return; }
      talkTo(name);
    });
    g.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); lastPointer = "mouse"; talkTo(name); }
    });
  }
  document.addEventListener("pointerdown", (e) => { if (cardFor && !e.target.closest("#map .node")) hideCard(); });
  el("side").addEventListener("scroll", hideCard, { passive: true });
  window.addEventListener("resize", hideCard);

  function markTalking() {
    map.style.setProperty("--talk-edge", color(target));
    Object.entries(nodes).forEach(([name, n]) => {
      if (name === target && target !== "manager") n.group.setAttribute("data-talking", "");
      else n.group.removeAttribute("data-talking");
      if (agentUnread.has(name)) n.group.setAttribute("data-unread", "");
      else n.group.removeAttribute("data-unread");
    });
    Object.entries(edges).forEach(([key, line]) => {
      line.classList.toggle("linked", target !== "manager" && key === ["manager", target].sort().join("|"));
    });
  }

  function updateTalkHeader() {
    const direct = target !== "manager";
    const chat = document.querySelector(".chat");
    chat.style.setProperty("--talk-color", direct ? color(target) : "#4f63d8");
    chat.classList.toggle("direct", direct);
    const old = el("talk-avatar");
    const fresh = Object.assign(avatar(direct ? target : "manager"), { id: "talk-avatar" });
    old.replaceWith(fresh);
    el("talk-name").textContent = direct ? label(target) : "הצוות";
    el("talk-role").textContent = direct ? "שיחה ישירה. " + (ABOUT[target] || "") : "המנהל מעביר כל הודעה לסוכן הנכון";
    el("talk-back").classList.toggle("hidden", !direct);
    input.placeholder = placeholderText();
    return fresh;
  }

  function placeholderText() {
    const p = projectsById[thread];
    const inName = p ? "ב" + (p.name.startsWith("ה") ? p.name.slice(1) : p.name) : "";
    if (target !== "manager") return "כתוב ל" + label(target) + "...";
    return p ? "מה לעשות " + inName + "?" : "כתוב לצוות...";
  }

  // An avatar that flies between two points on screen, along a slight arc.
  function fly(name, from, to, fadeAtEnd) {
    if (reduceMotion || !from || !to) return Promise.resolve();
    const ghost = avatar(name);
    ghost.classList.add("ghost");
    Object.assign(ghost.style, { left: to.left + "px", top: to.top + "px", width: to.width + "px", height: to.height + "px" });
    document.body.appendChild(ghost);
    const dx = from.left + from.width / 2 - (to.left + to.width / 2);
    const dy = from.top + from.height / 2 - (to.top + to.height / 2);
    const s = from.width / to.width;
    const lift = Math.min(60, Math.hypot(dx, dy) * 0.12);
    const anim = ghost.animate([
      { transform: `translate(${dx}px, ${dy}px) scale(${s})`, opacity: 0.85 },
      { transform: `translate(${dx * 0.42}px, ${dy * 0.42 - lift}px) scale(${(s + 1) / 2 * 1.12})`, opacity: 1, offset: 0.55 },
      { transform: "translate(0, 0) scale(1)", opacity: fadeAtEnd ? 0 : 1 },
    ], { duration: 560, easing: "cubic-bezier(.3,.7,.2,1)" });
    return anim.finished.catch(() => {}).then(() => ghost.remove());
  }

  function fade(node, frames, duration) {
    if (reduceMotion || !node.animate) return Promise.resolve();
    return node.animate(frames, { duration: duration, easing: "ease-out", fill: "both" }).finished.catch(() => {});
  }

  let switching = false;

  async function talkTo(name) {
    name = name === "assistant" ? "manager" : name;
    hideCard();
    if (switching) return;
    const leaving = target;
    if (name === leaving) {
      document.body.classList.remove("team-open");
      showPane("chat");
      return;
    }
    switching = true;
    const fromNode = name !== "manager" ? nodeRect(name) : null;
    const headerBefore = el("talk-avatar").getBoundingClientRect();
    const backTo = name === "manager" ? nodeRect(leaving) : null;
    document.body.classList.remove("team-open");
    showPane("chat");
    target = name;
    try { localStorage.setItem(TARGET_KEY, target); } catch (e) { /* not kept */ }
    agentUnread.delete(name);
    markTalking();

    const historyLoad = call("GET", "/api/history?thread=" + encodeURIComponent(thread) + "&target=" + encodeURIComponent(target))
      .catch(() => null);
    const out = fade(messages, [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateY(-6px)" }], 170);
    const landing = updateTalkHeader();
    const headerAfter = landing.getBoundingClientRect();
    let flight;
    if (fromNode) {
      landing.style.visibility = "hidden";
      flight = fly(name, fromNode, headerAfter, false).then(() => {
        landing.style.visibility = "";
        landing.classList.add("land");
      });
    } else {
      if (backTo && leaving !== "manager") fly(leaving, headerBefore, backTo, true);
      landing.classList.add("land");
      flight = Promise.resolve();
    }
    const [history] = await Promise.all([historyLoad, out]);
    if (history) renderHistory(history.messages || []);
    await fade(messages, [{ opacity: 0, transform: "translateY(10px)" }, { opacity: 1, transform: "none" }], 260);
    messages.getAnimations && messages.getAnimations().forEach((a) => a.cancel());
    await flight;
    switching = false;
    if (!isPhone()) input.focus();
  }
  el("talk-back").addEventListener("click", () => talkTo("manager"));

  function edge(a, b) { return edges[[a, b].sort().join("|")]; }

  function pulse(from, to) {
    if (reduceMotion || !positions[from] || !positions[to] || from === to) return;
    const a = positions[from], b = positions[to];
    const dots = [0, 1, 2].map((i) => {
      const c = svg("circle", { class: "pulse", r: 3.2 - i * 0.9, opacity: 1 - i * 0.3 }, map.pulseLayer);
      c.style.setProperty("--agent-color", color(from));
      return c;
    });
    const line = edge(from, to);
    if (line) { line.classList.add("used"); line.style.opacity = "1"; }
    const start = performance.now(), duration = 850;
    function frame(now) {
      const t = (now - start) / duration;
      dots.forEach((dot, i) => {
        const k = Math.min(1, Math.max(0, t - i * 0.06));
        const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
        dot.setAttribute("cx", a.x + (b.x - a.x) * e);
        dot.setAttribute("cy", a.y + (b.y - a.y) * e);
      });
      if (t < 1.15) requestAnimationFrame(frame);
      else dots.forEach((d) => d.remove());
    }
    requestAnimationFrame(frame);
  }

  function resetMap() {
    Object.values(nodes).forEach((n) => { n.group.setAttribute("class", "node"); n.sub.textContent = ""; });
    Object.entries(edges).forEach(([key, line]) => {
      line.classList.remove("used");
      line.style.opacity = key.includes("manager") ? "1" : "0.18";
    });
    currentLead = null;
  }

  function updateMap(step) {
    const name = step.agent === "assistant" ? "manager" : step.agent;
    const node = nodes[name];
    if (!node) return;
    const role = step.role || "";
    if (step.phase === "start") {
      node.group.setAttribute("class", "node working");
      node.sub.textContent = "";
      if (role.startsWith("consulted by ")) pulse(role.slice(13), name);
      else if (role === "review" && currentLead) pulse(currentLead, "critic");
      else if (role === "lead") { currentLead = name; pulse("manager", name); }
      else if (role === "direct" || role === "triage") currentLead = name;
      else if (name === "builder" && role === "prepare") { currentLead = "builder"; pulse("manager", "builder"); }
      else if (name === "qa" && currentLead === "builder") pulse("builder", "qa");
      else if (name === "qa" && role === "recon") pulse("manager", "qa");
    } else {
      node.group.setAttribute("class", "node" + (step.ok ? "" : " failed"));
      node.sub.textContent = (step.model || "") + (step.duration ? " · " + step.duration + "s" : "");
      if (role.startsWith("consulted by ")) pulse(name, role.slice(13));
    }
  }

  // ---------- step log ----------

  function updateSteps(step) {
    el("steps-empty").classList.add("hidden");
    const key = step.agent + "|" + step.role;
    let li = liveSteps[key];
    if (step.phase === "start" || !li) {
      li = document.createElement("li");
      stepsList.appendChild(li);
      liveSteps[key] = li;
    }
    li.className = step.phase === "start" ? "working" : (step.ok ? "" : "failed");
    li.style.setProperty("--agent-color", color(step.agent));
    li.innerHTML = "";
    const what = document.createElement("span");
    what.className = "what";
    what.textContent = label(step.agent) + ": " + roleLabel(step.role);
    const time = document.createElement("span");
    time.className = "time";
    time.textContent = step.phase === "start" ? "" : step.duration + "s";
    li.appendChild(what);
    li.appendChild(time);
    if (step.model) {
      const model = document.createElement("span");
      model.className = "model";
      model.textContent = step.model;
      li.appendChild(model);
    }
    if (step.note && step.phase !== "start") {
      const why = document.createElement("span");
      why.className = "why";
      why.textContent = step.note;
      li.appendChild(why);
    }
    if (step.phase === "start") setStatus(step.agent, label(step.agent) + ": " + roleLabel(step.role));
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
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback);
    else fallback();
  }

  function scrollDown(force) {
    const near = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 140;
    if (force || near) messages.scrollTop = messages.scrollHeight;
  }

  function addMessage(kind, who, html, notes, rawText, agentName, model) {
    const empty = el("empty");
    if (empty) empty.remove();
    const wrap = document.createElement("div");
    wrap.className = "msg " + kind;
    if (agentName) {
      wrap.style.setProperty("--agent-color", color(agentName));
      wrap.appendChild(avatar(agentName));
    }
    const whoLine = document.createElement("div");
    whoLine.className = "who";
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = who;
    whoLine.appendChild(name);
    if (model) {
      const m = document.createElement("span");
      m.className = "model";
      m.textContent = model;
      whoLine.appendChild(m);
    }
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
    scrollDown(kind === "user");
    return wrap;
  }

  function whisper(from, to, text) {
    const row = document.createElement("div");
    row.className = "whisper";
    const pair = document.createElement("span");
    pair.className = "pair";
    pair.appendChild(avatar(from, "small"));
    if (to) pair.appendChild(avatar(to, "small"));
    row.appendChild(pair);
    const words = document.createElement("span");
    const first = document.createElement("b");
    first.style.setProperty("--agent-color", color(from));
    first.textContent = label(from);
    words.appendChild(first);
    if (to) {
      words.appendChild(document.createTextNode(" ← "));
      const second = document.createElement("b");
      second.style.setProperty("--agent-color", color(to));
      second.textContent = label(to);
      words.appendChild(second);
    }
    words.appendChild(document.createTextNode(": " + text));
    row.appendChild(words);
    if (draftBox && draftBox.parentNode === messages) messages.insertBefore(row, draftBox);
    else messages.appendChild(row);
    scrollDown(false);
  }

  function whisperFor(step) {
    const role = step.role || "";
    if (step.phase === "done" && role === "routing" && step.note && step.note !== "תשובה ישירה") whisper("manager", null, step.note);
    if (step.phase === "done" && role === "triage" && step.note) whisper(step.agent, null, step.note);
    if (step.phase !== "start") return;
    if (role.startsWith("consulted by ")) whisper(role.slice(13), step.agent, "מתייעץ");
    else if (role === "review") whisper("critic", currentLead, "בודק את הטיוטה");
    else if (step.agent === "builder" || step.agent === "qa") {
      if (["prepare", "build", "check", "push", "pr", "preview", "qa", "recon", "scenarios", "execute", "review"].includes(role)) {
        whisper(step.agent, null, step.note || roleLabel(role));
      }
    }
  }

  // ---------- live draft ----------

  let draftBox = null;

  // Typewriter: text appears letter by letter, like a chat model typing. The target can keep growing
  // (a streamed draft); speed adapts so a long backlog never lags far behind.
  function typewriter(bubble) {
    const tw = { target: "", shown: 0, done: null, running: false };
    const caret = '<span class="caret" aria-hidden="true"></span>';
    function paint() {
      bubble.innerHTML = Markdown.render(tw.target.slice(0, tw.shown));
      let last = bubble;
      while (last.lastElementChild && !["BR", "HR"].includes(last.lastElementChild.tagName)) last = last.lastElementChild;
      last.insertAdjacentHTML("beforeend", caret);
    }
    function frame() {
      const remaining = tw.target.length - tw.shown;
      if (remaining > 0) {
        tw.shown += Math.max(2, Math.ceil(remaining / 45));
        if (tw.shown > tw.target.length) tw.shown = tw.target.length;
        paint();
        scrollDown(false);
      }
      if (tw.shown >= tw.target.length && tw.done) {
        tw.running = false;
        const finish = tw.done;
        tw.done = null;
        finish();
        return;
      }
      requestAnimationFrame(frame);
    }
    tw.set = (text) => {
      tw.target = text;
      if (tw.shown > text.length) tw.shown = 0;
      if (reduceMotion) tw.shown = text.length;
      if (!tw.running) { tw.running = true; requestAnimationFrame(frame); }
    };
    tw.finish = (text, onDone) => { tw.done = onDone; tw.set(text); };
    tw.stop = () => { tw.done = () => {}; tw.shown = tw.target.length; };
    return tw;
  }

  function showDraft(agent, text) {
    if (!text) return;
    if (!draftBox) {
      draftBox = addMessage("agent draft", label(agent), "", null, null, agent);
      draftBox.agent = agent;
      draftBox.tw = typewriter(draftBox.querySelector(".bubble"));
    }
    draftBox.querySelector(".who .name").textContent = label(agent);
    draftBox.tw.set(text);
  }

  function markDraft(note) {
    if (draftBox) draftBox.querySelector(".who .name").textContent = note;
  }

  function clearDraft() {
    if (draftBox) { draftBox.tw.stop(); draftBox.remove(); draftBox = null; }
  }

  // ---------- status ----------

  function setStatus(agent, text) {
    statusText.textContent = text;
    status.style.setProperty("--agent-color", color(agent));
    statusAvatar.replaceWith(statusAvatar = Object.assign(avatar(agent, "small"), { id: "status-avatar" }));
  }

  function setBusy(value) {
    busy = value;
    sendButton.disabled = value;
    modelSelect.disabled = value;
    status.classList.toggle("hidden", !value);
    el("team-dot").classList.toggle("hidden", !value || document.body.dataset.pane === "team");
    el("team-toggle-dot").classList.toggle("hidden", !value || document.body.classList.contains("team-open"));
    clearInterval(timerHandle);
    if (value) {
      startedAt = Date.now();
      if (target === "manager") setStatus("manager", "המנהל קורא את ההודעה");
      else setStatus(target, label(target) + " קורא את ההודעה");
      statusTimer.textContent = "0s";
      timerHandle = setInterval(() => { statusTimer.textContent = Math.round((Date.now() - startedAt) / 1000) + "s"; }, 1000);
    }
  }

  // ---------- events from the engine ----------

  window.onEngineEvent = function (name, payload) {
    const otherThread = payload && payload.thread && payload.thread !== thread;
    const otherTarget = payload && !otherThread && (payload.target || "manager") !== target;
    const other = otherThread || otherTarget;
    if (other && THREAD_EVENTS.has(name)) {
      if (otherThread) markUnread(payload.thread);
      else if (name !== "user_message") { agentUnread.add(payload.target || "manager"); markTalking(); }
      if (name === "decision") { closeApproval(payload); refreshProjects(); }
      return;
    }
    if (other && (name === "draft")) return;
    if (other && name === "step") { updateMap(payload); updateSteps(payload); return; }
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
      whisperFor(payload);
      if (payload.phase === "start" && payload.role === "review") markDraft("טיוטה, המבקר בודק");
      if (payload.phase === "start" && payload.role && payload.role.startsWith("consulted by ")) markDraft("טיוטה, מתייעץ עם " + label(payload.agent));
    } else if (name === "answer") {
      if (payload.approval && payload.approval.job_id) pendingJobs.add(payload.approval.job_id);
      if (currentLead && currentLead !== "manager" && target === "manager") pulse(currentLead, "manager");
      typeAnswer(payload);
      refreshProjects();
    } else if (name === "error") {
      clearDraft();
      addMessage("error", "שגיאה", Markdown.escapeHtml(payload.message));
    } else if (name === "lesson_saved") {
      addLesson(payload);
    } else if (name === "decision") {
      closeApproval(payload);
      addMessage(payload.status === "error" ? "error" : "agent", label("builder"), Markdown.escapeHtml(payload.message), null, null, "builder");
      refreshProjects();
    } else if (name === "turn_finished") {
      clearDraft();
      setBusy(false);
      if (!isPhone()) input.focus();
    }
  };

  function addUserMessage(m) {
    addMessage("user", "אתה", Markdown.escapeHtml(m.text), null, m.text);
  }

  function answerNotes(payload) {
    const notes = [];
    (payload.saved_ideas || []).forEach((n) => notes.push(["idea", "רעיון נשמר: " + n]));
    (payload.decisions || []).forEach((d) => notes.push(["decision", "החלטה: " + d]));
    (payload.lessons || []).forEach((l) => notes.push(["lesson", "לקח: " + l]));
    if (payload.warning) notes.push(["", payload.warning]);
    return notes;
  }

  function addAnswer(payload) {
    const wrap = addMessage("agent", label(payload.speaker), Markdown.render(payload.text), answerNotes(payload),
                            payload.text, payload.speaker, payload.model || "");
    if (payload.approval && payload.approval.job_id) addApproval(wrap, payload.approval);
  }

  // A live answer types itself out. If the same agent was already streaming a draft, the typing continues
  // from where the draft got to, in the same bubble, so nothing jumps.
  function typeAnswer(payload) {
    let wrap, tw;
    if (draftBox && (draftBox.agent === payload.speaker || payload.speaker === "assistant")) {
      wrap = draftBox;
      tw = draftBox.tw;
      draftBox = null;
      wrap.classList.remove("draft");
    } else {
      clearDraft();
      wrap = addMessage("agent", label(payload.speaker), "", null, null, payload.speaker);
      tw = typewriter(wrap.querySelector(".bubble"));
    }
    wrap.style.setProperty("--agent-color", color(payload.speaker));
    const who = wrap.querySelector(".who");
    who.querySelector(".name").textContent = label(payload.speaker);
    tw.finish(payload.text, () => {
      const bubble = wrap.querySelector(".bubble");
      bubble.innerHTML = Markdown.render(payload.text);
      if (payload.model && !who.querySelector(".model")) {
        const m = document.createElement("span");
        m.className = "model";
        m.textContent = payload.model;
        who.appendChild(m);
      }
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "copy";
      copy.textContent = "העתק";
      copy.addEventListener("click", () => copyText(payload.text, copy));
      who.appendChild(copy);
      const notes = answerNotes(payload);
      if (notes.length) {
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
      if (payload.approval && payload.approval.job_id) addApproval(wrap, payload.approval);
      wrap.classList.add("typed");
      scrollDown(false);
    });
  }

  function addLesson(payload) {
    addMessage("agent", label(payload.agent), "", [["lesson", "לקח נשמר: " + payload.lesson]], null, payload.agent);
  }

  // ---------- builder approval ----------

  function addApproval(wrap, approval) {
    const box = document.createElement("div");
    box.className = "approval";
    box.dataset.job = approval.job_id;
    const open = pendingJobs.has(approval.job_id);
    const title = document.createElement("div");
    title.className = "approval-title";
    title.textContent = open ? "ממתין לאישור שלך: מיזוג ל-main יעלה את " + approval.project + " לפרודקשן."
                             : "ההחלטה על השינוי הזה כבר התקבלה.";
    box.appendChild(title);
    if (open) {
      const row = document.createElement("div");
      row.className = "approval-buttons";
      const yes = document.createElement("button");
      yes.type = "button";
      yes.className = "approve";
      yes.textContent = "אשר והעלה לפרודקשן";
      const no = document.createElement("button");
      no.type = "button";
      no.className = "reject";
      no.textContent = "דחה";
      const ask = (button, approve, confirmText) => {
        if (button.dataset.armed !== "1") {
          button.dataset.armed = "1";
          button.textContent = confirmText;
          setTimeout(() => {
            if (button.isConnected && !button.disabled) { button.dataset.armed = ""; button.textContent = approve ? "אשר והעלה לפרודקשן" : "דחה"; }
          }, 4000);
          return;
        }
        yes.disabled = true; no.disabled = true;
        button.textContent = "מבצע...";
        call("POST", "/api/decide", { job_id: approval.job_id, approve: approve }).then((r) => {
          if (!r.accepted) { title.textContent = "לא בוצע: " + (r.reason || ""); yes.disabled = false; no.disabled = false; }
        }).catch((e) => { title.textContent = "לא בוצע: " + e.message; yes.disabled = false; no.disabled = false; });
      };
      yes.addEventListener("click", () => ask(yes, true, "בטוח? לחץ שוב לאישור"));
      no.addEventListener("click", () => ask(no, false, "לחץ שוב לדחייה"));
      row.appendChild(yes);
      row.appendChild(no);
      box.appendChild(row);
    }
    wrap.appendChild(box);
  }

  function closeApproval(payload) {
    if (payload.status !== "error") pendingJobs.delete(payload.job_id);
    document.querySelectorAll('.approval[data-job="' + CSS.escape(payload.job_id) + '"]').forEach((box) => {
      const buttons = box.querySelector(".approval-buttons");
      if (buttons && payload.status !== "error") buttons.remove();
      if (buttons && payload.status === "error") buttons.querySelectorAll("button").forEach((b) => {
        b.disabled = false; delete b.dataset.armed; b.textContent = b.classList.contains("approve") ? "אשר והעלה לפרודקשן" : "דחה";
      });
      const title = box.querySelector(".approval-title");
      if (title) title.textContent = payload.message;
    });
  }

  function emptyFor(id) {
    const p = projectsById[id];
    if (target !== "manager") return emptyDirect(p);
    if (!p) return emptyState;
    const box = document.createElement("div");
    box.className = "empty";
    box.id = "empty";
    const h = document.createElement("h1");
    h.textContent = "עובדים על " + p.name;
    const para = document.createElement("p");
    para.textContent = "כל מה שתכתוב כאן נוגע לפרויקט הזה. בקשה לשנות משהו עוברת לבונה, ושום דבר לא עולה לפרודקשן בלי האישור שלך.";
    const starters = document.createElement("div");
    starters.className = "starters";
    ["תריץ בדיקת QA על האפליקציה", "מה הכי כדאי לשפר קודם?", "מה השתנה בשינוי האחרון?"].forEach((t) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "starter";
      b.dataset.text = t;
      b.textContent = t;
      starters.appendChild(b);
    });
    box.appendChild(h);
    box.appendChild(para);
    box.appendChild(starters);
    return box;
  }

  function emptyDirect(p) {
    const box = document.createElement("div");
    box.className = "empty direct-empty";
    box.id = "empty";
    box.style.setProperty("--agent-color", color(target));
    const big = avatar(target);
    big.classList.add("big");
    const h = document.createElement("h1");
    h.textContent = "שיחה ישירה עם " + label(target);
    const para = document.createElement("p");
    para.textContent = (ABOUT[target] || "") + "." + (p ? " השיחה הזאת נוגעת ל" + p.name + "." : "") +
      " ההודעות הולכות ישר אליו, והמנהל מקבל סיכום קצר של מה שתסכמו.";
    if (target === "builder") para.textContent += " שאלה מקבלת תשובה. בקשה לשנות קוד פותחת PR, ושום דבר לא עולה בלי האישור שלך.";
    const starters = document.createElement("div");
    starters.className = "starters";
    (STARTERS[target] || []).forEach((t) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "starter";
      b.dataset.text = t;
      b.textContent = t;
      starters.appendChild(b);
    });
    box.append(big, h, para, starters);
    return box;
  }

  function markUnread(id) {
    unread.add(id);
    document.querySelectorAll('[data-thread="' + CSS.escape(id) + '"] .unread, #thread-' + CSS.escape(id) + " .unread")
      .forEach((b) => b.classList.remove("hidden"));
  }

  async function switchThread(id) {
    thread = projectsById[id] ? id : "general";
    try { localStorage.setItem(THREAD_KEY, thread); } catch (e) { /* not kept */ }
    unread.delete(thread);
    document.querySelectorAll(".project").forEach((b) => {
      const mine = (b.dataset.thread || "general") === thread;
      b.classList.toggle("active", mine);
      if (mine) { const u = b.querySelector(".unread"); if (u) u.classList.add("hidden"); }
    });
    const p = projectsById[thread];
    el("focus").classList.toggle("hidden", !p);
    el("focus-name").textContent = p ? p.name : "";
    input.placeholder = placeholderText();
    showPane("chat");
    try {
      const history = await call("GET", historyPath());
      renderHistory(history.messages || []);
    } catch (e) { /* keep what is shown */ }
    if (!isPhone()) input.focus();
  }
  el("thread-general").dataset.thread = "general";
  el("thread-general").addEventListener("click", () => switchThread("general"));
  el("focus-close").addEventListener("click", () => switchThread("general"));

  function renderHistory(list) {
    messages.innerHTML = "";
    draftBox = null;
    if (!list.length) { messages.appendChild(emptyFor(thread)); return; }
    list.forEach((m) => {
      if (m.kind === "user") addUserMessage(m);
      else if (m.kind === "answer") addAnswer(m);
      else if (m.kind === "error") addMessage("error", "שגיאה", Markdown.escapeHtml(m.message));
      else if (m.kind === "lesson") addLesson(m);
      else if (m.kind === "decision") addMessage(m.status === "error" ? "error" : "agent", label("builder"), Markdown.escapeHtml(m.message), null, null, "builder");
    });
    messages.scrollTop = messages.scrollHeight;
  }

  // ---------- projects ----------

  const PROJECT_STATE = {
    awaiting_approval: ["pending", "ממתין לאישור שלך"],
    merged: ["merged", "השינוי האחרון עלה"],
    rejected: ["", "השינוי האחרון נדחה"],
    failed: ["failed", "הניסיון האחרון נכשל"],
  };

  function renderProjects(projects) {
    projectsById = {};
    (projects || []).forEach((p) => { projectsById[p.id] = p; });
    const list = el("project-list");
    list.innerHTML = "";
    if (!projects || !projects.length) {
      const li = document.createElement("li");
      li.className = "rail-hint";
      li.textContent = "אין פרויקטים. מוסיפים אותם ב-config/projects.yaml.";
      list.appendChild(li);
      return;
    }
    projects.forEach((p) => {
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "project";
      const head = document.createElement("div");
      head.className = "project-name";
      const dot = document.createElement("span");
      const last = p.last || null;
      const [cls, words] = last ? (PROJECT_STATE[last.status] || ["", "בעבודה"]) : ["", "אין עדיין שינויים מהבונה"];
      dot.className = "dot " + (p.pending ? "pending" : cls);
      head.appendChild(dot);
      head.appendChild(document.createTextNode(p.name));
      const state = document.createElement("div");
      state.className = "project-state";
      state.textContent = last && last.task ? words + ": " + last.task : words;
      button.appendChild(head);
      button.appendChild(state);
      button.dataset.thread = p.id;
      if (p.id === thread) button.classList.add("active");
      const badge = document.createElement("span");
      badge.className = "unread" + (unread.has(p.id) ? "" : " hidden");
      head.appendChild(badge);
      button.addEventListener("click", () => switchThread(p.id));
      li.appendChild(button);
      const links = document.createElement("div");
      links.className = "project-links";
      [[p.url, "האתר"], [last && last.preview_url, "preview"], [last && last.pr_url, "pull request"],
       [p.repo ? "https://github.com/" + p.repo : "", "GitHub"]].forEach(([href, text]) => {
        if (!href) return;
        const a = document.createElement("a");
        a.href = href;
        a.textContent = text;
        a.addEventListener("click", (e) => { e.preventDefault(); openExternal(href); });
        links.appendChild(a);
      });
      if (links.childNodes.length) li.appendChild(links);
      list.appendChild(li);
    });
  }

  async function refreshProjects() {
    try {
      const state = await call("GET", "/api/state");
      pendingJobs = new Set(state.pending_jobs || []);
      renderProjects(state.projects || []);
    } catch (e) { /* keep the old list */ }
  }

  // ---------- sending ----------

  function autosize() {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 200) + "px";
  }

  async function send() {
    const text = input.value.trim();
    if (!text || busy || !ready) return;
    input.value = "";
    autosize();
    let result;
    try {
      result = await call("POST", "/api/send", { text: text, target: target, model: modelSelect.value,
                                                 project: thread === "general" ? null : thread });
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
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !isPhone()) { e.preventDefault(); send(); }
  });
  messages.addEventListener("click", (e) => {
    const link = e.target.closest("a[data-external]");
    if (link) { e.preventDefault(); openExternal(link.getAttribute("href")); return; }
    const starter = e.target.closest(".starter");
    if (starter) { input.value = starter.dataset.text; send(); }
  });
  el("open-memory").addEventListener("click", () => { const d = desktop(); if (d) d.open_memory(); });

  // ---------- panes (phone) ----------

  function showPane(name) {
    document.body.dataset.pane = name;
    document.querySelectorAll(".tabbar button").forEach((b) => b.classList.toggle("active", b.dataset.pane === name));
    if (name === "team") el("team-dot").classList.add("hidden");
  }
  document.querySelectorAll(".tabbar button").forEach((b) => b.addEventListener("click", () => showPane(b.dataset.pane)));
  el("team-toggle").addEventListener("click", () => {
    document.body.classList.add("team-open");
    el("team-toggle-dot").classList.add("hidden");
  });
  el("team-close").addEventListener("click", () => document.body.classList.remove("team-open"));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") document.body.classList.remove("team-open"); });
  document.addEventListener("click", (e) => {
    if (document.body.classList.contains("team-open") && !e.target.closest(".team") && !e.target.closest("#team-toggle")) {
      document.body.classList.remove("team-open");
    }
  });

  // ---------- text size ----------

  const ZOOM_KEY = "agents.chatSize";
  const ZOOM_MIN = 12, ZOOM_MAX = 24, ZOOM_DEFAULT = 15.5;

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

  el("open-quota").addEventListener("click", () => { if (!ready) return; quotaPanel.classList.remove("hidden"); loadQuota(); });
  el("quota-refresh").addEventListener("click", () => ready && loadQuota());
  el("quota-close").addEventListener("click", () => quotaPanel.classList.add("hidden"));
  quotaPanel.addEventListener("click", (e) => { if (e.target === quotaPanel) quotaPanel.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") quotaPanel.classList.add("hidden"); });
  el("claude-usage").addEventListener("click", () => {
    const d = desktop();
    if (d) d.open_claude_usage();
    else if (claudeUsageUrl) window.open(claudeUsageUrl, "_blank", "noopener");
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
      const byStatus = { 401: "סיסמה שגויה", 429: "יותר מדי ניסיונות, חכה 10 דקות", 503: "עוד לא הוגדרה סיסמה במחשב" };
      loginError.textContent = byStatus[result.__status] || result.error || "הכניסה נכשלה";
    }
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

  function connectEvents() {
    if (events) events.close();
    events = new EventSource("/api/events");
    events.onmessage = (e) => {
      try {
        const message = JSON.parse(e.data);
        window.onEngineEvent(message.name, message.payload);
      } catch (err) { /* ignore a malformed event */ }
    };
    events.onerror = () => { eventsBroken = true; el("offline").classList.remove("hidden"); };
    events.onopen = () => {
      el("offline").classList.add("hidden");
      if (eventsBroken) { eventsBroken = false; resync(); }
    };
  }

  async function resync() {
    try {
      const [state, history] = await Promise.all([call("GET", "/api/state"), call("GET", historyPath())]);
      pendingJobs = new Set(state.pending_jobs || []);
      renderProjects(state.projects || []);
      renderHistory(history.messages || []);
      setBusy(Boolean(state.busy));
    } catch (e) { /* the next reconnect tries again */ }
  }

  function historyPath() {
    return "/api/history?thread=" + encodeURIComponent(thread) + "&target=" + encodeURIComponent(target);
  }

  async function init() {
    let state;
    try {
      state = await call("GET", "/api/state");
    } catch (e) {
      return;
    }
    let savedTarget = "manager";
    try { savedTarget = localStorage.getItem(TARGET_KEY) || "manager"; } catch (e) { /* default */ }
    target = (state.agents || []).includes(savedTarget) ? savedTarget : "manager";
    fillSelect(modelSelect, state.models, (v) => (v === "auto" ? "אוטומטי" : v));
    buildMap(state.agents);
    claudeUsageUrl = state.claude_usage_url || "";
    pendingJobs = new Set(state.pending_jobs || []);
    renderProjects(state.projects || []);
    updateTalkHeader();
    let saved = "general";
    try { saved = localStorage.getItem(THREAD_KEY) || "general"; } catch (e) { /* default */ }
    await switchThread(saved !== "general" && projectsById[saved] ? saved : "general");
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
    nodes: () => Object.keys(nodes),
    target: () => target,
    talkTo: (name) => talkTo(name),
    zoom: () => chatSize,
    pane: (name) => showPane(name),
    thread: () => thread,
  };

  init();
})();
