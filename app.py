import os
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

from grading import headline
from graph import app
from report import save_trace
from state import initial_state

ROOT = Path(__file__).resolve().parent
SAMPLE = (ROOT / "examples" / "max_integer.txt").read_text(encoding="utf-8")

st.set_page_config(page_title="C++ sandbox", page_icon="▶", layout="wide")

with st.sidebar:
    st.header("How a run is scored")
    st.markdown(
        """
1. Statement samples are kept as public tests. Drafted cases need agreement from two oracles that have been screened against the samples.
2. The coder is repaired from the **public** failures only, for at most three attempts.
3. After those pass, the same binary is scored on **held-out** cases. That score is not sent back for repair.
4. A sanitizer build runs when the public tests pass. A sanitizer report or crash can come back to the critic. A timeout or kill is inconclusive.
        """
    )
    st.caption("A green run means the public suite and the held-out suite both passed. It does not mean the program is proven correct.")

st.title("C++ sandbox")
st.write(
    "Drafts a C++ solution, checks it in Docker, and separates the tests used for repair from the tests used for the final score."
)


def _load_sample():
    st.session_state.problem_text = SAMPLE


def _clear_problem():
    st.session_state.problem_text = ""


if "problem_text" not in st.session_state:
    st.session_state.problem_text = ""

button_row = st.columns(2)
button_row[0].button("Load sample problem", on_click=_load_sample)
button_row[1].button("Clear", on_click=_clear_problem)
problem = st.text_area(
    "Problem",
    height=240,
    key="problem_text",
    placeholder="Paste a problem that states the input layout, the output, and the constraints.",
)


def _banner(state: dict):
    status = state.get("execution_status")
    text = headline(state)
    if status == "success":
        st.success(text)
    elif status in {"hidden_mismatch", "public_only"}:
        st.warning(text)
    elif status:
        st.error(text)
    else:
        st.info(text)


def _metrics(state: dict):
    if state.get("hidden_scored") and state.get("hidden_total"):
        held = f"{state.get('hidden_passed', 0)}/{state.get('hidden_total', 0)}"
    elif state.get("hidden_scored"):
        held = "n/a"
    else:
        held = "not scored"
    columns = st.columns(4)
    columns[0].metric("Public", f"{state.get('public_passed', 0)}/{state.get('public_total', 0)}")
    columns[1].metric("Held-out", held)
    columns[2].metric("Sanitizer", state.get("sanitizer") or "n/a")
    columns[3].metric("Selected attempt", state.get("best_attempt") or "n/a")


def _show_tests(title: str, tests: list, note: str):
    with st.expander(title):
        st.caption(note)
        if not tests:
            st.write("None.")
            return
        for index, test in enumerate(tests, start=1):
            st.markdown(f"**Case {index}**")
            st.code(str(test.get("input", "")), language="text")
            st.code(str(test.get("expected", "")), language="text")


def _render(node_name: str, update: dict):
    if node_name == "spec":
        contract = update.get("io_contract") or {}
        st.write(f"I/O contract: `{contract.get('output_mode', 'tokens')}`")
        if contract.get("input_notes"):
            st.caption(contract["input_notes"])
    elif node_name == "test_generator":
        st.write(
            f"Drafted {update.get('draft_public_count', 0)} public inputs and "
            f"{update.get('draft_hidden_count', 0)} held-out inputs."
        )
    elif node_name == "oracles":
        st.write(update.get("execution_logs") or "Oracles finished.")
        _show_tests(
            f"Public tests ({len(update.get('public_tests') or [])})",
            update.get("public_tests") or [],
            "Statement samples and drafted cases agreed by two oracles are used for repair.",
        )
        _show_tests(
            f"Held-out tests ({len(update.get('hidden_tests') or [])})",
            update.get("hidden_tests") or [],
            "Scored after the public suite passes. Not sent to the critic or the coder.",
        )
        dropped = update.get("unverifiable") or []
        if dropped:
            with st.expander(f"Dropped cases ({len(dropped)})"):
                for item in dropped:
                    st.markdown(f"**{item.get('split')} · {item.get('reason')}**")
                    st.code(str(item.get("input", "")), language="text")
                    if item.get("detail"):
                        st.caption(item["detail"])
                    if item.get("oracle_a") or item.get("oracle_b"):
                        st.caption("Oracle A")
                        st.code(str(item.get("oracle_a", "")), language="text")
                        st.caption("Oracle B")
                        st.code(str(item.get("oracle_b", "")), language="text")
    elif node_name == "coder" and update.get("current_code"):
        with st.expander(f"Attempt {update.get('iteration_count', '')} code", expanded=True):
            st.code(update["current_code"], language="cpp")
    elif node_name == "critic":
        st.markdown(update.get("critic_feedback") or "")
    elif node_name == "finish" and update.get("execution_status") in {"api_error", "no_program"}:
        st.write(update.get("execution_logs") or headline(update))
    elif node_name == "executor":
        st.write(f"Sandbox status: `{update.get('execution_status')}`")
        if update.get("execution_logs"):
            st.code(update["execution_logs"])
        if update.get("hidden_scored") and update.get("hidden_logs"):
            with st.expander("Held-out score"):
                st.code(update["hidden_logs"])


def run_pipeline(problem_text: str):
    final = dict(initial_state(problem_text))
    with st.status("Running pipeline", expanded=True) as box:
        try:
            for event in app.stream(final):
                if not isinstance(event, dict):
                    continue
                for node_name, update in event.items():
                    if not isinstance(update, dict):
                        continue
                    final.update(update)
                    st.markdown(f"**{node_name}**")
                    _render(node_name, update)
        except Exception as exc:
            final["execution_status"] = final.get("execution_status") or "api_error"
            final["execution_logs"] = str(exc)
            st.exception(exc)
        path = save_trace(final)
        status = final.get("execution_status")
        label = {"success": "Finished", "public_only": "Public tests passed", "no_program": "No program returned"}.get(
            status, "Finished with failures",
        )
        state = "complete" if status in {"success", "hidden_mismatch", "public_only"} else "error"
        box.update(label=label, state=state, expanded=True)
    _banner(final)
    _metrics(final)
    st.caption(f"Trace saved to `{path}`.")
    if final.get("current_code"):
        with st.expander("Selected C++", expanded=True):
            st.code(final["current_code"], language="cpp")


if st.button("Run pipeline", type="primary"):
    if not problem.strip():
        st.warning("Enter a problem first. The sample states the input, the output, and the constraints.")
    elif not os.getenv("GROQ_API_KEY"):
        st.error("Add GROQ_API_KEY to .env, then restart Streamlit.")
    else:
        run_pipeline(problem)
