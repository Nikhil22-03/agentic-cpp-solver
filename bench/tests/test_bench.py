import inspect
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import openai

from bench import generate, run_one
from bench.common import ARMS, ROOT, V1, write_json
from bench.compare import compare_output
from bench.generate import next_ready, plan
from bench.llm import MAX_TRIES, TOKEN_CAP, InfraError, Recorder
from bench.stats import mcnemar, wilson
from state import initial_state


def request():
    return NS(headers={}, extensions={})


def status_error(status, **headers):
    response = NS(status_code=status, headers=headers, request=request(), history=[], next_request=None)
    return openai.APIStatusError(f"HTTP {status}", response=response, body=None)


def response(text="int main() {}", **fields):
    message = NS(content=text, **fields)
    return NS(
        choices=[NS(message=message, finish_reason="stop")],
        usage=NS(prompt_tokens=9, completion_tokens=7),
    )


def recorder(events, arm="A"):
    fake = Mock(side_effect=events)
    sleep = Mock()
    client = NS(chat=NS(completions=NS(create=fake)))
    return Recorder(arm, "p", client=client, sleep=sleep), fake, sleep


class StatsTests(unittest.TestCase):
    def test_wilson(self):
        self.assertIsNone(wilson(0, 0))
        lo, hi = wilson(5, 10)
        self.assertAlmostEqual(lo, 0.2365930905)
        self.assertAlmostEqual(hi, 0.7634069095)
        self.assertAlmostEqual(wilson(0, 10)[1], 0.2775327999)
        self.assertEqual(wilson(10, 10)[1], 1.0)

    def test_mcnemar(self):
        self.assertEqual(mcnemar(0, 0), 1)
        self.assertEqual(mcnemar(4, 4), 1)
        self.assertEqual(mcnemar(0, 5), 0.0625)
        self.assertAlmostEqual(mcnemar(3, 9), 598 / 4096)
        self.assertEqual(mcnemar(9, 3), mcnemar(3, 9))

    def test_comparator(self):
        self.assertTrue(compare_output("yes \r\n 42  1000000.9", "yes 42 1000000.0"))
        self.assertTrue(compare_output("1e-6", "0.0"))
        self.assertTrue(compare_output("1  0.000001", "1.0 0.0"))
        self.assertFalse(compare_output("42.0", "42"))
        self.assertFalse(compare_output("nan", "0.0"))
        self.assertFalse(compare_output("Infinity", "0.0"))
        self.assertFalse(compare_output("2.000003", "2.0"))
        self.assertFalse(compare_output("1 2", "1"))
        self.assertFalse(compare_output("changed.word", "some.word"))
        self.assertFalse(compare_output("100.0000001", "1e2"))


