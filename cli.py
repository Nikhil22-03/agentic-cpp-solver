"""Run one problem through the sandbox and save a trace under runs/."""

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from grading import headline
from graph import app
from report import save_trace
from state import initial_state


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the C++ sandbox on one problem.")
    parser.add_argument("problem", nargs="*", help="Problem text. Use --file to read a file instead.")
    parser.add_argument("--file", help="Read the problem from this text file.")
    args = parser.parse_args(argv)
    if args.file:
        problem = Path(args.file).read_text(encoding="utf-8")
    else:
        problem = " ".join(args.problem).strip()
    if not problem.strip():
        parser.error("Pass problem text or --file.")
    final = dict(initial_state(problem))
    try:
        for event in app.stream(final):
            if not isinstance(event, dict):
                continue
            for _name, update in event.items():
                if isinstance(update, dict):
                    final.update(update)
    except Exception as exc:
        final["execution_status"] = final.get("execution_status") or "api_error"
        final["execution_logs"] = str(exc)
        print(exc, file=sys.stderr)
    path = save_trace(final)
    print()
    print(headline(final))
    if final.get("execution_status") in {"api_error", "no_program"} and final.get("execution_logs"):
        print(final["execution_logs"], file=sys.stderr)
    print(f"Trace: {path}")
    return 0 if final.get("execution_status") == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
