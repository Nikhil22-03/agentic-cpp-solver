from langgraph.graph import END, StateGraph

from agent_nodes import (
    coder_node,
    console,
    critic_node,
    executor_node,
    oracle_node,
    spec_node,
    test_generator_node,
)
from grading import headline, should_repair
from state import AgenticState


def route_execution(state: AgenticState):
    if should_repair(state["execution_status"], state["iteration_count"]):
        return "critic"
    return "finish"


def finish(state: AgenticState):
    status = state.get("execution_status")
    reason = state.get("stop_reason")
    if not reason:
        if status == "success":
            reason = "solved"
        elif should_repair(status, 0):
            reason = "attempts_exhausted"
        else:
            reason = status
    update = {"stop_reason": reason}
    if state.get("best_attempt"):
        update.update(state["best_outcome"], current_code=state["best_code"], iteration_count=state["best_attempt"])
        if status in {"api_error", "sandbox_error"}:
            update["execution_status"] = status
            update["execution_logs"] = "\n\n".join(filter(None, [
                state.get("execution_logs"), update.get("execution_logs"),
            ]))
    console.print(headline({**state, **update}))
    return update


workflow = StateGraph(AgenticState)
workflow.add_node("spec", spec_node)
workflow.add_node("test_generator", test_generator_node)
workflow.add_node("oracles", oracle_node)
workflow.add_node("coder", coder_node)
workflow.add_node("executor", executor_node)
workflow.add_node("critic", critic_node)
workflow.add_node("finish", finish)

workflow.set_entry_point("spec")
for source, target in [
    ("spec", "test_generator"),
    ("test_generator", "oracles"),
    ("oracles", "coder"),
    ("coder", "executor"),
]:
    workflow.add_conditional_edges(
        source, lambda state: "finish" if state.get("execution_status") else "next",
        {"finish": "finish", "next": target},
    )
workflow.add_conditional_edges("executor", route_execution, ["critic", "finish"])
workflow.add_conditional_edges(
    "critic", lambda state: "finish" if state.get("execution_status") == "api_error" else "coder",
    ["finish", "coder"],
)
workflow.add_edge("finish", END)

app = workflow.compile()
