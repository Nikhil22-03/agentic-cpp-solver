from typing import Optional, TypedDict

from parsing import extract_samples


class AgenticState(TypedDict, total=False):
    problem_description: str
    io_contract: dict
    candidate_public: list
    candidate_hidden: list
    draft_public_count: int
    draft_hidden_count: int
    generator_error: Optional[str]
    public_tests: list
    hidden_tests: list
    unverifiable: list
    oracle_sources: list
    oracle_report: list
    samples: list
    current_code: str
    execution_status: Optional[str]
    execution_logs: Optional[str]
    hidden_logs: str
    public_passed: int
    samples_passed: int
    public_total: int
    hidden_passed: int
    hidden_total: int
    hidden_scored: bool
    sanitizer: str
    critic_feedback: Optional[str]
    iteration_count: int
    attempts: list
    best_code: str
    best_outcome: dict
    best_rank: tuple
    best_attempt: Optional[int]
    stop_reason: Optional[str]


def initial_state(problem: str) -> AgenticState:
    samples = extract_samples(problem)
    public_tests = [
        {
            "input": sample["input"] + ("\n" if sample["input"] and not sample["input"].endswith("\n") else ""),
            "expected": sample["output"],
            "source": "sample",
        }
        for sample in samples
    ]
    return {
        "problem_description": problem,
        "io_contract": {},
        "candidate_public": [],
        "candidate_hidden": [],
        "draft_public_count": 0,
        "draft_hidden_count": 0,
        "generator_error": None,
        "public_tests": public_tests,
        "hidden_tests": [],
        "unverifiable": [],
        "oracle_sources": [],
        "oracle_report": [],
        "samples": samples,
        "current_code": "",
        "execution_status": None,
        "execution_logs": None,
        "hidden_logs": "",
        "public_passed": 0,
        "samples_passed": 0,
        "public_total": len(public_tests),
        "hidden_passed": 0,
        "hidden_total": 0,
        "hidden_scored": False,
        "sanitizer": "skipped",
        "critic_feedback": None,
        "iteration_count": 0,
        "attempts": [],
        "best_code": "",
        "best_outcome": {},
        "best_rank": (),
        "best_attempt": None,
        "stop_reason": None,
    }
