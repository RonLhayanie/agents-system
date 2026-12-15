// Minimal, safe Markdown renderer for agent answers.
// All input is HTML-escaped first; only the constructs below are turned back into markup.
// Supported: fenced code, inline code, headers (#..###), bold, italics, bullet and numbered lists,
// tables, links [text](http...) and bare http(s) URLs, horizontal rules, paragraphs.
// isolate(element) fixes mixed Hebrew/English lines after rendering (see below).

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

  const HEBREW = /[\u0590-\u05FF]/;
  const dirOf = function (text) { return HEBREW.test(text) ? "rtl" : "ltr"; };

  function cells(line) {
    return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(function (c) { return c.trim(); });
  }
  const isTableRow = function (line) { return /^\s*\|.*\|\s*$/.test(line); };
  const isTableRule = function (line) { return /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line); };

  function render(source) {
    const lines = escapeHtml(String(source || "")).replace(/\r\n/g, "\n").split("\n");
    const out = [];
    let paragraph = [];
    let list = null; // {type: "ul"|"ol", items: []}

    function flushParagraph() {
      if (paragraph.length) {
        out.push('<p dir="' + dirOf(paragraph.join(" ")) + '">' + inline(paragraph.join("<br>")) + "</p>");
        paragraph = [];
      }
    }
    function flushList() {
      if (list) {
        // dir="auto" on a list ignores its items (they carry their own dir), so decide from the text itself.
        const dir = /[\u0590-\u05FF]/.test(list.items.join(" ")) ? "rtl" : "ltr";
        out.push("<" + list.type + ' dir="' + dir + '">' +
          list.items.map(function (i) { return '<li dir="' + dirOf(i) + '">' + inline(i) + "</li>"; }).join("") +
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
        out.push("<h" + level + ' dir="' + dirOf(header[2]) + '">' + inline(header[2]) + "</h" + level + ">");
        continue;
      }

      if (isTableRow(line) && i + 1 < lines.length && isTableRule(lines[i + 1])) {
        flushParagraph(); flushList();
        const head = cells(line);
        const rows = [];
        i += 2;
        while (i < lines.length && isTableRow(lines[i])) { rows.push(cells(lines[i])); i++; }
        i--;
        const all = head.concat.apply(head, rows).join(" ");
        const cell = function (tag, text) { return "<" + tag + ' dir="' + dirOf(text) + '">' + inline(text) + "</" + tag + ">"; };
        out.push('<div class="table-wrap"><table dir="' + dirOf(all) + '"><thead><tr>' +
          head.map(function (c) { return cell("th", c); }).join("") + "</tr></thead><tbody>" +
          rows.map(function (r) {
            const padded = head.map(function (_, k) { return r[k] || ""; });
            return "<tr>" + padded.map(function (c) { return cell("td", c); }).join("") + "</tr>";
          }).join("") + "</tbody></table></div>");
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

  // In a right-to-left line, the browser places English words and numbers by bidi rules, so
  // "1,000–2,500 ₪" can come out as "2,500–1,000" and "WordPress," can jump to the other side of
  // the sentence. Each run of English or numbers gets its own isolated left-to-right span, so it
  // stays readable and does not move the Hebrew around it.
  const LTR_RUN = /[A-Za-z0-9][A-Za-z0-9 .,:\/_\-–+%$@#&'=]*[A-Za-z0-9%]|[A-Za-z0-9]+/g;
  const SKIP = { CODE: 1, PRE: 1, A: 1, SCRIPT: 1, STYLE: 1 };

  function isolate(root) {
    if (!root || typeof document === "undefined" || !HEBREW.test(root.textContent)) return root;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        for (let p = node.parentNode; p && p !== root; p = p.parentNode) {
          if (SKIP[p.nodeName] || (p.classList && p.classList.contains("ltr"))) return NodeFilter.FILTER_REJECT;
        }
        return /[A-Za-z0-9]/.test(node.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT;
      },
    });
    const targets = [];
    while (walker.nextNode()) targets.push(walker.currentNode);
    targets.forEach(function (node) {
      const text = node.nodeValue;
      const frag = document.createDocumentFragment();
      let last = 0;
      text.replace(LTR_RUN, function (match, offset) {
        if (offset > last) frag.appendChild(document.createTextNode(text.slice(last, offset)));
        const span = document.createElement("span");
        span.className = "ltr";
        span.dir = "ltr";
        span.textContent = match;
        frag.appendChild(span);
        last = offset + match.length;
        return match;
      });
      if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
      node.parentNode.replaceChild(frag, node);
    });
    return root;
  }

  function renderInto(element, source) {
    element.innerHTML = render(source);
    return isolate(element);
  }

  global.Markdown = { render: render, renderInto: renderInto, isolate: isolate, escapeHtml: escapeHtml };
  if (typeof module !== "undefined") { module.exports = global.Markdown; }
})(typeof window !== "undefined" ? window : globalThis);
