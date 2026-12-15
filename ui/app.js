// Agents UI for desktop and phone. Talks to the local server over HTTP; engine events arrive over
// Server-Sent Events. Inside the desktop window, window.pywebview.api adds desktop-only actions.

(function () {
  "use strict";

  const LABELS = {
    manager: "מנהל",
    assistant: "מנהל",
    secretary: "עוזר אישי",
    strategist: "יועץ עסקי",
    critic: "מבקר",
    researcher: "חוקר",
    builder: "בונה",
    qa: "בודק QA",
  };
  const COLORS = {
    manager: "#a78bfa",
    assistant: "#a78bfa",
    secretary: "#38bdf8",
    strategist: "#5b9dff",
    critic: "#f26d6d",
    researcher: "#3ecf8e",
    builder: "#f5a524",
    qa: "#f472b6",
  };
  const ICONS = {
    manager: "M12 3v3M12 18v3M3 12h3M18 12h3M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
    secretary: "M4 6h16v12H4zM4 7l8 6 8-6",
    strategist: "M4 18l5-6 4 3 7-8M15 7h5v5",
    critic: "M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14ZM16 16l4 4",
    researcher: "M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18ZM3 12h18M12 3c3 3.5 3 14.5 0 18M12 3c-3 3.5-3 14.5 0 18",
    builder: "M8 7l-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14",
    qa: "M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6l7-3ZM9 12l2 2 4-4",
  };
  ICONS.assistant = ICONS.manager;

  const ABOUT = {
    manager: "מקבל כל הודעה ומעביר לסוכן הנכון",
    secretary: "מיילים, יומן וקבצים. מכין פעולות לאישור שלך",
    strategist: "תמחור, אסטרטגיה והחלטות עסקיות",
    critic: "בודק טיוטות ומוצא חורים לפני שהן מגיעות אליך",
    researcher: "מחפש ברשת ומביא מידע עדכני עם מקורות",
    builder: "כותב קוד בפרויקטים, פותח PR ומחכה לאישור שלך",
    qa: "מריץ בדיקות על האפליקציה ומחזיר דוח באגים",
  };
  const STARTERS = {
    secretary: ["מה יש לי ביומן השבוע?", "יש מיילים שמחכים לתשובה ממני?"],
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

  const t = I18n.t;
  const label = (name) => (LABELS[name] ? t(LABELS[name]) : name);
  const color = (name) => COLORS[name] || "#8f99b7";
  const roleLabel = (role) => {
    if (role && role.startsWith("consulted by ")) return t("עונה ל{name}", { name: label(role.slice(13)) });
    return ROLES[role] ? t(ROLES[role]) : role;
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
      svg("circle", { class: "star", cx: (rand() * 380).toFixed(1), cy: (rand() * 350).toFixed(1),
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
                           "aria-label": (big ? t("המנהל, חזרה לשיחה עם הצוות") : t("דבר עם {name}", { name: label(name) })) }, map);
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
    title.textContent = name === "manager" ? t("המנהל") : label(name);
    head.appendChild(title);
    const about = document.createElement("p");
    about.textContent = ABOUT[name] ? t(ABOUT[name]) : "";
    const state = document.createElement("div");
    state.className = "card-state" + (working ? " working" : "");
    state.textContent = working ? t("עובד עכשיו") : (agentUnread.has(name) ? t("יש תשובה חדשה") : t("פנוי"));
    const hint = document.createElement("div");
    hint.className = "card-hint";
    if (talking) hint.textContent = t("אתה מדבר איתו עכשיו");
    else if (name === "manager") hint.textContent = touch ? t("לחץ שוב כדי לחזור לצוות") : t("לחץ כדי לחזור לשיחה עם הצוות");
    else hint.textContent = touch ? t("לחץ שוב כדי לדבר איתו") : t("לחץ כדי לדבר איתו ישירות");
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
    el("talk-name").textContent = direct ? label(target) : t("הצוות");
    el("talk-role").textContent = direct ? t("שיחה ישירה. ") + (ABOUT[target] ? t(ABOUT[target]) : "") : t("המנהל מעביר כל הודעה לסוכן הנכון");
    el("talk-back").classList.toggle("hidden", !direct);
    input.placeholder = placeholderText();
    return fresh;
  }

  function placeholderText() {
    const p = projectsById[thread];
    if (target !== "manager") return t("כתוב ל{name}...", { name: label(target) });
    if (!p) return t("כתוב לצוות...");
    if (I18n.lang === "en") return t("מה לעשות ב{name}?", { name: p.name });
    return "מה לעשות ב" + (p.name.startsWith("ה") ? p.name.slice(1) : p.name) + "?";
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
      button.textContent = t("הועתק");
      button.classList.add("done");
      setTimeout(() => { button.textContent = t("העתק"); button.classList.remove("done"); }, 1500);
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
      copy.textContent = t("העתק");
      copy.addEventListener("click", () => copyText(rawText, copy));
      whoLine.appendChild(copy);
    }
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubble.dir = "auto";
    bubble.setAttribute("dir", "auto");
    bubble.innerHTML = html;
    Markdown.isolate(bubble);
    wrap.appendChild(whoLine);
    wrap.appendChild(bubble);
    if (notes && notes.length) wrap.appendChild(notesBox(notes));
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
    if (step.phase === "done" && role === "routing" && step.note && step.note !== "תשובה ישירה" && step.note !== "direct answer") whisper("manager", null, step.note);
    if (step.phase === "done" && role === "triage" && step.note) whisper(step.agent, null, step.note);
    if (step.phase !== "start") return;
    if (role.startsWith("consulted by ")) whisper(role.slice(13), step.agent, t("מתייעץ"));
    else if (role === "review") whisper("critic", currentLead, t("בודק את הטיוטה"));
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
      Markdown.renderInto(bubble, tw.target.slice(0, tw.shown));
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
      if (target === "manager") setStatus("manager", t("המנהל קורא את ההודעה"));
      else setStatus(target, t("{name} קורא את ההודעה", { name: label(target) }));
      statusTimer.textContent = "0s";
      timerHandle = setInterval(() => { statusTimer.textContent = Math.round((Date.now() - startedAt) / 1000) + "s"; }, 1000);
    }
  }

  // ---------- events from the engine ----------

  window.onEngineEvent = function (name, payload) {
    if (name === "settings") { applySettings(payload); return; }
    if (name === "conversation_cleared") {
      if ((payload.thread || "general") !== thread || (payload.target || "manager") !== target) return;
      if (payload.reload) call("GET", historyPath()).then((h) => renderHistory(h.messages || [])).catch(() => {});
      else renderHistory([]);
      return;
    }
    if (name === "turn_finished") loadPast();
    if (name === "action") { updateActionCard(payload); return; }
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
      if (payload.phase === "start" && payload.role === "review") markDraft(t("טיוטה, המבקר בודק"));
      if (payload.phase === "start" && payload.role && payload.role.startsWith("consulted by ")) markDraft(t("טיוטה, מתייעץ עם {name}", { name: label(payload.agent) }));
    } else if (name === "answer") {
      if (payload.approval && payload.approval.job_id) pendingJobs.add(payload.approval.job_id);
      if (currentLead && currentLead !== "manager" && target === "manager") pulse(currentLead, "manager");
      typeAnswer(payload);
      refreshProjects();
    } else if (name === "error") {
      clearDraft();
      addMessage("error", t("שגיאה"), Markdown.escapeHtml(payload.message));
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
    const wrap = addMessage("user", t("אתה"), Markdown.escapeHtml(m.text), null, m.text);
    if (m.attachments && m.attachments.length) {
      const files = document.createElement("div");
      files.className = "sent-files";
      m.attachments.forEach((f) => files.appendChild(fileChip(f.name, t("{n} תווים", { n: f.chars.toLocaleString() }))));
      wrap.appendChild(files);
    }
  }

  function answerNotes(payload) {
    const notes = [];
    (payload.saved_ideas || []).forEach((n) => notes.push(["idea", t("רעיון נשמר: ") + n]));
    (payload.decisions || []).forEach((d) => notes.push(["decision", t("החלטה: ") + d]));
    (payload.lessons || []).forEach((l) => notes.push(["lesson", t("לקח: ") + l]));
    if (payload.warning) notes.push(["", payload.warning]);
    return notes;
  }

  // What an agent saved to memory (ideas, decisions, lessons) is bookkeeping: one quiet line that opens on tap.
  // A warning is not bookkeeping and always shows.
  function notesBox(notes) {
    const box = document.createElement("div");
    box.className = "notes";
    const saved = notes.filter(([cls]) => cls);
    notes.filter(([cls]) => !cls).forEach(([, text]) => {
      const n = document.createElement("span");
      n.className = "note warning";
      n.textContent = text;
      box.appendChild(n);
    });
    if (saved.length) {
      const counts = { idea: 0, decision: 0, lesson: 0 };
      saved.forEach(([cls]) => { counts[cls] = (counts[cls] || 0) + 1; });
      const parts = [];
      if (counts.idea) parts.push(counts.idea === 1 ? t("רעיון") : t("{n} רעיונות", { n: counts.idea }));
      if (counts.decision) parts.push(counts.decision === 1 ? t("החלטה") : t("{n} החלטות", { n: counts.decision }));
      if (counts.lesson) parts.push(counts.lesson === 1 ? t("לקח") : t("{n} לקחים", { n: counts.lesson }));
      const toggle = document.createElement("button");
      toggle.type = "button";
      toggle.className = "notes-toggle";
      toggle.setAttribute("aria-expanded", "false");
      toggle.textContent = t("נשמר בזיכרון: ") + parts.join(", ");
      const list = document.createElement("div");
      list.className = "notes-list hidden";
      saved.forEach(([cls, text]) => {
        const n = document.createElement("span");
        n.className = "note " + cls;
        n.dir = "auto";
        n.textContent = text;
        list.appendChild(n);
      });
      toggle.addEventListener("click", () => {
        const open = list.classList.toggle("hidden") === false;
        toggle.setAttribute("aria-expanded", open ? "true" : "false");
      });
      box.append(toggle, list);
    }
    return box;
  }

  function addAnswer(payload) {
    const wrap = addMessage("agent", label(payload.speaker), Markdown.render(payload.text), answerNotes(payload),
                            payload.text, payload.speaker, payload.model || "");
    markLong(wrap.querySelector(".bubble"));
    addProfileFacts(wrap, payload.profile_facts);
    if (payload.approval && payload.approval.job_id) addApproval(wrap, payload.approval);
    addActions(wrap, payload.actions);
  }

  // Facts an agent noticed about Ron (a new client, a finished project). Nothing reaches the profile
  // until Ron taps the button.
  function addProfileFacts(wrap, facts) {
    if (!facts || !facts.length) return;
    const box = document.createElement("div");
    box.className = "profile-facts";
    const title = document.createElement("div");
    title.className = "facts-title";
    title.textContent = t("להוסיף לפרופיל שלך?");
    box.appendChild(title);
    facts.forEach((fact) => {
      const row = document.createElement("div");
      row.className = "fact";
      const text = document.createElement("span");
      text.dir = "auto";
      text.textContent = fact;
      const add = document.createElement("button");
      add.type = "button";
      add.className = "tool";
      add.textContent = t("הוסף");
      add.addEventListener("click", () => {
        add.disabled = true;
        call("POST", "/api/profile/add", { fact: fact }).then((r) => {
          add.textContent = r.added ? t("נוסף") : t("כבר קיים");
          row.classList.add("added");
        }).catch((e) => { add.disabled = false; add.textContent = t("נכשל, נסה שוב"); });
      });
      row.append(text, add);
      box.appendChild(row);
    });
    wrap.appendChild(box);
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
      Markdown.renderInto(bubble, payload.text);
      markLong(bubble);
      if (payload.model && !who.querySelector(".model")) {
        const m = document.createElement("span");
        m.className = "model";
        m.textContent = payload.model;
        who.appendChild(m);
      }
      const copy = document.createElement("button");
      copy.type = "button";
      copy.className = "copy";
      copy.textContent = t("העתק");
      copy.addEventListener("click", () => copyText(payload.text, copy));
      who.appendChild(copy);
      const notes = answerNotes(payload);
      if (notes.length) wrap.appendChild(notesBox(notes));
      addProfileFacts(wrap, payload.profile_facts);
      if (payload.approval && payload.approval.job_id) addApproval(wrap, payload.approval);
      addActions(wrap, payload.actions);
      wrap.classList.add("typed");
      scrollDown(false);
    });
  }

  function addLesson(payload) {
    addMessage("agent", label(payload.agent), "", [["lesson", t("לקח נשמר: ") + payload.lesson]], null, payload.agent);
  }

  // ---------- builder approval ----------

  function addApproval(wrap, approval) {
    const box = document.createElement("div");
    box.className = "approval";
    box.dataset.job = approval.job_id;
    const open = pendingJobs.has(approval.job_id);
    const title = document.createElement("div");
    title.className = "approval-title";
    title.textContent = open ? t("ממתין לאישור שלך: מיזוג ל-main יעלה את {name} לפרודקשן.", { name: approval.project })
                             : t("ההחלטה על השינוי הזה כבר התקבלה.");
    box.appendChild(title);
    if (open) {
      const row = document.createElement("div");
      row.className = "approval-buttons";
      const yes = document.createElement("button");
      yes.type = "button";
      yes.className = "approve";
      yes.textContent = t("אשר והעלה לפרודקשן");
      const no = document.createElement("button");
      no.type = "button";
      no.className = "reject";
      no.textContent = t("דחה");
      const ask = (button, approve, confirmText) => {
        if (button.dataset.armed !== "1") {
          button.dataset.armed = "1";
          button.textContent = confirmText;
          setTimeout(() => {
            if (button.isConnected && !button.disabled) { button.dataset.armed = ""; button.textContent = approve ? t("אשר והעלה לפרודקשן") : t("דחה"); }
          }, 4000);
          return;
        }
        yes.disabled = true; no.disabled = true;
        button.textContent = t("מבצע...");
        call("POST", "/api/decide", { job_id: approval.job_id, approve: approve }).then((r) => {
          if (!r.accepted) { title.textContent = t("לא בוצע: ") + (r.reason || ""); yes.disabled = false; no.disabled = false; }
        }).catch((e) => { title.textContent = t("לא בוצע: ") + e.message; yes.disabled = false; no.disabled = false; });
      };
      yes.addEventListener("click", () => ask(yes, true, t("בטוח? לחץ שוב לאישור")));
      no.addEventListener("click", () => ask(no, false, t("לחץ שוב לדחייה")));
      row.appendChild(yes);
      row.appendChild(no);
      box.appendChild(row);
    }
    wrap.appendChild(box);
  }

  // ---------- actions an agent proposed in Ron's apps ----------

  const ACTION_STATUS = {
    pending: "ממתין לאישור שלך",
    running: "מבצע...",
    done: "בוצע",
    failed: "לא בוצע",
    unknown: "לא ברור אם בוצע",
    cancelled: "בוטל",
    expired: "פג תוקף",
  };

  const FIELD_NAMES = {
    to: "אל", cc: "עותק", subject: "נושא", body: "תוכן", thread: "מייל", draft: "טיוטה", changes: "שינויים",
    title: "כותרת", start: "התחלה", end: "סיום", attendees: "משתתפים", location: "מיקום", description: "תיאור",
    event: "אירוע", response: "תשובה", name: "שם", content: "תוכן", folder: "תיקייה", file: "קובץ",
    new_name: "שם חדש", document: "מסמך", spreadsheet: "גיליון", range: "טווח", values: "ערכים", rows: "שורות",
    presentation: "מצגת", items: "פריטים",
  };

  const OPEN_IN = {
    "Gmail": "פתח ב-Gmail",
    "Google Calendar": "פתח ביומן",
    "Google Drive": "פתח בדרייב",
    "Google Docs": "פתח את המסמך",
    "Google Sheets": "פתח את הגיליון",
    "Google Slides": "פתח את המצגת",
    "Spotify": "פתח בספוטיפיי",
  };

  // A long, structured answer gets a document layout: its first paragraph (the bottom line) stands out.
  function markLong(bubble) {
    const text = bubble.textContent || "";
    const long = text.length > 300 && bubble.querySelector("h3, h4, h5, table") && bubble.firstElementChild
      && bubble.firstElementChild.tagName === "P";
    bubble.classList.toggle("long", Boolean(long));
  }

  function addActions(wrap, list) {
    (list || []).forEach((action) => wrap.appendChild(actionCard(action)));
  }

  function actionCard(action) {
    const box = document.createElement("div");
    box.className = "action-card";
    box.dataset.action = action.id;
    const head = document.createElement("div");
    head.className = "action-head";
    const kind = document.createElement("b");
    kind.textContent = action.label;
    const app = document.createElement("span");
    app.className = "action-app";
    app.dir = "ltr";
    app.textContent = action.connector;
    const status = document.createElement("span");
    status.className = "action-status";
    head.append(kind, app, status);
    const summary = document.createElement("div");
    summary.className = "action-summary";
    summary.dir = "auto";
    summary.textContent = action.summary;
    const details = document.createElement("dl");
    details.className = "action-details";
    Object.entries(action.details || {}).forEach(([key, value]) => {
      const dt = document.createElement("dt");
      dt.textContent = FIELD_NAMES[key] ? t(FIELD_NAMES[key]) : key;
      const dd = document.createElement("dd");
      dd.dir = "auto";
      dd.textContent = value;
      details.append(dt, dd);
    });
    const result = document.createElement("div");
    result.className = "action-result";
    result.dir = "auto";
    const row = document.createElement("div");
    row.className = "approval-buttons";
    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "approve";
    const no = document.createElement("button");
    no.type = "button";
    no.className = "reject";
    no.textContent = t("בטל");
    const resetYes = () => { yes.dataset.armed = ""; yes.textContent = t("אשר ובצע"); };
    resetYes();
    yes.addEventListener("click", () => {
      if (yes.dataset.armed !== "1") {
        yes.dataset.armed = "1";
        yes.textContent = t("בטוח? לחץ שוב לביצוע");
        setTimeout(() => { if (yes.isConnected && !yes.disabled) resetYes(); }, 4000);
        return;
      }
      decideAction(box, action.id, true);
    });
    no.addEventListener("click", () => decideAction(box, action.id, false));
    row.append(yes, no);
    const open = document.createElement("a");
    open.className = "action-link hidden";
    open.dir = "auto";
    open.target = "_blank";
    open.rel = "noopener noreferrer";
    box.append(head, summary, details, result, open, row);
    paintAction(box, action);
    return box;
  }

  function decideAction(box, id, approve) {
    box.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    call("POST", "/api/actions/decide", { id: id, approve: approve })
      .then(updateActionCard)
      .catch((e) => {
        box.querySelector(".action-result").textContent = t("לא בוצע: ") + e.message;
        box.querySelectorAll("button").forEach((b) => { b.disabled = false; });
      });
  }

  function paintAction(box, action) {
    const was = box.dataset.status;
    box.dataset.status = action.status;
    const finished = !["pending", "running"].includes(action.status);
    if (finished && !box.dataset.foldable) {
      box.dataset.foldable = "1";
      box.classList.add("folded");
      if (was === "running") box.classList.add("just-folded");
      const head = box.querySelector(".action-head");
      head.setAttribute("role", "button");
      head.tabIndex = 0;
      head.title = t("הצג פרטים");
      const toggle = () => box.classList.toggle("folded");
      head.addEventListener("click", toggle);
      head.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
    }
    box.querySelector(".action-status").textContent = t(ACTION_STATUS[action.status] || action.status);
    box.querySelector(".action-result").textContent = action.result || "";
    const open = box.querySelector(".action-link");
    const safe = typeof action.link === "string" && /^https:\/\/(mail|calendar|drive|docs)\.google\.com\/|^https:\/\/open\.spotify\.com\//.test(action.link);
    open.classList.toggle("hidden", !safe);
    if (safe) {
      open.href = action.link;
      open.textContent = t(OPEN_IN[action.connector] || "פתח");
    }
    const row = box.querySelector(".approval-buttons");
    if (row && action.status !== "pending") row.remove();
  }

  function updateActionCard(action) {
    if (!action || !action.id) return;
    document.querySelectorAll('.action-card[data-action="' + CSS.escape(action.id) + '"]').forEach((box) => paintAction(box, action));
  }

  // The action log (menu > action log)
  const actionsPanel = el("actions-panel");
  const LOG_KINDS = {
    proposed: "סוכן הציע",
    approved: "אישרת",
    cancelled: "ביטלת",
    done: "בוצע",
    failed: "לא בוצע",
    unknown: "לא ברור אם בוצע",
    granted: "נתת גישה",
    revoked: "הסרת גישה",
    builder_approved: "אישרת מיזוג של Builder",
    builder_rejected: "דחית שינוי של Builder",
  };

  async function loadActionLog() {
    const list = el("actions-list");
    list.innerHTML = "";
    let data;
    try { data = await call("GET", "/api/actions"); } catch (e) { list.textContent = t("שגיאה: ") + e.message; return; }
    if (!data.entries.length) {
      const empty = document.createElement("li");
      empty.className = "muted";
      empty.textContent = t("עוד אין פעולות.");
      list.appendChild(empty);
      return;
    }
    data.entries.forEach((entry) => {
      const li = document.createElement("li");
      li.className = "log-entry " + entry.kind;
      const when = document.createElement("span");
      when.className = "log-time ltr";
      when.textContent = (entry.time || "").replace("T", " ").slice(5, 16);
      const what = document.createElement("b");
      what.textContent = t(LOG_KINDS[entry.kind] || entry.kind);
      const who = [entry.agent ? label(entry.agent) : "", entry.connector || ""].filter(Boolean).join(" · ");
      const meta = document.createElement("span");
      meta.className = "log-meta";
      meta.textContent = who;
      const text = document.createElement("div");
      text.className = "log-text";
      text.dir = "auto";
      text.textContent = [entry.summary, entry.result].filter(Boolean).join(" | ");
      li.append(when, what, meta, text);
      list.appendChild(li);
    });
  }
  el("open-actions").addEventListener("click", () => { if (!ready) return; actionsPanel.classList.remove("hidden"); loadActionLog(); });
  el("actions-refresh").addEventListener("click", () => ready && loadActionLog());
  el("actions-close").addEventListener("click", () => actionsPanel.classList.add("hidden"));
  actionsPanel.addEventListener("click", (e) => { if (e.target === actionsPanel) actionsPanel.classList.add("hidden"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") actionsPanel.classList.add("hidden"); });

  function closeApproval(payload) {
    if (payload.status !== "error") pendingJobs.delete(payload.job_id);
    document.querySelectorAll('.approval[data-job="' + CSS.escape(payload.job_id) + '"]').forEach((box) => {
      const buttons = box.querySelector(".approval-buttons");
      if (buttons && payload.status !== "error") buttons.remove();
      if (buttons && payload.status === "error") buttons.querySelectorAll("button").forEach((b) => {
        b.disabled = false; delete b.dataset.armed; b.textContent = b.classList.contains("approve") ? t("אשר והעלה לפרודקשן") : t("דחה");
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
    h.textContent = t("עובדים על {name}", { name: p.name });
    const para = document.createElement("p");
    para.textContent = t("כל מה שתכתוב כאן נוגע לפרויקט הזה. בקשה לשנות משהו עוברת לבונה, ושום דבר לא עולה לפרודקשן בלי האישור שלך.");
    const starters = document.createElement("div");
    starters.className = "starters";
    ["תריץ בדיקת QA על האפליקציה", "מה הכי כדאי לשפר קודם?", "מה השתנה בשינוי האחרון?"].map(t).forEach((t) => {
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
    h.textContent = t("שיחה ישירה עם {name}", { name: label(target) });
    const para = document.createElement("p");
    para.textContent = (ABOUT[target] ? t(ABOUT[target]) : "") + "." + (p ? " " + t("השיחה הזאת נוגעת ל{name}.", { name: p.name }) : "") +
      " " + t("ההודעות הולכות ישר אליו, והמנהל מקבל סיכום קצר של מה שתסכמו.");
    if (target === "builder") para.textContent += " " + t("שאלה מקבלת תשובה. בקשה לשנות קוד פותחת PR, ושום דבר לא עולה בלי האישור שלך.");
    const starters = document.createElement("div");
    starters.className = "starters";
    (STARTERS[target] || []).map(t).forEach((t) => {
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
    loadPast();
    messages.innerHTML = "";
    draftBox = null;
    if (!list.length) { messages.appendChild(emptyFor(thread)); return; }
    list.forEach((m) => {
      if (m.kind === "user") addUserMessage(m);
      else if (m.kind === "answer") addAnswer(m);
      else if (m.kind === "error") addMessage("error", t("שגיאה"), Markdown.escapeHtml(m.message));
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
      li.textContent = t("אין פרויקטים. מוסיפים אותם ב-config/projects.yaml.");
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
      const [cls, rawWords] = last ? (PROJECT_STATE[last.status] || ["", "בעבודה"]) : ["", "אין עדיין שינויים מהבונה"];
      const words = t(rawWords);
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
      [[p.url, t("האתר")], [last && last.preview_url, "preview"], [last && last.pr_url, "pull request"],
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

  // ---------- attachments ----------

  const MAX_FILES = 5;
  const MAX_FILE_BYTES = 6000000;
  const attachBox = el("attachments");
  const fileInput = el("file-input");
  let attached = [];

  function fileChip(name, detail, onRemove, state) {
    const chip = document.createElement("span");
    chip.className = "file-chip" + (state ? " " + state : "");
    const icon = document.createElement("span");
    icon.className = "file-icon";
    icon.textContent = (name.split(".").pop() || "").slice(0, 4).toUpperCase();
    const label = document.createElement("span");
    label.className = "file-name";
    label.dir = "auto";
    label.textContent = name;
    const info = document.createElement("span");
    info.className = "file-info";
    info.textContent = detail || "";
    chip.append(icon, label, info);
    if (onRemove) {
      const x = document.createElement("button");
      x.type = "button";
      x.className = "file-remove";
      x.setAttribute("aria-label", t("הסר את {name}", { name: name }));
      x.textContent = "×";
      x.addEventListener("click", onRemove);
      chip.appendChild(x);
    }
    return chip;
  }

  function renderAttachments() {
    attachBox.innerHTML = "";
    attachBox.classList.toggle("hidden", attached.length === 0);
    attached.forEach((f) => {
      const detail = f.status === "uploading" ? t("קורא...") : f.status === "error" ? f.error
        : t("{n} תווים", { n: f.chars.toLocaleString() }) + (f.cut ? t(", נחתך") : "");
      attachBox.appendChild(fileChip(f.name, detail, () => {
        attached = attached.filter((x) => x !== f);
        renderAttachments();
      }, f.status));
    });
    el("send").disabled = attached.some((f) => f.status === "uploading");
  }

  function addFiles(list) {
    Array.from(list || []).forEach((file) => {
      if (attached.length >= MAX_FILES) return;
      const item = { name: file.name, status: "uploading", chars: 0, cut: false, id: null, error: "" };
      attached.push(item);
      if (file.size > MAX_FILE_BYTES) {
        Object.assign(item, { status: "error", error: t("גדול מ-6MB") });
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        const data = String(reader.result).split(",")[1] || "";
        call("POST", "/api/upload", { name: file.name, data: data }).then((r) => {
          Object.assign(item, { status: "ready", id: r.id, chars: r.chars, cut: r.cut });
        }).catch((e) => {
          Object.assign(item, { status: "error", error: e.message });
        }).then(renderAttachments);
      };
      reader.onerror = () => { Object.assign(item, { status: "error", error: t("לא נקרא") }); renderAttachments(); };
      reader.readAsDataURL(file);
    });
    renderAttachments();
    if (!isPhone()) input.focus();
  }

  el("attach").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => { addFiles(fileInput.files); fileInput.value = ""; });
  input.addEventListener("paste", (e) => {
    const files = e.clipboardData && e.clipboardData.files;
    if (files && files.length) { e.preventDefault(); addFiles(files); }
  });

  // drag a file anywhere on the chat to attach it
  const chatPane = document.querySelector(".chat");
  const dropHint = el("drop-hint");
  let dragDepth = 0;
  const hasFiles = (e) => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files");
  chatPane.addEventListener("dragenter", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth++;
    dropHint.classList.remove("hidden");
  });
  chatPane.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  chatPane.addEventListener("dragleave", () => {
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) dropHint.classList.add("hidden");
  });
  chatPane.addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    dropHint.classList.add("hidden");
    addFiles(e.dataTransfer.files);
  });
  window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener("drop", (e) => { if (hasFiles(e)) e.preventDefault(); });

  async function send() {
    const text = input.value.trim();
    const files = attached.filter((f) => f.status === "ready");
    if ((!text && !files.length) || busy || !ready) return;
    if (attached.some((f) => f.status === "uploading")) return;
    input.value = "";
    autosize();
    let result;
    try {
      result = await call("POST", "/api/send", { text: text, target: target, model: modelSelect.value,
                                                 project: thread === "general" ? null : thread,
                                                 attachments: files.map((f) => f.id) });
    } catch (e) {
      input.value = text;
      if (e.message !== "login required") addMessage("error", t("שגיאה"), Markdown.escapeHtml(t("ההודעה לא נשלחה: ") + e.message));
      return;
    }
    if (result.accepted) {
      attached = [];
      renderAttachments();
    } else if (result.reason === "busy") {
      input.value = text;
      addMessage("error", t("שגיאה"), t("המערכת עדיין עובדת על ההודעה הקודמת."));
    } else if (result.reason === "attachments expired") {
      input.value = text;
      attached = [];
      renderAttachments();
      addMessage("error", t("שגיאה"), t("הקבצים המצורפים פגו (השרת הופעל מחדש). צרף אותם שוב."));
    } else if (result.reason !== "empty") {
      addMessage("error", t("שגיאה"), Markdown.escapeHtml(result.reason || t("ההודעה לא נשלחה")));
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
  Onboarding.init(call);
  el("open-profile").addEventListener("click", () => { if (ready) Onboarding.open("profile"); });

  // ---------- the "more" menu ----------

  const menu = el("menu");
  const menuButton = el("menu-button");
  function setMenu(open) {
    menu.classList.toggle("hidden", !open);
    menuButton.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      const first = menu.querySelector(".menu-item:not([hidden])");
      if (first && !isPhone()) first.focus();
    }
  }
  menuButton.addEventListener("click", (e) => { e.stopPropagation(); setMenu(menu.classList.contains("hidden")); });
  menu.addEventListener("click", (e) => { if (e.target.closest(".menu-item")) setMenu(false); });
  document.addEventListener("pointerdown", (e) => {
    if (!menu.classList.contains("hidden") && !e.target.closest("#menu, #menu-button")) setMenu(false);
  });
  menu.addEventListener("keydown", (e) => {
    const items = Array.from(menu.querySelectorAll(".menu-item")).filter((b) => b.offsetParent !== null);
    const i = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown") { e.preventDefault(); items[(i + 1) % items.length].focus(); }
    if (e.key === "ArrowUp") { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
    if (e.key === "Escape") { setMenu(false); menuButton.focus(); }
  });

  // ---------- settings (shared by every device) ----------

  const settingsPanel = el("settings-panel");
  const nameInput = el("set-name");
  let settings = { ui_language: I18n.lang, answer_language: "he", display_name: "" };
  let nameTimer = null;

  function renderSettings() {
    settingsPanel.querySelectorAll(".seg").forEach((seg) => {
      seg.querySelectorAll("button").forEach((b) => {
        const on = b.dataset.value === settings[seg.dataset.key];
        b.classList.toggle("active", on);
        b.setAttribute("aria-checked", on ? "true" : "false");
      });
    });
    if (document.activeElement !== nameInput) nameInput.value = settings.display_name || "";
  }

  // Returns false when the page reloads to switch the interface language.
  function applySettings(next) {
    settings = Object.assign({}, settings, next || {});
    I18n.remember(settings.ui_language);
    if (settings.ui_language !== I18n.lang) {
      location.reload();
      return false;
    }
    renderSettings();
    return true;
  }

  async function saveSettings(changes) {
    const status = el("settings-status");
    status.textContent = t("שומר...");
    try {
      const saved = await call("POST", "/api/settings", changes);
      if (applySettings(saved)) {
        status.textContent = t("נשמר");
        setTimeout(() => { if (status.textContent === t("נשמר")) status.textContent = ""; }, 1800);
      }
    } catch (e) {
      status.textContent = t("השמירה נכשלה: ") + e.message;
      renderSettings();
    }
  }

  // ---------- connectors (inside settings) ----------

  const connectorsBox = el("connectors");
  const CONNECTOR_STATUS = {
    connected: ["ok", "מחובר"],
    needs_auth: ["warn", "צריך להתחבר ב-claude.ai"],
    missing: ["off", "לא מחובר"],
    error: ["warn", "שגיאה"],
  };
  let connectorsChecking = false;

  function renderConnectors(data) {
    connectorsBox.innerHTML = "";
    const rows = (data && data.connectors) || [];
    rows.forEach((c) => {
      const row = document.createElement("div");
      row.className = "connector" + (c.supported ? "" : " unsupported");
      const head = document.createElement("div");
      head.className = "connector-head";
      const name = document.createElement("b");
      name.dir = "ltr";
      name.textContent = c.name;
      const [cls, words] = CONNECTOR_STATUS[c.status] || CONNECTOR_STATUS.error;
      const chip = document.createElement("span");
      chip.className = "conn-status " + cls;
      chip.textContent = t(words);
      head.append(name, chip);
      row.appendChild(head);
      const about = document.createElement("div");
      about.className = "connector-about";
      about.textContent = c.supported ? (I18n.lang === "en" ? c.about[1] : c.about[0]) : t("עוד לא זמין לסוכנים");
      row.appendChild(about);
      if (c.supported && c.status === "connected") {
        const agents = document.createElement("div");
        agents.className = "conn-agents";
        agents.setAttribute("role", "group");
        agents.setAttribute("aria-label", t("סוכנים שיכולים להשתמש ב-{name}", { name: c.name }));
        (data.agents || []).forEach((agent) => {
          const on = c.agents.includes(agent);
          const b = document.createElement("button");
          b.type = "button";
          b.className = "conn-agent" + (on ? " on" : "");
          b.style.setProperty("--agent-color", color(agent));
          b.setAttribute("aria-pressed", on ? "true" : "false");
          b.appendChild(avatar(agent, "small"));
          b.appendChild(document.createTextNode(label(agent)));
          b.addEventListener("click", () => {
            b.disabled = true;
            call("POST", "/api/connectors/grant", { name: c.name, agent: agent, allowed: !on })
              .then(renderConnectors)
              .catch((e) => { el("settings-status").textContent = t("השמירה נכשלה: ") + e.message; b.disabled = false; });
          });
          agents.appendChild(b);
        });
        row.appendChild(agents);
      }
      connectorsBox.appendChild(row);
    });
    const time = el("connectors-time");
    time.textContent = "";
    if (data && data.checked_at) {
      const when = document.createElement("span");
      when.className = "ltr";
      when.textContent = data.checked_at.replace("T", " ").slice(0, 16);
      time.append(t("נבדק: "), when);
    } else {
      time.textContent = t("עוד לא נבדק אילו אפליקציות מחוברות.");
    }
  }

  async function refreshConnectors() {
    if (connectorsChecking) return;
    connectorsChecking = true;
    const button = el("connectors-refresh");
    button.disabled = true;
    button.textContent = t("בודק... (עד דקה)");
    try {
      renderConnectors(await call("POST", "/api/connectors/refresh", {}));
    } catch (e) {
      el("connectors-time").textContent = t("הבדיקה נכשלה: ") + e.message;
    } finally {
      connectorsChecking = false;
      button.disabled = false;
      button.textContent = t("בדוק שוב");
    }
  }

  async function loadConnectors() {
    try {
      const data = await call("GET", "/api/connectors");
      renderConnectors(data);
      if (!data.checked_at) refreshConnectors();
    } catch (e) { /* settings still work without it */ }
  }
  el("connectors-refresh").addEventListener("click", refreshConnectors);

  function openSettings() {
    if (!ready) return;
    renderSettings();
    loadConnectors();
    el("settings-status").textContent = "";
    settingsPanel.classList.remove("hidden");
    if (!isPhone()) nameInput.focus();
  }
  const closeSettings = () => settingsPanel.classList.add("hidden");

  settingsPanel.querySelectorAll(".seg button").forEach((b) => {
    b.addEventListener("click", () => {
      const key = b.closest(".seg").dataset.key;
      if (settings[key] === b.dataset.value) return;
      settings[key] = b.dataset.value;
      renderSettings();
      saveSettings({ [key]: b.dataset.value });
    });
  });
  nameInput.addEventListener("input", () => {
    clearTimeout(nameTimer);
    nameTimer = setTimeout(() => saveSettings({ display_name: nameInput.value }), 700);
  });
  el("open-settings").addEventListener("click", openSettings);
  el("settings-close").addEventListener("click", closeSettings);
  el("settings-profile").addEventListener("click", () => { closeSettings(); Onboarding.open("profile"); });
  settingsPanel.addEventListener("click", (e) => { if (e.target === settingsPanel) closeSettings(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !settingsPanel.classList.contains("hidden")) closeSettings(); });
  window.onProfileSaved = () => {
    addMessage("agent", label("manager"), Markdown.escapeHtml(t("הפרופיל נשמר. מעכשיו כל הסוכנים קוראים אותו לפני כל תשובה.")), null, null, "manager");
  };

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
    if (!models.length) return '<p class="muted">' + Markdown.escapeHtml(t("המערכת עוד לא השתמשה במודלים.")) + '</p>';
    const cell = (w, m, key) => ((windows[w] || {})[m] || {})[key] || 0;
    const rows = models.sort().map((m) =>
      "<tr><td>" + Markdown.escapeHtml((MODEL_NAMES[m] ? t(MODEL_NAMES[m]) : m)) + "</td>" +
      '<td class="num">' + cell("5h", m, "calls") + "</td>" +
      '<td class="num">' + cell("7d", m, "calls") + "</td>" +
      '<td class="num">' + Math.round(cell("7d", m, "seconds") / 60) + "m</td></tr>").join("");
    return '<table class="usage-table"><thead><tr><th>' + t("מודל") + '</th><th>' + t("קריאות ב-5 שעות") + '</th><th>' +
      t("קריאות בשבוע") + '</th><th>' + t("זמן בשבוע") + '</th></tr></thead><tbody>' +
      rows + "</tbody></table>";
  }

  async function loadQuota() {
    el("quota-agy").textContent = t("טוען...");
    el("quota-local").innerHTML = "";
    let data;
    try { data = await call("GET", "/api/quota"); } catch (e) { el("quota-agy").textContent = t("שגיאה: ") + e.message; return; }
    el("quota-local").innerHTML = usageTable(data.local.windows);
    const hit = data.local.last_quota_hit;
    const alert = el("quota-alert");
    if (hit) {
      alert.textContent = t("פגיעה אחרונה במכסה: ") + hit.time.replace("T", " ") + " (" + (MODEL_NAMES[hit.model] ? t(MODEL_NAMES[hit.model]) : hit.model) + ")";
      alert.classList.remove("hidden");
    } else {
      alert.classList.add("hidden");
    }
    const agy = data.antigravity;
    el("quota-agy").textContent = agy.text + (agy.hint ? "\n\n" + agy.hint : "");
    el("quota-time").textContent = t("נבדק: ") + data.checked_at.replace("T", " ");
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
      loginError.textContent = byStatus[result.__status] ? t(byStatus[result.__status]) : (result.error || t("הכניסה נכשלה"));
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

  // ---------- earlier conversations of this place (general, a project, or one agent) ----------

  const past = el("past");
  const pastList = el("past-list");
  let pastTimer = null;

  function whenText(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return "";
    const now = new Date();
    const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    const diff = Math.round((day(now) - day(d)) / 86400000);
    const time = d.toLocaleTimeString(I18n.lang === "en" ? "en-GB" : "he-IL", { hour: "2-digit", minute: "2-digit" });
    if (diff === 0) return time;
    if (diff === 1) return t("אתמול");
    if (diff < 7) return d.toLocaleDateString(I18n.lang === "en" ? "en-GB" : "he-IL", { weekday: "long" });
    return d.toLocaleDateString(I18n.lang === "en" ? "en-GB" : "he-IL", { day: "numeric", month: "numeric" });
  }

  function loadPast() {
    clearTimeout(pastTimer);
    pastTimer = setTimeout(async () => {
      const place = thread + "|" + target;
      let data;
      try {
        data = await call("GET", "/api/conversations?thread=" + encodeURIComponent(thread) + "&target=" + encodeURIComponent(target));
      } catch (e) { return; }
      if (place !== thread + "|" + target) return;  // Ron moved on meanwhile
      renderPast(data.conversations || []);
    }, 120);
  }

  function renderPast(list) {
    pastList.innerHTML = "";
    past.classList.toggle("hidden", !list.some((c) => !c.current));
    list.forEach((c) => {
      const li = document.createElement("li");
      li.className = "past-item" + (c.current ? " current" : "");
      const open = document.createElement("button");
      open.type = "button";
      open.className = "past-open";
      if (c.current) open.setAttribute("aria-current", "true");
      const title = document.createElement("span");
      title.className = "past-title";
      title.dir = "auto";
      title.textContent = c.title || t("שיחה בלי כותרת");
      const when = document.createElement("span");
      when.className = "past-when";
      when.textContent = whenText(c.updated);
      open.append(title, when);
      open.addEventListener("click", async () => {
        if (c.current) { showPane("chat"); return; }
        try {
          const r = await call("POST", "/api/conversations/open", { id: c.id });
          renderHistory(r.messages || []);
          showPane("chat");
        } catch (e) { addMessage("error", t("שגיאה"), Markdown.escapeHtml(e.message)); }
      });
      const del = document.createElement("button");
      del.type = "button";
      del.className = "past-delete";
      del.setAttribute("aria-label", t("מחק את השיחה"));
      del.title = t("מחק את השיחה");
      del.textContent = "×";
      del.addEventListener("click", async () => {
        if (del.dataset.armed !== "1") {
          del.dataset.armed = "1";
          del.textContent = t("למחוק?");
          setTimeout(() => { if (del.isConnected) { del.dataset.armed = ""; del.textContent = "×"; } }, 3000);
          return;
        }
        try {
          await call("POST", "/api/conversations/delete", { id: c.id });
          if (c.current) renderHistory([]); else loadPast();
        } catch (e) { addMessage("error", t("שגיאה"), Markdown.escapeHtml(e.message)); }
      });
      li.append(open, del);
      pastList.appendChild(li);
    });
  }

  // New conversation: keeps this one in the list and starts an empty one. Long-term memory stays.
  const newChat = el("new-chat");
  newChat.addEventListener("click", async () => {
    if (!ready || newChat.disabled) return;
    if (!messages.querySelector(".msg")) { input.focus(); return; }
    newChat.disabled = true;
    try {
      await call("POST", "/api/conversation/new", { thread: thread, target: target });
      renderHistory([]);
      input.focus();
    } catch (e) {
      addMessage("error", t("שגיאה"), Markdown.escapeHtml(e.message));
    } finally {
      newChat.disabled = false;
    }
  });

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
    if (state.settings && !applySettings(state.settings)) return;
    let savedTarget = "manager";
    try { savedTarget = localStorage.getItem(TARGET_KEY) || "manager"; } catch (e) { /* default */ }
    target = (state.agents || []).includes(savedTarget) ? savedTarget : "manager";
    fillSelect(modelSelect, state.models, (v) => (v === "auto" ? t("אוטומטי") : v));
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
    const profile = state.profile || {};
    if (!profile.done && !profile.skipped) Onboarding.open("form");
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