class RunTests(unittest.TestCase):
    def test_prompt_derivation(self):
        from agent_nodes import CODER_PROMPT, CODER_REPAIR

        initial = run_one.prompt(CODER_PROMPT, PROBLEM="literal <<CODE>>")
        self.assertIn("Problem:\nliteral <<CODE>>", initial)
        self.assertNotIn("Contract:", initial)
        repair = run_one.prompt(CODER_REPAIR, repair=True, PROBLEM="P", CODE="C", LOGS="L")
        self.assertIn("Problem:\nP\n\nPrevious code:\nC\n\nPublic failure report:\nL", repair)
        self.assertNotIn("Critic:", repair)
        self.assertNotIn("Contract:", repair)
        with self.assertRaises(AssertionError):
            run_one.prompt("Section missing", PROBLEM="P")

    def test_a_and_b_no_program(self):
        from agent_nodes import CODER_PROMPT

        row = {"attempts": []}
        visible = {"statement": "P", "samples": []}
        run_one.baseline(row, visible, NS(CODER_PROMPT=CODER_PROMPT), Mock(return_value=("not code", None)))
        self.assertEqual(row["outcome"], "no_program")
        self.assertEqual(row["final_code"], "")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(root / "A" / "p.json", {"arm": "A", "id": "p", **row})
            write_json(root / "data" / "visible" / "p.json", visible)
            with patch.object(run_one, "DATA", root / "data"), patch.object(run_one, "Recorder") as factory:
                self.assertEqual(run_one.run("B", "p", root), "no_program")
                factory.assert_not_called()
            self.assertTrue((root / "B" / "p.json").is_file())

    def test_b_reuses_code_and_checks_each_attempt(self):
        import agent_nodes

        first = "int main() { return 1; }"
        final = "int main() { return 0; }"
        prior = {"final_code": first, "attempts": [{"index": 1, "code": first, "result": None}]}
        row = {"attempts": [], "calls": []}
        complete = Mock(return_value=(final, None))
        with patch.object(run_one, "sample_result", side_effect=[
            {"status": "compilation_error", "log": "compiler log"}, {"status": "success", "log": ""},
        ]) as samples:
            run_one.baseline(row, {"statement": "P", "samples": []}, agent_nodes, complete, prior)
        self.assertEqual(samples.call_count, 2)
        self.assertIn("compiler log", complete.call_args.args[0])
        self.assertTrue(row["reused_from_A"])
        self.assertEqual(row["calls"], [])
        self.assertEqual(row["final_code"], final)

    def test_a_keeps_its_program_after_sample_failure(self):
        import agent_nodes

        row = {"attempts": []}
        code = "int main() {}"
        complete = Mock(return_value=(code, None))
        result = {"status": "test_failed", "log": "wrong answer"}
        with patch.object(run_one, "sample_result", return_value=result) as samples:
            run_one.baseline(row, {"statement": "P", "samples": []}, agent_nodes, complete)
        complete.assert_called_once()
        samples.assert_called_once_with(code, [])
        self.assertEqual(row["attempts"][0]["result"], result)
        self.assertEqual(row["outcome"], "program")
        self.assertEqual(row["final_code"], code)

    def test_pipeline_outcomes(self):
        def mapped(status, node="oracles", **fields):
            return run_one.map_pipeline({"execution_status": status, **fields}, node)

        self.assertEqual(mapped("no_tests")["no_tests_reason"], "generator_no_inputs")
        self.assertEqual(mapped(
            "no_tests", candidate_public=["1"], oracle_sources=["def oracle", ""],
        )["no_tests_reason"], "oracle_missing_function")
        failures = [{"split": "public", "reason": "oracle_error"}]
        self.assertEqual(mapped(
            "no_tests", candidate_public=["1"], unverifiable=failures,
        )["no_tests_reason"], "oracle_error")
        failures.append({"split": "public", "reason": "disagreement"})
        self.assertEqual(mapped(
            "no_tests", candidate_public=["1", "2"], unverifiable=failures,
        )["no_tests_reason"], "disagreement")
        self.assertEqual(mapped("api_error")["no_tests_reason"], "oracle_empty_reply")
        self.assertEqual(mapped("api_error", "coder")["outcome"], "no_program")
        self.assertEqual(mapped("sandbox_error")["outcome"], "infra_error")
        self.assertEqual(mapped("hidden_mismatch", "executor", current_code="int main() {}")["outcome"], "program")

    def test_generation_source_never_references_official_cases(self):
        self.assertNotIn("hidden", inspect.getsource(run_one))

    def test_resume_and_b_dependency(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp)
            write_json(out / "A" / "p.json", {"arm": "A", "id": "p", "outcome": "no_program"})
            write_json(out / "infra" / "B_q_old.json", {"arm": "B", "id": "q", "outcome": "infra_error"})
            rows = [{"id": "p"}, {"id": "q"}]
            ordered, pending, done = plan(rows, ["A", "B", "C", "D"], out)
            self.assertEqual(ordered, plan(rows[::-1], ["A", "B", "C", "D"], out)[0])
            self.assertNotIn(("A", "p"), pending)
            self.assertIn(("B", "q"), pending)
            jobs = [("B", "q"), ("B", "p"), ("A", "q")]
            self.assertEqual(next_ready(jobs, done), ("B", "p"))
            self.assertEqual(next_ready(jobs, done), ("A", "q"))
            self.assertIsNone(next_ready(jobs, done))
            done.add(("A", "q"))
            self.assertEqual(next_ready(jobs, done), ("B", "q"))


    def test_version_2_records(self):
        done = run_one.map_pipeline({"execution_status": "success", "current_code": "signed main() {}"}, "finish")
        self.assertEqual(done["outcome"], "program")
        down = {"execution_status": "api_error", "stop_reason": "provider_error", "current_code": "int main() {}"}
        self.assertEqual(run_one.map_pipeline(down, "finish")["outcome"], "infra_error")
        with patch("sys.argv", ["run_one", "--arm", "C", "--id", "p", "--out", "x"]), self.assertRaises(SystemExit):
            run_one.main()

    def test_only_d_runs_from_this_folder(self):
        with TemporaryDirectory() as tmp, patch.object(generate.subprocess, "run", return_value=NS(returncode=0)) as run:
            for arm in ARMS:
                generate.launch(Path(tmp), arm, "p")
            folders = [call.kwargs["cwd"] for call in run.call_args_list]
        self.assertEqual(folders, [V1, V1, V1, ROOT.parent])
        self.assertNotEqual(V1, ROOT.parent)


