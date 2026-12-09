// Minimal, safe Markdown renderer for agent answers.
// All input is HTML-escaped first; only the constructs below are turned back into markup.
// Supported: fenced code, inline code, headers (#..###), bold, italics, bullet and numbered lists,
// links [text](http...) and bare http(s) URLs, horizontal rules, paragraphs.

(function (global) {
  "use strict";

  if (typeof window !== "undefined") {
    window.__errors = [];
    window.addEventListener("error", function (e) { window.__errors.push(String(e.message)); });
  }

  function escapeHtml(text) {
    return text
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function inline(text) {
    // text is already escaped
    const codes = [];
    text = text.replace(/`([^`]+)`/g, function (_, code) {
      codes.push(code);
      return "\u0000" + (codes.length - 1) + "\u0000";
    });
    // Links in a single pass, so generated markup is never scanned again.
    // URL characters exclude whitespace, quotes, angle brackets and parentheses.
    text = text.replace(
      /\[([^\]]+)\]\((https?:\/\/[^\s()"'<>]+)\)|(^|[\s(])(https?:\/\/[^\s()"'<>]+)/g,
      function (_, label, url, lead, bare) {
        if (url) return '<a href="' + url + '" data-external="1">' + label + "</a>";
        return lead + '<a href="' + bare + '" data-external="1" dir="ltr">' + bare + "</a>";
      }
    );
    text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>");
    text = text.replace(/\u0000(\d+)\u0000/g, function (_, i) {
      return '<code dir="ltr">' + codes[Number(i)] + "</code>";
    });
    return text;
  }

  function render(source) {
    const lines = escapeHtml(String(source || "")).replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let paragraph = [];
    let list = null; // {type: "ul"|"ol", items: []}

    function flushParagraph() {
      if (paragraph.length) {
        out.push('<p dir="auto">' + inline(paragraph.join("<br>")) + "</p>");
        paragraph = [];
      }
    }
    function flushList() {
      if (list) {
        // dir="auto" on a list ignores its items (they carry their own dir), so decide from the text itself.
        const dir = /[\u0590-\u05FF]/.test(list.items.join(" ")) ? "rtl" : "ltr";
        out.push("<" + list.type + ' dir="' + dir + '">' +
          list.items.map(function (i) { return '<li dir="auto">' + inline(i) + "</li>"; }).join("") +
          "</" + list.type + ">");
        list = null;
      }
    }

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];

      const fence = line.match(/^\s*```(\w*)\s*$/);
      if (fence) {
        flushParagraph(); flushList();
        const code = [];
        i++;
        while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
          code.push(lines[i]);
          i++;
        }
        out.push('<pre dir="ltr"><code>' + code.join("\n") + "</code></pre>");
        continue;
      }

      if (/^\s*$/.test(line)) { flushParagraph(); flushList(); continue; }

      const header = line.match(/^(#{1,3})\s+(.*)$/);
      if (header) {
        flushParagraph(); flushList();
        const level = header[1].length + 2; // # -> h3, ## -> h4, ### -> h5
        out.push("<h" + level + ' dir="auto">' + inline(header[2]) + "</h" + level + ">");
        continue;
      }

      if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) { flushParagraph(); flushList(); out.push("<hr>"); continue; }

      const bullet = line.match(/^\s*[-*•]\s+(.*)$/);
      const numbered = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (bullet || numbered) {
        flushParagraph();
        const type = bullet ? "ul" : "ol";
        if (!list || list.type !== type) { flushList(); list = { type: type, items: [] }; }
        list.items.push((bullet || numbered)[1]);
        continue;
      }

      flushList();
      paragraph.push(line);
    }
    flushParagraph();
    flushList();
    return out.join("\n");
  }

  global.Markdown = { render: render, escapeHtml: escapeHtml };
  if (typeof module !== "undefined") { module.exports = global.Markdown; }
})(typeof window !== "undefined" ? window : globalThis);
