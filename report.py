import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from grading import headline

ROOT = Path(__file__).resolve().parent


def save_trace(state: dict) -> Path:
    directory = ROOT / "runs"
    directory.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = directory / f"{stamp}-{uuid4().hex}.json"
    payload = {
        "headline": headline(state),
        "saved_at": stamp,
        "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        "problem_description": state.get("problem_description"),
        "io_contract": state.get("io_contract"),
        "execution_status": state.get("execution_status"),
        "execution_logs": state.get("execution_logs"),
        "hidden_logs": state.get("hidden_logs"),
        "public_passed": state.get("public_passed"),
        "public_total": state.get("public_total"),
        "hidden_passed": state.get("hidden_passed"),
        "hidden_total": state.get("hidden_total"),
        "hidden_scored": state.get("hidden_scored"),
        "sanitizer": state.get("sanitizer"),
        "iteration_count": state.get("iteration_count"),
        "attempts": state.get("attempts"),
        "best_attempt": state.get("best_attempt"),
        "stop_reason": state.get("stop_reason"),
        "samples": state.get("samples"),
        "oracle_report": state.get("oracle_report"),
        "public_tests": state.get("public_tests"),
        "hidden_tests": state.get("hidden_tests"),
        "unverifiable": state.get("unverifiable"),
        "current_code": state.get("current_code"),
        "critic_feedback": state.get("critic_feedback"),
        "oracle_sources": [str(src)[:20000] for src in (state.get("oracle_sources") or [])],
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path
