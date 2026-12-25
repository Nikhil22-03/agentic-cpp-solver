import json
import os
import unittest
from contextlib import ExitStack, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import agent_nodes
import cli
from graph import app
from state import initial_state


PROBLEM = "Echo a word.\n\n### Sample Input 1\n\nsample\n\n### Sample Output 1\n\nsample"
HIDDEN_INPUT = "unique-held-input"
HIDDEN_OUTPUT = "unique-held-output"
SPEC = '{"output_mode": "tokens"}'
DRAFT = json.dumps({"public_inputs": ["sample", "public"], "hidden_inputs": ["sample", HIDDEN_INPUT]})
CODE = "signed main() { return 0; }"
OTHER_CODE = "auto main() -> int { return 0; }"
THIRD_CODE = "int32_t main() { return 0; }"


def oracle(name):
    return f"def oracle(test_input):\n    return {name!r}"


def output(text):
    return {"status": "success", "stdout": text, "stderr": ""}


class ScriptedClient:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.calls = []
        self.chat = SimpleNamespace(completions=self)

    def create(self, *, messages, model, temperature, max_tokens):
        self.calls.append((messages[0]["content"], model, temperature, max_tokens))
        reply = next(self.replies)
        if isinstance(reply, BaseException):
            raise reply
        content, reason = reply if isinstance(reply, tuple) else (reply, "stop")
        choice = SimpleNamespace(message=SimpleNamespace(content=content), finish_reason=reason)
        return SimpleNamespace(choices=[choice])


