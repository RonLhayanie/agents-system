"""
Talk to the engine from the terminal.

    python cli.py quick_lookup "What is the capital of France?"
    python cli.py strategy "Should I build X?" --model claude-sonnet
    python cli.py --list
"""

import argparse
import sys

from engine.router import Router


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    router = Router()

    parser = argparse.ArgumentParser(description="Run one task through the router.")
    parser.add_argument("task_type", nargs="?", help="task type from config/routing.yaml")
    parser.add_argument("prompt", nargs="*", help="the prompt")
    parser.add_argument("--model", help="force a model key, skipping routing")
    parser.add_argument("--list", action="store_true", help="list task types and model keys")
    args = parser.parse_args()

    if args.list or not args.task_type:
        print("Task types:")
        for name, task in router.tasks.items():
            print(f"  {name:<14} {task['model']:<22} -> {task['fallback']}")
        print("\nModel keys:")
        for key, spec in router.models.items():
            print(f"  {key:<22} {spec['provider']:<7} {spec['id']}")
        return

    prompt = " ".join(args.prompt)
    if not prompt:
        parser.error("missing prompt")

    result = router.run(args.task_type, prompt, model=args.model)

    for attempt in result.attempts:
        status = "ok" if attempt.ok else f"failed: {attempt.error[:120]}"
        print(f"[{attempt.model_key} {attempt.duration}s] {status}")
    print()
    print(result.text if result.ok else "All models in the chain failed.")


if __name__ == "__main__":
    main()
