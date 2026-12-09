"""
Step 5 UI check: opens the real window for about a minute, inspects the page, sends one real
question through the UI (cheap model), then closes the window. Results go to stdout.

    python tests\test_window.py
"""

import sys as _sys
from pathlib import Path as _Path

_sys.path.insert(0, str(_Path(__file__).resolve().parent.parent))

import json
import sys
import time

import webview

from app import DesktopApi, launch_url

READY_TIMEOUT = 30
ANSWER_TIMEOUT = 180
results = []


def report(name, passed, detail=""):
    print(f"[{'PASS' if passed else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""), flush=True)
    results.append(passed)


def js(window, code):
    return window.evaluate_js(code)


def wait_for(window, code, timeout):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if js(window, code):
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def checks(window):
    try:
        report("page loaded and API connected", wait_for(window, "window.__ready === true", READY_TIMEOUT))

        nodes = js(window, "JSON.stringify(window.__test.nodes())")
        nodes = json.loads(nodes) if nodes else []
        report("map has manager and all agents", "manager" in nodes and len(nodes) >= 5, ", ".join(nodes))

        targets = json.loads(js(window, "JSON.stringify(window.__test.targets())") or "[]")
        report("target selector filled", targets[:1] == ["manager"], ", ".join(targets))

        escaped = js(window, "window.__test.render('<img src=x onerror=alert(1)>')")
        report("markdown escapes HTML", "<img" not in (escaped or ""), escaped)

        js(window, """
            window.onEngineEvent('turn_started', {});
            window.onEngineEvent('step', {agent:'manager', role:'routing', model:null, duration:0, ok:true, note:'', phase:'start'});
            window.onEngineEvent('step', {agent:'manager', role:'routing', model:'gemini-fast', duration:1.2, ok:true, note:'agent -> strategist', phase:'done'});
            window.onEngineEvent('step', {agent:'strategist', role:'lead', model:null, duration:0, ok:true, note:'', phase:'start'});
        """)
        working = js(window, "document.querySelector('[data-agent=strategist]').getAttribute('class')")
        report("map node pulses while working", "working" in (working or ""), working)
        js(window, """
            window.onEngineEvent('step', {agent:'strategist', role:'lead', model:'claude-opus', duration:12.5, ok:true, note:'', phase:'done'});
            window.onEngineEvent('answer', {speaker:'strategist', model:'claude-opus', text:'**בדיקה** של תצוגה\\n- פריט אחד\\n- פריט שני', saved_ideas:['x.md'], decisions:[], lessons:[], warning:''});
            window.onEngineEvent('turn_finished', {});
        """)
        report("simulated answer rendered", bool(js(window, "!!document.querySelector('.msg.agent strong')")))
        report("step log shows steps", (js(window, "document.querySelectorAll('#steps li').length") or 0) >= 2)

        before = js(window, "document.querySelectorAll('.msg.agent').length") or 0
        js(window, """
            document.getElementById('model').value = 'auto';
            document.getElementById('target').value = 'manager';
            document.getElementById('input').value = 'מה זה JSON? משפט אחד.';
            document.getElementById('composer').requestSubmit();
        """)
        got = wait_for(window, f"document.querySelectorAll('.msg.agent').length > {before} && !document.getElementById('send').disabled", ANSWER_TIMEOUT)
        last = js(window, "(document.querySelectorAll('.msg.agent .bubble') || []).length ? Array.from(document.querySelectorAll('.msg.agent .bubble')).pop().innerText : ''")
        report("real question answered through the UI", got and bool(last), (last or "")[:120])

        errors = json.loads(js(window, "JSON.stringify(window.__errors || [])") or "[]")
        report("no JavaScript errors", not errors, "; ".join(errors))
    except Exception as exc:
        report("UI test crashed", False, repr(exc))
    finally:
        print(f"\n{sum(results)}/{len(results)} passed", flush=True)
        time.sleep(1)
        window.destroy()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    window = webview.create_window("Agents test", url=launch_url(), js_api=DesktopApi(),
                                   width=1320, height=860, text_select=True)
    webview.start(checks, window)


if __name__ == "__main__":
    main()