class PipelineTests(unittest.TestCase):
    def run_pipeline(self, replies, oracle_outputs=None, programs=None, problem=PROBLEM):
        client = ScriptedClient(replies)
        oracle_outputs = oracle_outputs or {}
        programs = programs or {CODE: {"sample": "sample", "public": "public", HIDDEN_INPUT: HIDDEN_OUTPUT}}
        oracle_calls = []

        def run_oracles(sources, inputs):
            oracle_calls.append((list(sources), list(inputs)))
            return [
                [
                    value if isinstance(value, dict) else {"ok": True, "output": value}
                    for value in (oracle_outputs[source].get(case.rstrip("\n"), case.rstrip("\n")) for case in inputs)
                ]
                for source in sources
            ]

        class Sandbox:
            def __init__(self, source):
                self.rows = programs[source]

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            def compile(self, sanitizer=False):
                if self.rows is None:
                    return {"ok": False, "status": "compilation_error", "log": "compile failure"}
                return {"ok": True}

            def run_all(self, inputs, binary="./solution", **kwargs):
                if binary == "./solution_san" and "sanitizer" in self.rows:
                    return [self.rows["sanitizer"] for _ in inputs]
                return [output(self.rows[case.rstrip("\n")]) for case in inputs]

        with ExitStack() as stack:
            stack.enter_context(patch.object(agent_nodes, "_client", client))
            stack.enter_context(patch.object(agent_nodes, "run_oracles", run_oracles))
            stack.enter_context(patch.object(agent_nodes, "Sandbox", Sandbox))
            stack.enter_context(patch.object(agent_nodes.console, "print"))
            state = app.invoke(initial_state(problem))
        self.assertIsNone(next(client.replies, None))
        return state, [call[0] for call in client.calls], oracle_calls

    def test_unusable_oracles_leave_samples_only(self):
        result, _, oracle_calls = self.run_pipeline([
            SPEC, DRAFT, "", "", ("partial", "length"), ("partial", "length"), "def unrelated(): pass", "def unrelated(): pass", CODE,
        ])
        self.assertEqual(result["execution_status"], "public_only")
        self.assertEqual(result["public_tests"], [{"input": "sample\n", "expected": "sample", "source": "sample"}])
        self.assertEqual(result["hidden_tests"], [])
        self.assertEqual(result["oracle_sources"], [])
        self.assertEqual(oracle_calls, [])
        self.assertEqual([row["status"] for row in result["oracle_report"]], ["empty_reply", "cut_off", "missing_function"])

    def test_sample_rejection_asks_third_oracle(self):
        a, b, c = map(oracle, "ABC")
        result, prompts, calls = self.run_pipeline(
            [SPEC, DRAFT, a, b, c, CODE],
            {a: {"sample": "wrong"}, b: {HIDDEN_INPUT: HIDDEN_OUTPUT}, c: {HIDDEN_INPUT: HIDDEN_OUTPUT}},
        )
        self.assertEqual(result["oracle_sources"], [b, c])
        self.assertEqual([row["status"] for row in result["oracle_report"]], ["failed_sample", "usable", "usable"])
        self.assertIn("Restate the task", prompts[4])
        self.assertEqual(result["execution_status"], "success")
        self.assertEqual([test["source"] for test in result["public_tests"]], ["sample", "oracles"])
        self.assertEqual([inputs for _, inputs in calls], [["sample\n"]] * 3 + [["public\n"], [HIDDEN_INPUT + "\n"]])

    def test_two_agreeing_wrong_oracles_are_rejected(self):
        a, b, c = map(oracle, "ABC")
        result, _, calls = self.run_pipeline(
            [SPEC, DRAFT, a, b, c, CODE], {a: {"sample": "wrong"}, b: {"sample": "wrong"}, c: {}},
        )
        self.assertEqual(result["execution_status"], "public_only")
        self.assertEqual(result["oracle_sources"], [c])
        self.assertEqual([row["status"] for row in result["oracle_report"]], ["failed_sample", "failed_sample", "usable"])
        self.assertTrue(all(inputs == ["sample\n"] for _, inputs in calls))

    def test_generator_empty_skips_oracles_and_uses_default_contract(self):
        result, _, calls = self.run_pipeline(["", "", "", "", CODE])
        self.assertEqual(result["io_contract"]["output_mode"], "tokens")
        self.assertEqual(result["execution_status"], "public_only")
        self.assertEqual(calls, [])
        no_tests, _, _ = self.run_pipeline([SPEC, "{}"], problem="Echo a word.")
        self.assertEqual(no_tests["execution_status"], "no_tests")

    def test_third_oracle_breaks_public_disagreement_without_samples(self):
        a, b, c = map(oracle, "ABC")
        result, _, calls = self.run_pipeline(
            [SPEC, DRAFT, a, b, c, CODE],
            {a: {"public": "wrong", "sample": "also wrong"}, b: {HIDDEN_INPUT: HIDDEN_OUTPUT}, c: {HIDDEN_INPUT: HIDDEN_OUTPUT}},
            problem="Echo the word.",
        )
        self.assertEqual(result["oracle_sources"], [a, b, c])
        self.assertEqual(result["execution_status"], "success")
        self.assertEqual(result["public_tests"][1]["expected"], "public")
        self.assertEqual(calls[1][0], [c])

    def test_timeout_needs_a_passing_sample_and_exception_rejects(self):
        a, b, c = map(oracle, "ABC")
        problem = PROBLEM + "\n\nSample Input 2\n\nsample2\n\nSample Output 2\n\nsample2"
        timed_out = {"ok": False, "error": "case timed out"}
        result, _, _ = self.run_pipeline(
            [SPEC, DRAFT, a, b, c, CODE],
            {a: {"sample2": timed_out}, b: {"sample": timed_out, "sample2": timed_out},
             c: {"sample2": {"ok": False, "error": "ValueError: sample timed out"}}},
            {CODE: {"sample": "sample", "sample2": "sample2"}},
            problem,
        )
        self.assertEqual(result["execution_status"], "public_only")
        self.assertEqual(result["oracle_sources"], [a])
        self.assertEqual([row["status"] for row in result["oracle_report"]], ["usable", "failed_sample", "failed_sample"])

    def test_wrong_generated_test_and_empty_repair_return_first_program(self):
        a, b = map(oracle, "AB")
        result, prompts, _ = self.run_pipeline(
            [SPEC, DRAFT, a, b, CODE, "", "", "", ""], {a: {"public": "wrong"}, b: {"public": "wrong"}},
        )
        self.assertEqual(result["current_code"], CODE)
        self.assertEqual(result["best_code"], CODE)
        self.assertEqual(result["best_attempt"], 1)
        self.assertEqual(result["execution_status"], "test_failed")
        self.assertEqual(result["stop_reason"], "coder_no_reply")
        self.assertEqual(result["attempts"], [
            {"index": 1, "status": "test_failed", "samples_passed": 1, "public_passed": 1, "public_total": 2},
        ])
        self.assertIn("agreed by two oracles", result["execution_logs"])
        self.assertIn("No critic feedback was available. Use the failure report.", prompts[-1])

    def test_provider_error_in_critic_or_repair_keeps_best_program(self):
        a, b = map(oracle, "AB")
        secret = "provider error sentinel"
        for replies, stage in [([RuntimeError(secret)], "Critic"), (["Try again", RuntimeError(secret)], "Coder")]:
            with self.subTest(stage=stage):
                result, prompts, _ = self.run_pipeline(
                    [SPEC, DRAFT, a, b, CODE, *replies], {a: {"public": "wrong"}, b: {"public": "wrong"}},
                )
                self.assertEqual(result["execution_status"], "api_error")
                self.assertEqual(result["stop_reason"], "provider_error")
                self.assertEqual(result["current_code"], CODE)
                self.assertEqual(result["public_passed"], 1)
                self.assertIn(f"{stage}: {secret}", result["execution_logs"])
                self.assertIn("agreed by two oracles", result["execution_logs"])
                self.assertNotIn(secret, result["critic_feedback"] or "")
                self.assertNotIn(secret, "\n".join(prompts))

    def test_provider_errors_before_execution_stop_at_the_stage(self):
        for prefix, stage in [([], "Spec"), ([SPEC], "Input generator"), ([SPEC, DRAFT], "Oracle A")]:
            with self.subTest(stage=stage):
                result, _, _ = self.run_pipeline([*prefix, RuntimeError("provider failed")])
                self.assertEqual(result["execution_status"], "api_error")
                self.assertEqual(result["execution_logs"], f"{stage}: provider failed")

    def test_hidden_cases_stay_out_of_all_prompts_even_across_repair(self):
        a, b = map(oracle, "AB")
        programs = {
            CODE: {"sample": "wrong", "public": "public"},
            OTHER_CODE: {"sample": "sample", "public": "public", HIDDEN_INPUT: "still wrong"},
        }
        result, prompts, oracle_calls = self.run_pipeline(
            [SPEC, DRAFT, a, b, CODE, "Fix sample output", OTHER_CODE],
            {a: {HIDDEN_INPUT: HIDDEN_OUTPUT}, b: {HIDDEN_INPUT: HIDDEN_OUTPUT}},
            programs,
        )
        self.assertEqual(len(prompts), 7)
        self.assertTrue(any(HIDDEN_INPUT + "\n" in inputs for _, inputs in oracle_calls))
        self.assertIn(HIDDEN_OUTPUT, result["hidden_logs"])
        self.assertEqual(result["execution_status"], "hidden_mismatch")
        self.assertEqual(result["best_attempt"], 2)
        for prompt in prompts:
            self.assertNotIn(HIDDEN_INPUT, prompt)
            self.assertNotIn(HIDDEN_OUTPUT, prompt)
        self.assertIn("from the problem statement", prompts[-1])

    def test_exhaustion_prefers_samples_then_agreed_public_then_earliest(self):
        a, b = map(oracle, "AB")
        result, _, _ = self.run_pipeline(
            [SPEC, DRAFT, a, b, CODE, "repair", OTHER_CODE, "repair", THIRD_CODE], {a: {}, b: {}},
            {CODE: {"sample": "wrong", "public": "public"},
             OTHER_CODE: {"sample": "sample", "public": "wrong"},
             THIRD_CODE: {"sample": "sample", "public": "wrong"}},
        )
        self.assertEqual(result["stop_reason"], "attempts_exhausted")
        self.assertEqual(result["best_attempt"], 2)
        self.assertEqual(result["iteration_count"], 2)
        self.assertEqual(result["current_code"], OTHER_CODE)
        self.assertEqual(len(result["attempts"]), 3)

    def test_compile_failure_ranks_below_compiled_program_at_equal_counts(self):
        result, _, _ = self.run_pipeline(
            [SPEC, "{}", CODE, "repair", OTHER_CODE, "repair", THIRD_CODE],
            programs={CODE: None, OTHER_CODE: {"sample": "wrong"}, THIRD_CODE: None},
        )
        self.assertEqual(result["best_attempt"], 2)
        self.assertEqual(result["execution_status"], "test_failed")

    def test_more_oracle_passes_break_a_sample_tie(self):
        a, b = map(oracle, "AB")
        draft = '{"public_inputs":["public","other"]}'
        result, _, _ = self.run_pipeline(
            [SPEC, draft, a, b, CODE, "repair", OTHER_CODE, "repair", THIRD_CODE], {a: {}, b: {}},
            {CODE: {"sample": "wrong", "public": "wrong", "other": "wrong"},
             OTHER_CODE: {"sample": "wrong", "public": "public", "other": "wrong"},
             THIRD_CODE: {"sample": "wrong", "public": "wrong", "other": "other"}},
        )
        self.assertEqual(result["best_attempt"], 2)
        self.assertEqual(result["public_passed"], 1)

    def test_sanitizer_fix_beats_the_failing_attempt_and_inconclusive_needs_no_repair(self):
        for san in [{"status": "timeout"}, {"status": "runtime_error", "killed": True}]:
            with self.subTest(san=san):
                result, _, _ = self.run_pipeline(
                    [SPEC, "{}", CODE], programs={CODE: {"sample": "sample", "sanitizer": san}},
                )
                self.assertEqual(result["sanitizer"], "inconclusive")
                self.assertEqual(result["execution_status"], "public_only")
        result, _, _ = self.run_pipeline(
            [SPEC, "{}", CODE, "repair", OTHER_CODE],
            programs={CODE: {"sample": "sample", "sanitizer": {"status": "runtime_error"}}, OTHER_CODE: {"sample": "sample"}},
        )
        self.assertEqual(result["best_attempt"], 2)
        self.assertEqual(result["execution_status"], "public_only")

    def test_docker_failure_after_a_graded_attempt_is_reported(self):
        a, b = map(oracle, "AB")
        real = agent_nodes._execute

        def execute(state):
            if state["iteration_count"] == 2:
                return {"compiled": False, "samples_passed": 0, "public_passed": 0, "public_total": 2,
                        "sanitizer": "skipped", "execution_status": "sandbox_error", "execution_logs": "Docker stopped"}
            return real(state)

        with patch.object(agent_nodes, "_execute", execute):
            result, _, _ = self.run_pipeline(
                [SPEC, DRAFT, a, b, CODE, "repair", OTHER_CODE], {a: {"public": "x"}, b: {"public": "x"}},
            )
        self.assertEqual(result["execution_status"], "sandbox_error")
        self.assertIn("Docker stopped", result["execution_logs"])
        self.assertEqual(result["current_code"], CODE)

    def test_oracle_without_the_function_is_asked_once_more(self):
        a, b = map(oracle, "AB")
        result, prompts, _ = self.run_pipeline([SPEC, DRAFT, "def solve(s): return s", a, b, CODE], {a: {}, b: {}})
        self.assertEqual(prompts[2], prompts[3])
        self.assertEqual([row["status"] for row in result["oracle_report"]], ["usable", "usable"])

    def test_decimal_samples_are_compared_as_numbers(self):
        problem = "Halve.\n\nSample Input 1\n\n1\n\nSample Output 1\n\n0.50000\n"
        result, _, _ = self.run_pipeline(
            ['{"output_mode": "exact"}', "{}", CODE], programs={CODE: {"1": "0.5"}}, problem=problem,
        )
        self.assertEqual(result["execution_status"], "public_only")

    def test_no_program_on_first_coder_reply(self):
        result, _, _ = self.run_pipeline([SPEC, "{}", "", ""])
        self.assertEqual(result["execution_status"], "no_program")
        self.assertEqual(result["current_code"], "")
        self.assertEqual(result["attempts"], [])


