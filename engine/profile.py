"""
The owner's profile: the onboarding form, building memory/profile.md from it, and small updates later.

Every agent reads memory/profile.md (see engine/agent.py). The onboarding answers are kept separately in
memory/onboarding.json so the form can be reopened and edited; profile.md is what the agents see.
Nothing is written to profile.md without Ron approving it in the UI.
"""

import html
import json
import re
import urllib.request
from datetime import date, datetime

from engine import documents, memory
from engine.settings import tr, with_language

ONBOARDING_PATH = memory.MEMORY_DIR / "onboarding.json"
UPDATES_HEADING = "## עדכונים"
OLD_UPDATES_HEADING = "## Updates"
MAX_ANSWERS_CHARS = 60_000
MAX_DOCUMENT_CHARS = 20_000
MAX_PORTFOLIO_CHARS = 15_000
MAX_FACT_CHARS = 300
FETCH_TIMEOUT_SECONDS = 12

COMPOSE_PROMPT = """\
You maintain the profile file that every agent in Ron's personal agent system reads before answering him.
Write the complete new profile as Markdown, in Hebrew, from the sources below. Ron reads and edits this
file himself, so it must be natural Hebrew. Keep names of projects, products, companies and technologies
as they are (for example Poker Bank, WordPress, Next.js).

Rules:
- Use only facts found in the sources. Never invent projects, clients, prices or dates.
- Keep every fact from the current profile that the new answers do not contradict. When they contradict,
  the new answers win.
- Keep it compact: short bullet points, no filler, no praise.
- List every portfolio project with what was built, the link, the client, the price and the result,
  whichever of those are known.
- Keep the updates section of the current profile ("## עדכונים" or "## Updates"), if there is one, at the
  end, translated to Hebrew under the heading "## עדכונים".
- No long dashes. Use commas, periods or colons instead.

Use these sections, in this order (skip a section only if there is nothing for it):
# <name>
## מי אני
## העסק והמומחיות
## תיק עבודות ופרויקטים
## מטרות
## איך לעבוד איתי
## עדכונים

Current profile:
{current}

Onboarding answers (JSON, written by Ron, mostly in Hebrew):
{answers}

Text extracted from his CV or portfolio document:
{document}

Text from his portfolio website ({portfolio_url}):
{portfolio}

Reply with the Markdown file only."""


class ProfileError(Exception):
    """A problem to show Ron as is (Hebrew)."""


# ---------- onboarding state ----------

def load():
    if not ONBOARDING_PATH.exists():
        return {"answers": {}, "done": False, "document_text": "", "document_name": ""}
    try:
        data = json.loads(ONBOARDING_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("answers", {})
    data.setdefault("done", False)
    data.setdefault("document_text", "")
    data.setdefault("document_name", "")
    return data


def _write(data):
    memory.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    data["updated"] = datetime.now().isoformat(timespec="seconds")
    tmp = ONBOARDING_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(ONBOARDING_PATH)


def status():
    data = load()
    return {
        "done": bool(data.get("done")),
        "skipped": bool(data.get("skipped")),
        "has_answers": bool(data.get("answers")),
        "document_name": data.get("document_name", ""),
        "profile_chars": len(memory.profile()),
    }


def save_answers(answers):
    if not isinstance(answers, dict):
        raise ProfileError(tr("התשובות לא בפורמט הנכון.", "The answers are not in the right format."))
    if len(json.dumps(answers, ensure_ascii=False)) > MAX_ANSWERS_CHARS:
        raise ProfileError(tr("התשובות ארוכות מדי. תקצר קצת את הטקסטים החופשיים.", "The answers are too long. Shorten the free-text fields a little."))
    data = load()
    data["answers"] = answers
    _write(data)
    return {"saved": True}


def skip():
    """Ron chose to fill it later: don't open the form by itself again."""
    data = load()
    data["skipped"] = datetime.now().isoformat(timespec="seconds")
    _write(data)
    return {"saved": True}


# ---------- CV / portfolio document ----------

def read_document(name, data_b64):
    name = (name or "").strip()
    try:
        text = documents.read_upload(name, data_b64)
    except documents.DocumentError as exc:
        raise ProfileError(str(exc))
    data = load()
    data["document_text"] = text[:MAX_DOCUMENT_CHARS]
    data["document_name"] = name
    _write(data)
    return {"name": name, "chars": len(data["document_text"]), "cut": len(text) > MAX_DOCUMENT_CHARS}


# ---------- portfolio website ----------

def fetch_portfolio(url):
    """Visible text of the portfolio page, or "" when it cannot be read (the profile is built anyway)."""
    if not isinstance(url, str) or not re.match(r"^https?://[^\s]+$", url.strip()):
        return ""
    try:
        req = urllib.request.Request(url.strip(), headers={"User-Agent": "Mozilla/5.0 (agents-system profile)"})
        with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT_SECONDS) as resp:
            body = resp.read(600_000).decode(resp.headers.get_content_charset() or "utf-8", errors="replace")
    except Exception:
        return ""
    body = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", body)
    links = re.findall(r'(?i)href="(https?://[^"]+)"', body)
    text = html.unescape(re.sub(r"<[^>]+>", " ", body))
    text = re.sub(r"\s+", " ", text).strip()
    if links:
        text += "\n\nLinks on the page:\n" + "\n".join(dict.fromkeys(links))
    return text[:MAX_PORTFOLIO_CHARS]


