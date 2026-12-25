import inspect
import unittest

from grading import (
    build_critic_prompt,
    clean_contract,
    collect_inputs,
    compare_output,
    final_status,
    grade_cases,
    headline,
    normalize_stdin,
    partition_oracle_results,
    sanitizer_tripped,
    should_repair,
)


class CompareTests(unittest.TestCase):
    def test_tokens_ignore_spacing(self):
        self.assertTrue(compare_output("1  2\n", "1\t2", "tokens"))

    def test_exact_keeps_internal_spacing(self):
        self.assertFalse(compare_output("1  2", "1 2", "exact"))
        self.assertTrue(compare_output("1 2\n", "1 2", "exact"))

    def test_numeric_tolerance(self):
        self.assertTrue(compare_output("1.0 2", "1 2.00001", "numeric", 1e-4))
        self.assertFalse(compare_output("1", "2", "numeric", 1e-4))

    def test_unordered_lines(self):
        self.assertTrue(compare_output("b\na\n", "a\nb", "unordered_lines"))
        self.assertFalse(compare_output("a\na\n", "a\nb", "unordered_lines"))

    def test_unescape_only_when_the_input_is_one_line(self):
        self.assertEqual(normalize_stdin("3\\n1 -4 2"), "3\n1 -4 2\n")
        self.assertEqual(normalize_stdin("a\\nb\n"), "a\\nb\n")
        self.assertEqual(normalize_stdin("1\n2"), "1\n2\n")

    def test_collect_inputs_drops_hidden_duplicates_and_caps(self):
        public, hidden = collect_inputs(
            ["1", "1", {"input": "2"}, "3", "4", "5"],
            ["2", "9", None, 42],
            limit=4,
        )
        self.assertEqual(public, ["1\n", "2\n", "3\n", "4\n"])
        self.assertEqual(hidden, ["9\n"])

    def test_clean_contract_rejects_unknown_mode(self):
        contract = clean_contract({"output_mode": "freeform", "numeric_tolerance": "nope"})
        self.assertEqual(contract["output_mode"], "tokens")
        self.assertEqual(contract["numeric_tolerance"], 1e-4)


class GradeTests(unittest.TestCase):
    def test_crash_with_matching_stdout_still_fails(self):
        graded = grade_cases(
            [{"input": "1\n", "expected": "1"}],
            [{"status": "runtime_error", "stdout": "1\n", "stderr": "boom"}],
            "tokens",
            1e-4,
            "Public tests",
        )
        self.assertEqual(graded["status"], "runtime_error")
        self.assertEqual(graded["passed"], 0)

    def test_every_failure_is_in_the_report(self):
        graded = grade_cases(
            [
                {"input": "only-passed-input\n", "expected": "1"},
                {"input": "fail-a\n", "expected": "2"},
                {"input": "fail-b\n", "expected": "3"},
            ],
            [
                {"status": "success", "stdout": "1\n", "stderr": ""},
                {"status": "success", "stdout": "0\n", "stderr": ""},
                {"status": "timeout", "stdout": "", "stderr": "Timed out."},
            ],
            "tokens",
            1e-4,
            "Public tests",
        )
        self.assertEqual(graded["status"], "test_failed")
        self.assertEqual(graded["passed"], 1)
        self.assertIn("Test 2", graded["log"])
        self.assertIn("Test 3", graded["log"])
        self.assertNotIn("only-passed-input", graded["log"])

    def test_all_timeouts_keep_that_status(self):
        graded = grade_cases(
            [{"input": "1\n", "expected": "1"}, {"input": "2\n", "expected": "2"}],
            [
                {"status": "timeout", "stdout": "", "stderr": "Timed out."},
                {"status": "timeout", "stdout": "", "stderr": "Timed out."},
            ],
            "tokens",
            1e-4,
            "Public tests",
        )
        self.assertEqual(graded["status"], "timeout")

    def test_disagreement_is_not_graded(self):
        result = partition_oracle_results(
            ["1\n", "2\n"],
            ["3\n"],
            [
                {"ok": True, "output": "1"},
                {"ok": False, "error": "boom"},
                {"ok": True, "output": "9"},
            ],
            [
                {"ok": True, "output": "1"},
                {"ok": True, "output": "2"},
                {"ok": True, "output": "8"},
            ],
            "tokens",
            1e-4,
        )
        self.assertEqual(result["public_tests"], [{"input": "1\n", "expected": "1"}])
        self.assertEqual(result["hidden_tests"], [])
        reasons = {(item["split"], item["reason"]) for item in result["unverifiable"]}
        self.assertEqual(reasons, {("public", "oracle_error"), ("hidden", "disagreement")})

    def test_sanitizer_output_counts_as_failure(self):
        self.assertTrue(sanitizer_tripped([{"status": "success", "stdout": "1", "stderr": "ERROR: AddressSanitizer: heap-buffer-overflow"}]))
        self.assertFalse(sanitizer_tripped([{"status": "success", "stdout": "1", "stderr": ""}]))


class RouteTests(unittest.TestCase):
    def test_hidden_mismatch_does_not_go_back_to_the_critic(self):
        self.assertFalse(should_repair("hidden_mismatch", 1))
        self.assertFalse(should_repair("success", 1))
        self.assertFalse(should_repair("no_tests", 0))

    def test_public_failures_repair_until_the_third_attempt(self):
        self.assertTrue(should_repair("test_failed", 2))
        self.assertTrue(should_repair("sanitizer_error", 1))
        self.assertFalse(should_repair("test_failed", 3))

    def test_final_status(self):
        self.assertEqual(final_status("success", "passed", 1, 2, True), "hidden_mismatch")
        self.assertEqual(final_status("success", "passed", 2, 2, True), "success")
        self.assertEqual(final_status("success", "failed", 2, 2, True), "sanitizer_error")
        self.assertEqual(final_status("success", "unavailable", 0, 0, True), "public_only")
        self.assertEqual(final_status("test_failed", "skipped", 0, 0, False), "test_failed")

    def test_critic_prompt_has_no_held_out_slot(self):
        parameters = inspect.signature(build_critic_prompt).parameters
        self.assertEqual(list(parameters), ["problem", "code", "logs"])
        prompt = build_critic_prompt("sum two numbers", "int main(){return 0;}", "Expected:\n3")
        self.assertIn("held-out", prompt)
        self.assertIn("Expected:\n3", prompt)
        self.assertNotIn("hidden_tests", prompt)

    def test_headlines(self):
        hidden_miss = headline(
            {
                "execution_status": "hidden_mismatch",
                "public_passed": 3,
                "public_total": 3,
                "hidden_passed": 1,
                "hidden_total": 3,
                "hidden_scored": True,
                "sanitizer": "passed",
                "iteration_count": 2,
            }
        )
        self.assertIn("never saw", hidden_miss)
        self.assertIn("1/3 held-out", hidden_miss)
        empty = headline({"execution_status": "no_tests", "public_passed": 0, "public_total": 0})
        self.assertIn("Nothing was graded", empty)


if __name__ == "__main__":
    unittest.main()
