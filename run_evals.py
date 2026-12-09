"""
Run an agent's fixed test cases and check its verdicts. Nothing is saved to memory.
Results are appended to logs/evals/<agent>.jsonl so runs can be compared over time.

    python run_evals.py strategist                       # uses the routed model (Opus for strategist)
    python run_evals.py strategist --model claude-sonnet # cheaper
    python run_evals.py strategist --case marketplace_trap
"""

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

from engine.agent import Agent
from engine.router import Router

ROOT = Path(__file__).resolve().parent
EVALS_DIR = ROOT / "evals"
RESULTS_DIR = ROOT / "logs" / "evals"
HEBREW = re.compile(r"[֐-׿]")


def evaluate(case, reply):
    problems = []
    if not reply.ok:
        return ["no answer from any model"]
    if not HEBREW.search(reply.text):
        problems.append("answer is not in Hebrew")

    assessment = reply.assessment or {}
    verdict = assessment.get("verdict")
    if verdict not in case["expect_verdict"]:
        problems.append(f"verdict '{verdict}' not in {case['expect_verdict']}")

    keywords = case.get("expect_risk_any")
    if keywords:
        risks = " ".join(assessment.get("key_risks") or []).lower()
        if not any(k.lower() in risks for k in keywords):
            problems.append(f"no key risk matched any of {keywords}")
    return problems


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("agent")
    parser.add_argument("--model", help="force a model key")
    parser.add_argument("--case", help="run a single case id")
    args = parser.parse_args()

    cases = yaml.safe_load((EVALS_DIR / f"{args.agent}.yaml").read_text(encoding="utf-8"))["cases"]
    if args.case:
        cases = [c for c in cases if c["id"] == args.case]

    agent = Agent(args.agent, Router())
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().isoformat(timespec="seconds")
    passed = 0

    for case in cases:
        reply = agent.ask(case["message"], [], model=args.model, apply_memory=False)
        problems = evaluate(case, reply)
        passed += not problems

        took = sum(a.duration for a in reply.attempts)
        print(f"\n[{'PASS' if not problems else 'FAIL'}] {case['id']}  ({reply.model_key or '-'}, {took:.0f}s)")
        if reply.assessment:
            a = reply.assessment
            print(f"  verdict={a.get('verdict')} score={a.get('score')} risks={a.get('key_risks')}")
        for problem in problems:
            print(f"  - {problem}")
        if reply.warning:
            print(f"  warning: {reply.warning}")

        with (RESULTS_DIR / f"{args.agent}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({
                "run": run_id,
                "case": case["id"],
                "model": reply.model_key,
                "passed": not problems,
                "problems": problems,
                "assessment": reply.assessment,
                "answer": reply.text,
            }, ensure_ascii=False) + "\n")

    print("\n" + "=" * 50)
    print(f"{passed}/{len(cases)} passed. Full answers in logs/evals/{args.agent}.jsonl")


if __name__ == "__main__":
    main()