# ---------- building and saving the profile ----------

def compose(router):
    """Draft the new profile.md from the answers. Not saved: Ron reviews it first."""
    data = load()
    answers = data.get("answers") or {}
    if not answers and not data.get("document_text"):
        raise ProfileError(tr("אין עדיין תשובות. תמלא לפחות שלב אחד.", "No answers yet. Fill in at least one step."))
    url = ""
    portfolio = answers.get("portfolio") if isinstance(answers.get("portfolio"), dict) else {}
    if portfolio:
        url = str(portfolio.get("portfolio_url") or "")
    site = fetch_portfolio(url)
    prompt = with_language(COMPOSE_PROMPT.format(
        current=memory.profile() or "(empty)",
        answers=json.dumps(answers, ensure_ascii=False, indent=1),
        document=data.get("document_text") or "(none)",
        portfolio_url=url or "no link",
        portfolio=site or ("(could not read the page)" if url else "(none)"),
    ))
    result = router.run("write_text", prompt)
    if not result.ok or not result.text.strip():
        raise ProfileError(tr("בניית הפרופיל נכשלה. נסה שוב בעוד רגע.", "Building the profile failed. Try again in a moment."))
    text = result.text.strip()
    fence = re.match(r"^```(?:markdown|md)?\s*\n(.*)\n```\s*$", text, re.S)
    if fence:
        text = fence.group(1).strip()
    return {"markdown": text, "model": result.model_key, "portfolio_read": bool(site), "portfolio_url": url}


def save_profile(markdown_text):
    text = (markdown_text or "").strip()
    if len(text) < 20:
        raise ProfileError(tr("הפרופיל ריק מדי.", "The profile is too empty."))
    if len(text) > 40_000:
        raise ProfileError(tr("הפרופיל ארוך מדי (מעל 40,000 תווים). תקצר אותו.", "The profile is too long (over 40,000 characters). Shorten it."))
    memory.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    current = memory.profile()
    if current.strip():
        backup = memory.MEMORY_DIR / f"profile.backup-{date.today().isoformat()}.md"
        if not backup.exists():
            backup.write_text(current, encoding="utf-8")
    memory.PROFILE_PATH.write_text(text + "\n", encoding="utf-8")
    data = load()
    data["done"] = True
    _write(data)
    return {"saved": True, "chars": len(text)}


def add_fact(fact):
    """One line an agent suggested and Ron approved, appended under ## Updates."""
    fact = " ".join(str(fact or "").split())
    if not fact:
        raise ProfileError(tr("אין מה להוסיף.", "Nothing to add."))
    if len(fact) > MAX_FACT_CHARS:
        raise ProfileError(tr("השורה ארוכה מדי.", "The line is too long."))
    current = memory.profile().rstrip()
    if fact.lower() in current.lower():
        return {"added": False, "reason": "already there"}
    line = f"- {fact} ({date.today().isoformat()})"
    if UPDATES_HEADING in current or OLD_UPDATES_HEADING in current:
        current = current + "\n" + line
    else:
        current = (current + "\n\n" if current else "") + UPDATES_HEADING + "\n" + line
    memory.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    memory.PROFILE_PATH.write_text(current + "\n", encoding="utf-8")
    return {"added": True}


def get():
    data = load()
    return {
        "answers": data.get("answers") or {},
        "done": bool(data.get("done")),
        "skipped": bool(data.get("skipped")),
        "document_name": data.get("document_name", ""),
        "document_chars": len(data.get("document_text") or ""),
        "markdown": memory.profile(),
    }
