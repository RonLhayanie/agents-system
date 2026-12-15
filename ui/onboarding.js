// "Let's get to know you": the owner fills a short form in five steps, the manager turns it into the
// profile every agent reads, and Ron approves it before it is saved. Also the "My profile" editor.
// Talks to /api/profile. Needs window.Markdown and an api(method, path, body) function from app.js.

(function () {
  "use strict";

  const STEPS = [
    {
      id: "who",
      title: "מי אתה",
      intro: "הבסיס. ככה כל סוכן יודע עם מי הוא מדבר.",
      fields: [
        { key: "name", label: "שם" },
        { key: "role", label: "מה אתה עושה", hint: "תפקיד, תחום, כמה זמן אתה בזה" },
        { key: "location", label: "איפה אתה גר ועובד" },
        { key: "education", label: "לימודים והכשרות", area: true },
      ],
    },
    {
      id: "business",
      title: "העסק והתחום",
      intro: "מה אתה מוכר ולמי. מזה היועץ העסקי מתחיל.",
      fields: [
        { key: "services", label: "מה אתה מוכר", hint: "שירותים ומוצרים, במילים שלך", area: true },
        { key: "customers", label: "מי הלקוחות שלך", area: true },
        { key: "expertise", label: "במה אתה הכי חזק", area: true },
        { key: "prices", label: "כמה אתה גובה בדרך כלל", hint: "לפי סוג עבודה, גם אם זה עוד לא קבוע", area: true },
        { key: "tools", label: "כלים וטכנולוגיות שאתה עובד איתם" },
      ],
    },
    {
      id: "portfolio",
      title: "תיק עבודות",
      intro: "מה כבר עשית. בלי זה הסוכנים לא יודעים על מה לבנות.",
      fields: [
        { key: "portfolio_url", label: "קישור לאתר תיק העבודות", ltr: true, placeholder: "https://" },
        { key: "document", type: "document", label: "קורות חיים או תיק עבודות כקובץ", hint: "PDF, DOCX או TXT. המערכת קוראת את הטקסט ומוציאה ממנו את הפרויקטים." },
        { key: "projects", type: "projects", label: "פרויקטים" },
      ],
    },
    {
      id: "goals",
      title: "מטרות",
      intro: "לאן אתה רוצה להגיע. ככה העצות מכוונות למטרה ולא כלליות.",
      fields: [
        { key: "goal_3m", label: "בשלושת החודשים הקרובים", area: true },
        { key: "goal_1y", label: "בשנה הקרובה", area: true },
        { key: "goal_long", label: "בטווח הארוך", area: true },
      ],
    },
    {
      id: "style",
      title: "איך לעבוד איתך",
      intro: "איך אתה רוצה שידברו איתך.",
      fields: [
        { key: "tone", label: "איך לדבר איתך", hint: "למשל: ישיר, קצר, בלי חנופה", area: true },
        { key: "dislikes", label: "מה מעצבן אותך בתשובות", area: true },
        { key: "wants", label: "מה אתה רוצה לקבל", hint: "למשל: תוכנית לפני קוד, קוד מלא ולא קטעים", area: true },
      ],
    },
  ];
  const PROJECT_FIELDS = [
    { key: "name", label: "שם הפרויקט" },
    { key: "what", label: "מה בנית", area: true },
    { key: "link", label: "קישור", ltr: true, placeholder: "https://" },
    { key: "client", label: "לקוח" },
    { key: "price", label: "מחיר" },
    { key: "result", label: "תוצאה", hint: "מה זה נתן ללקוח, מה למדת" },
  ];

  let api = null;
  let root = null;
  let state = { answers: {}, step: 0, mode: "form", document_name: "", document_chars: 0, markdown: "" };
  let saveTimer = null;

  const t = (text, vars) => (window.I18n ? window.I18n.t(text, vars) : text);

  // Every `text` passed here is translated (the Hebrew text is the key); unknown text passes through.
  const h = (tag, attrs, children) => {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (k === "text") node.textContent = t(v);
      else if (k === "class") node.className = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? "" : v);
    });
    (children || []).forEach((c) => c && node.appendChild(c));
    return node;
  };

  function stepAnswers(id) {
    if (!state.answers[id] || typeof state.answers[id] !== "object") state.answers[id] = {};
    return state.answers[id];
  }

  function queueSave() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(saveNow, 600);
  }
  function saveNow() {
    clearTimeout(saveTimer);
    return api("POST", "/api/profile/answers", { answers: state.answers }).catch(() => {});
  }

  // ---------- fields ----------

  function input(field, value, onChange) {
    const id = "ob-" + Math.random().toString(36).slice(2, 8);
    const control = field.area
      ? h("textarea", { id: id, rows: 3, dir: field.ltr ? "ltr" : "auto", placeholder: field.placeholder || "" })
      : h("input", { id: id, type: "text", dir: field.ltr ? "ltr" : "auto", placeholder: field.placeholder || "" });
    control.value = value || "";
    control.addEventListener("input", () => onChange(control.value));
    return h("label", { class: "ob-field", for: id }, [
      h("span", { class: "ob-label", text: field.label }),
      field.hint ? h("span", { class: "ob-hint", text: field.hint }) : null,
      control,
    ]);
  }

  function documentField(field) {
    const status = h("span", { class: "ob-doc-status", text: state.document_name
      ? t("נקרא: {name} ({n} תווים)", { name: state.document_name, n: state.document_chars.toLocaleString() }) : "" });
    const picker = h("input", { type: "file", accept: ".pdf,.docx,.txt,.md", class: "ob-file" });
    picker.addEventListener("change", () => {
      const file = picker.files && picker.files[0];
      if (!file) return;
      if (file.size > 6000000) { status.textContent = t("הקובץ גדול מ-6MB."); return; }
      status.textContent = t("קורא את {name}...", { name: file.name });
      const reader = new FileReader();
      reader.onload = () => {
        const data = String(reader.result).split(",")[1] || "";
        api("POST", "/api/profile/document", { name: file.name, data: data }).then((r) => {
          if (r.error) { status.textContent = r.error; return; }
          state.document_name = r.name;
          state.document_chars = r.chars;
          status.textContent = t("נקרא: {name} ({n} תווים)", { name: r.name, n: r.chars.toLocaleString() }) +
            (r.cut ? t(", נחתך לחלק הראשון") : "");
        }).catch((e) => { status.textContent = t("ההעלאה נכשלה: ") + e.message; });
      };
      reader.onerror = () => { status.textContent = t("לא הצלחתי לקרוא את הקובץ."); };
      reader.readAsDataURL(file);
    });
    const button = h("button", { type: "button", class: "tool", text: "בחר קובץ", onclick: () => picker.click() });
    return h("div", { class: "ob-field" }, [
      h("span", { class: "ob-label", text: field.label }),
      h("span", { class: "ob-hint", text: field.hint }),
      h("div", { class: "ob-doc" }, [button, status, picker]),
    ]);
  }

  function projectsField(answers) {
    if (!Array.isArray(answers.projects)) answers.projects = [];
    const list = h("div", { class: "ob-projects" });
    function draw() {
      list.innerHTML = "";
      answers.projects.forEach((project, index) => {
        const card = h("div", { class: "ob-project" }, [
          h("div", { class: "ob-project-head" }, [
            h("b", { text: project.name ? project.name : t("פרויקט {n}", { n: index + 1 }) }),
            h("button", { type: "button", class: "tool ob-remove", text: "הסר", onclick: () => {
              answers.projects.splice(index, 1); queueSave(); draw();
            } }),
          ]),
        ]);
        const grid = h("div", { class: "ob-project-grid" });
        PROJECT_FIELDS.forEach((f) => grid.appendChild(input(f, project[f.key], (v) => {
          project[f.key] = v;
          if (f.key === "name") card.querySelector(".ob-project-head b").textContent = v || t("פרויקט {n}", { n: index + 1 });
          queueSave();
        })));
        card.appendChild(grid);
        list.appendChild(card);
      });
    }
    draw();
    const add = h("button", { type: "button", class: "tool ob-add", text: "+ הוסף פרויקט", onclick: () => {
      answers.projects.push({});
      queueSave();
      draw();
      const cards = list.querySelectorAll(".ob-project");
      const last = cards[cards.length - 1];
      if (last) { last.scrollIntoView({ behavior: "smooth", block: "center" }); last.querySelector("input").focus(); }
    } });
    return h("div", { class: "ob-field" }, [
      h("span", { class: "ob-label", text: "פרויקטים" }),
      h("span", { class: "ob-hint", text: "כל פרויקט שעשית: אתרים, בוטים, אפליקציות, גם של לימודים. אם יש לך אתר תיק עבודות או קובץ, אפשר להוסיף כאן רק מה שחסר שם." }),
      list,
      add,
    ]);
  }

  // ---------- screens ----------

  function progress() {
    const bar = h("ol", { class: "ob-steps" });
    STEPS.forEach((s, i) => {
      const li = h("li", { class: i === state.step ? "current" : (i < state.step ? "done" : "") }, [
        h("button", { type: "button", text: s.title, onclick: () => { saveNow(); state.mode = "form"; state.step = i; draw(); } }),
      ]);
      bar.appendChild(li);
    });
    bar.appendChild(h("li", { class: state.mode === "review" ? "current" : "" }, [
      h("button", { type: "button", text: "סיכום", onclick: () => { saveNow().then(review); } }),
    ]));
    return bar;
  }

  function formScreen() {
    const step = STEPS[state.step];
    const answers = stepAnswers(step.id);
    const body = h("div", { class: "ob-body" }, [
      h("h2", { text: step.title }),
      h("p", { class: "ob-intro", text: step.intro }),
    ]);
    step.fields.forEach((f) => {
      if (f.type === "document") body.appendChild(documentField(f));
      else if (f.type === "projects") body.appendChild(projectsField(answers));
      else body.appendChild(input(f, answers[f.key], (v) => { answers[f.key] = v; queueSave(); }));
    });
    body.appendChild(input({ key: "more", label: "עוד משהו שכדאי שנדע", area: true }, answers.more,
      (v) => { answers.more = v; queueSave(); }));
    const last = state.step === STEPS.length - 1;
    const nav = h("div", { class: "ob-nav" }, [
      state.step > 0 ? h("button", { type: "button", class: "tool", text: "הקודם", onclick: () => { saveNow(); state.step--; draw(); } }) : h("span"),
      h("span", { class: "ob-count", text: t("שלב {n} מתוך {total}", { n: state.step + 1, total: STEPS.length }) }),
      h("button", { type: "button", class: "primary", text: last ? "לסיכום" : "הבא", onclick: () => {
        saveNow();
        if (last) review(); else { state.step++; draw(); }
      } }),
    ]);
    return [body, nav];
  }

  let reviewRun = 0;

  async function review() {
    const run = ++reviewRun;
    state.mode = "review";
    draw();
    const body = root.querySelector(".ob-body");
    body.innerHTML = "";
    body.append(
      h("h2", { text: "הפרופיל שלך" }),
      h("p", { class: "ob-intro", text: "המנהל מסדר את מה שכתבת לפרופיל אחד. כל הסוכנים יקראו אותו לפני כל תשובה." }),
      h("div", { class: "ob-working" }, [h("span", { class: "wave" }, [h("i"), h("i"), h("i")]),
        h("span", { text: "בונה את הפרופיל. זה לוקח בערך דקה, כולל קריאה של אתר תיק העבודות." })]),
    );
    let result;
    try {
      result = await api("POST", "/api/profile/compose", {});
    } catch (e) {
      result = { error: e.message };
    }
    if (run !== reviewRun || state.mode !== "review" || root.classList.contains("hidden")) return;  // Ron moved on
    if (result.error) { showEditor(state.markdown, t("הבנייה נכשלה: ") + result.error + " " + t("אפשר לערוך את הפרופיל הקיים ידנית, או לנסות שוב.")); return; }
    const note = result.portfolio_url
      ? (result.portfolio_read ? t("קראתי גם את {url}.", { url: result.portfolio_url })
                               : t("לא הצלחתי לקרוא את {url}, אז הוא לא נכלל.", { url: result.portfolio_url }))
      : "";
    showEditor(result.markdown, t("עבור על זה ותתקן מה שלא מדויק. שום דבר לא נשמר עד שתלחץ שמור.") + " " + note);
  }

  function showEditor(markdown, message) {
    state.mode = "review";
    const body = root.querySelector(".ob-body");
    body.innerHTML = "";
    const area = h("textarea", { class: "ob-editor", dir: "auto", spellcheck: "false" });
    area.value = markdown || "";
    const preview = h("div", { class: "ob-preview bubble" });
    const tabs = h("div", { class: "ob-tabs" });
    const show = (which) => {
      area.classList.toggle("hidden", which !== "edit");
      preview.classList.toggle("hidden", which !== "view");
      if (which === "view") Markdown.renderInto(preview, area.value);
      tabs.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.tab === which));
    };
    tabs.append(
      h("button", { type: "button", "data-tab": "view", text: "תצוגה", onclick: () => show("view") }),
      h("button", { type: "button", "data-tab": "edit", text: "עריכה", onclick: () => show("edit") }),
    );
    const status = h("p", { class: "ob-intro" });
    status.textContent = message || "";
    body.append(h("h2", { text: "הפרופיל שלך" }), status, tabs, preview, area);
    show(markdown ? "view" : "edit");
    const nav = root.querySelector(".ob-nav");
    nav.innerHTML = "";
    const save = h("button", { type: "button", class: "primary", text: "שמור את הפרופיל", onclick: async () => {
      save.disabled = true;
      save.textContent = t("שומר...");
      const r = await api("POST", "/api/profile/save", { markdown: area.value }).catch((e) => ({ error: e.message }));
      if (r.error) { status.textContent = r.error; save.disabled = false; save.textContent = t("שמור את הפרופיל"); return; }
      state.markdown = area.value;
      close();
      if (window.onProfileSaved) window.onProfileSaved();
    } });
    nav.append(
      h("button", { type: "button", class: "tool", text: "חזרה לטופס", onclick: () => { reviewRun++; state.mode = "form"; draw(); } }),
      h("span"),
      save,
    );
  }

  function draw() {
    root.innerHTML = "";
    const head = h("div", { class: "ob-head" }, [
      h("div", { class: "ob-title" }, [
        h("b", { text: "בוא נכיר" }),
        h("span", { text: "כמה דקות עכשיו, וכל סוכן יכיר אותך מהתשובה הראשונה" }),
      ]),
      h("button", { type: "button", class: "tool", text: "אחר כך", onclick: () => {
        saveNow();
        api("POST", "/api/profile/skip", {}).catch(() => {});
        close();
      } }),
    ]);
    const panel = h("div", { class: "panel ob-panel" }, [head, progress()]);
    if (state.mode === "form") formScreen().forEach((n) => panel.appendChild(n));
    else panel.append(h("div", { class: "ob-body" }), h("div", { class: "ob-nav" }));
    root.appendChild(panel);
    const first = panel.querySelector(".ob-body input, .ob-body textarea");
    if (first && state.mode === "form" && !matchMedia("(max-width: 760px)").matches) first.focus();
  }

  function close() {
    clearTimeout(saveTimer);
    root.classList.add("hidden");
  }

  async function open(mode) {
    root = document.getElementById("onboarding");
    const data = await api("GET", "/api/profile").catch(() => null);
    if (!data) return;
    state.answers = data.answers || {};
    state.document_name = data.document_name || "";
    state.document_chars = data.document_chars || 0;
    state.markdown = data.markdown || "";
    root.classList.remove("hidden");
    if (mode === "profile") {
      state.mode = "review";
      draw();
      showEditor(state.markdown, t("זה הפרופיל שכל הסוכנים קוראים. אפשר לערוך אותו כאן, או לעבור שוב על ההיכרות."));
      root.querySelector(".ob-nav button").textContent = t("לטופס ההיכרות");
    } else {
      state.mode = "form";
      state.step = 0;
      draw();
    }
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && root && !root.classList.contains("hidden")) { saveNow(); close(); }
  });

  window.Onboarding = {
    init: (apiFn) => { api = apiFn; },
    open: open,
    steps: STEPS,
  };
})();