class RecorderTests(unittest.TestCase):
    def call(self, client):
        return client.chat.completions.create(
            messages=[{"role": "user", "content": "P"}], model="m", temperature=0.2, max_tokens=4096,
        )

    def test_retry_cap_and_metadata(self):
        events = [
            openai.APITimeoutError(request()), status_error(503),
            status_error(429, **{"retry-after": "75"}), response(reasoning_content="thoughts"),
        ]
        client, fake, sleep = recorder(events)
        self.call(client)
        self.assertEqual([args.args[0] for args in sleep.call_args_list], [1, 2, 60])
        self.assertEqual(fake.call_count, 4)
        self.assertEqual(fake.call_args.kwargs["max_tokens"], TOKEN_CAP)
        self.assertEqual(len({args.kwargs["seed"] for args in fake.call_args_list}), 1)
        row, = client.calls
        self.assertEqual(row["attempts"], 4)
        self.assertEqual(len(row["errors"]), 3)
        self.assertEqual(row["reasoning"], "thoughts")
        self.assertEqual((row["prompt_tokens"], row["completion_tokens"]), (9, 7))
        self.assertEqual(row["reply"], "int main() {}")
        self.assertEqual(row["messages"][0]["content"], "P")

    def test_exhaustion(self):
        client, fake, sleep = recorder([openai.APIConnectionError(request=request())] * MAX_TRIES)
        with self.assertRaises(InfraError):
            self.call(client)
        self.assertTrue(client.infra_error)
        self.assertEqual(fake.call_count, MAX_TRIES)
        self.assertEqual(sleep.call_count, MAX_TRIES - 1)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(client.calls[0]["errors"]), MAX_TRIES)

    def test_4xx_escapes_complete_and_graph_stream(self):
        import agent_nodes
        from graph import app

        for use_graph in (False, True):
            client, fake, sleep = recorder([status_error(401)], arm="C")
            with patch.dict(os.environ, {"GROQ_API_KEY": "dummy"}), patch.object(agent_nodes, "_client", client):
                with self.assertRaises(InfraError):
                    if use_graph:
                        list(app.stream(initial_state("P"), stream_mode="updates"))
                    else:
                        agent_nodes.complete("P", 0.2)
            self.assertIsNotNone(client.infra_error)
            self.assertEqual(fake.call_count, 1)
            sleep.assert_not_called()
            self.assertEqual(client.calls[0]["node"], "spec" if use_graph else None)


if __name__ == "__main__":
    unittest.main()
