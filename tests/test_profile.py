"""
Tests engine/profile.py (onboarding answers, reading a CV, building and saving the profile) in a temp folder.

    python tests\test_profile.py
"""

import base64
import io
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from engine import memory, profile

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))


class FakeResult:
    def __init__(self, text):
        self.ok, self.text, self.model_key, self.attempts = True, text, "claude-sonnet", []


class FakeRouter:
    def __init__(self):
        self.prompts = []

    def run(self, task, prompt, model=None, on_delta=None):
        self.prompts.append((task, prompt))
        return FakeResult("```markdown\n# Ron\n\n## Portfolio and past work\n- Poker Bank\n```")


def docx_bytes(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml",
                   '<w:document><w:body><w:p><w:r><w:t>' + text + '</w:t></w:r></w:p>'
                   '<w:p><w:r><w:t>Second line &amp; more</w:t></w:r></w:p></w:body></w:document>')
    return buf.getvalue()


def main():
    tmp = Path(tempfile.mkdtemp())
    memory.MEMORY_DIR = tmp
    memory.PROFILE_PATH = tmp / "profile.md"
    profile.ONBOARDING_PATH = tmp / "onboarding.json"
    memory.PROFILE_PATH.write_text("# Ron\n\n## Who\n- Developer\n", encoding="utf-8")

    st = profile.status()
    check("fresh install: onboarding not done", not st["done"] and not st["skipped"] and not st["has_answers"]
          and st["profile_chars"] > 0, str(st))

    profile.save_answers({"who": {"name": "רון"}, "portfolio": {"portfolio_url": "", "projects": [{"name": "Poker Bank"}]}})
    check("answers saved", profile.get()["answers"]["portfolio"]["projects"][0]["name"] == "Poker Bank")

    r = profile.read_document("cv.docx", base64.b64encode(docx_bytes("Built Swipify")).decode())
    text = profile.load()["document_text"]
    check("DOCX read", r["chars"] > 0 and "Built Swipify" in text and "Second line & more" in text, text)

    try:
        profile.read_document("cv.exe", base64.b64encode(b"x").decode())
        check("unknown file type refused", False)
    except profile.ProfileError:
        check("unknown file type refused", True)

    router = FakeRouter()
    draft = profile.compose(router)
    prompt = router.prompts[-1][1]
    check("compose sends answers, CV and current profile", "Poker Bank" in prompt and "Built Swipify" in prompt
          and "## Who" in prompt)
    check("compose strips the code fence", draft["markdown"].startswith("# Ron") and "```" not in draft["markdown"])
    check("compose does not save anything", "Poker Bank" not in memory.profile() and not profile.status()["done"])

    profile.save_profile(draft["markdown"])
    backups = list(tmp.glob("profile.backup-*.md"))
    check("save writes the profile and keeps a backup", "Poker Bank" in memory.profile()
          and len(backups) == 1 and "Developer" in backups[0].read_text(encoding="utf-8"))
    check("onboarding marked done", profile.status()["done"])

    profile.add_fact("Finished Swipify for family use")
    profile.add_fact("Finished Swipify for family use")
    current = memory.profile()
    check("fact added under Updates, once", current.count("Finished Swipify") == 1 and "## עדכונים" in current)
    try:
        profile.add_fact("x" * 400)
        check("long fact refused", False)
    except profile.ProfileError:
        check("long fact refused", True)

    check("bad portfolio link is ignored, not fatal", profile.fetch_portfolio("javascript:alert(1)") == "")

    passed = sum(results)
    print(f"\n{passed}/{len(results)} passed.")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
