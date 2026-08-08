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


def route_after_oracles(state: AgenticState):
    if state.get("execution_status") in {"no_tests", "api_error", "sandbox_error"} or not state.get("public_tests"):
        console.print(headline(state))
        return "end"
    return "coder"


def route_after_coder(state: AgenticState):
    if state.get("execution_status") == "api_error" or "int main" not in (state.get("current_code") or ""):
        console.print(headline(state))
        return "end"
    return "executor"


def route_execution(state: AgenticState):
    status = state.get("execution_status") or ""
    if should_repair(status, int(state.get("iteration_count") or 0)):
        console.print("[yellow]Public tests failed. The critic will see that log only.[/yellow]")
        return "critic"
    console.print(headline(state))
    return "end"


workflow = StateGraph(AgenticState)
workflow.add_node("spec", spec_node)
workflow.add_node("test_generator", test_generator_node)
workflow.add_node("oracles", oracle_node)
workflow.add_node("coder", coder_node)
workflow.add_node("executor", executor_node)
workflow.add_node("critic", critic_node)

workflow.set_entry_point("spec")
workflow.add_edge("spec", "test_generator")
workflow.add_edge("test_generator", "oracles")
workflow.add_conditional_edges("oracles", route_after_oracles, {"coder": "coder", "end": END})
workflow.add_conditional_edges("coder", route_after_coder, {"executor": "executor", "end": END})
workflow.add_conditional_edges("executor", route_execution, {"critic": "critic", "end": END})
workflow.add_edge("critic", "coder")

app = workflow.compile()
