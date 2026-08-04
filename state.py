from typing import Optional, TypedDict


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
    current_code: str
    execution_status: Optional[str]
    execution_logs: Optional[str]
    hidden_logs: str
    public_passed: int
    public_total: int
    hidden_passed: int
    hidden_total: int
    hidden_scored: bool
    sanitizer: str
    critic_feedback: Optional[str]
    iteration_count: int


def initial_state(problem: str) -> AgenticState:
    return {
        "problem_description": problem,
        "io_contract": {},
        "candidate_public": [],
        "candidate_hidden": [],
        "draft_public_count": 0,
        "draft_hidden_count": 0,
        "generator_error": None,
        "public_tests": [],
        "hidden_tests": [],
        "unverifiable": [],
        "oracle_sources": [],
        "current_code": "",
        "execution_status": None,
        "execution_logs": None,
        "hidden_logs": "",
        "public_passed": 0,
        "public_total": 0,
        "hidden_passed": 0,
        "hidden_total": 0,
        "hidden_scored": False,
        "sanitizer": "skipped",
        "critic_feedback": None,
        "iteration_count": 0,
    }
