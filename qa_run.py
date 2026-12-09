"""
Run the QA agent on one app from the terminal.

    python qa_run.py coach-app            # reuse saved scenarios if they exist
    python qa_run.py coach-app --refresh  # rewrite scenarios from the current code
"""

import argparse
import sys

from engine.qa.pipeline import QARun, list_apps
from engine.router import Router


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("app", nargs="?", help="app id (file name in qa/apps without .yaml)")
    parser.add_argument("--refresh", action="store_true", help="write new scenarios from the code")
    args = parser.parse_args()

    apps = list_apps()
    if not args.app or args.app not in apps:
        print("Apps:", ", ".join(apps) or "(none: add qa/apps/<app>.yaml)")
        return

    def show(stage, phase, label, model="", seconds=0.0, ok=True):
        if phase == "start":
            print(f"> {label} ...", flush=True)
        else:
            print(f"  {'ok' if ok else 'FAILED'} ({seconds}s)", flush=True)

    result = QARun(Router(), args.app, on_step=show, refresh_scenarios=args.refresh).run()
    print()
    print(result.report)
    print(f"\nReport: {result.report_path}\nRun folder: {result.run_dir}")
    if result.stats:
        print(result.stats)


if __name__ == "__main__":
    main()