class CompletionTests(unittest.TestCase):
    def test_token_cap_retry_and_closed_block(self):
        closed = "```cpp\n" + CODE + "\n```"
        client = ScriptedClient([("```cpp\n" + CODE, "length"), (closed, "length")])
        with patch.object(agent_nodes, "_client", client), patch.dict(os.environ, {"MODEL_MAX_TOKENS": "123", "GROQ_MODEL": "test-model"}):
            self.assertEqual(agent_nodes.complete("prompt", 0.2, agent_nodes.extract_cpp), (closed, None))
        self.assertEqual(client.calls, [("prompt", "test-model", 0.2, 123)] * 2)

    def test_missing_key_and_base_exception(self):
        class StopRun(BaseException):
            pass

        with patch.object(agent_nodes, "_client", None), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(agent_nodes.complete("prompt", 0.2)[1].kind, "provider")
        client = ScriptedClient([StopRun()])
        with patch.object(agent_nodes, "_client", client):
            with self.assertRaises(StopRun):
                app.invoke(initial_state(PROBLEM))
        self.assertEqual(len(client.calls), 1)

    def test_empty_reply_gets_one_retry_and_default_token_cap(self):
        client = ScriptedClient([None, "   "])
        with patch.object(agent_nodes, "_client", client), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(agent_nodes.complete("prompt", 0.1)[1].kind, "empty")
        self.assertEqual(client.calls, [("prompt", "openai/gpt-oss-20b", 0.1, 4096)] * 2)


class CliTests(unittest.TestCase):
    def test_new_statuses_print_a_headline_and_keep_non_success_exit_code(self):
        cases = [
            ("public_only", "Passed public tests"),
            ("no_program", "no usable program"),
            ("output_limit", "output limit"),
        ]
        for status, headline in cases:
            with self.subTest(status=status), patch.object(cli.app, "stream", return_value=[
                {"finish": {"execution_status": status}},
            ]), patch.object(cli, "save_trace", return_value=Path("run.json")), redirect_stdout(StringIO()) as stdout:
                self.assertEqual(cli.main(["Echo a word."]), 1)
                self.assertIn(headline, stdout.getvalue())
