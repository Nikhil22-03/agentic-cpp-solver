import json
import os
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import docker_sandbox as docker
import report
from grading import clean_contract, compare_output, grade_cases, headline, should_repair
from parsing import extract_cpp, extract_python, extract_samples, has_main


class SampleTests(unittest.TestCase):
    def test_atcoder_fences_numbering_and_prose(self):
        problem = """## Input
The general format.
## Output
The general format again.
### Sample Input 1

  one

two

### Sample Input 2
```
  three
```
### Sample Output 2
```text
  result

  second line
```
### Sample Output 1

  correct
more

This is an explanation, outside the output.
### Sample Input 3
missing output
### Sample Output 4
missing input
### Sample Input 5
empty result
### Sample Output 5
```

```
"""
        self.assertEqual(extract_samples(problem), [
            {"input": "  one\n\ntwo", "output": "  correct\nmore"},
            {"input": "  three", "output": "  result\n\n  second line"},
        ])

    def test_common_examples_and_non_sample_format_sections(self):
        problem = """Input
Read a number.
Output
Print a number.
## Examples
Input
4
Output
5

Input
8
Output
9

### Example 3:
**Input:** 10
**Output:** 11
Explanation: add one.
### Example 4:
**Input:** nums = [1,2]
**Output:** [2,3]
"""
        self.assertEqual(extract_samples(problem), [
            {"input": "4", "output": "5"}, {"input": "8", "output": "9"}, {"input": "10", "output": "11"},
        ])
        self.assertEqual(extract_samples("### Input\n\n7\n\n### Output\n\n9"), [])
        self.assertEqual(extract_samples("Sample Input 1\n```\nx\nSample Output 1\ny"), [])

    def test_empty_input_is_allowed_in_an_explicit_closed_fence(self):
        problem = "Sample Input 1\n```\n```\nSample Output 1\n\nhello"
        self.assertEqual(extract_samples(problem), [{"input": "", "output": "hello"}])


class ComparisonAndCodeTests(unittest.TestCase):
    def test_main_forms_and_last_usable_block(self):
        programs = [
            "int main() {}", "signed\nmain () {}", "int32_t main (int argc, char** argv) {}",
            "auto\nmain()\n->\nint\n{}",
        ]
        for program in programs:
            self.assertTrue(has_main(program))
            self.assertEqual(extract_cpp(program), program)
        blocks = "\n".join(f"```cpp\n{program}\n```" for program in programs)
        self.assertEqual(extract_cpp(blocks + "\n```cpp\nint helper() {}\n```"), programs[-1])
        self.assertEqual(extract_cpp("```cpp\n" + programs[0]), "")
        self.assertEqual(extract_cpp('```cpp\n// int main() {}\nconst char* message = "int main() {}";\n```'), "")

    def test_main_survives_digit_separators_and_quotes(self):
        self.assertTrue(has_main("const int M = 1'000'000'007;\nint main() { char c = '\\n'; char q = '\"'; }"))
        self.assertFalse(has_main('// int main() {}\nconst char* s = "int main() {}";'))

    def test_grid_rows_and_empty_outputs_in_atcoder_text(self):
        text = ("Sample Input 1\n\n2 3\r\n###\r\n#.#\n\nSample Output 1\n\n###\r\n...\n\nThe grid is shown.\n\n"
                "Sample Input 2\n\n1 2\n\nSample Output 2\n\n\nThe output can be empty.\n\n"
                "Sample Input 3\n\n5\n\nSample Output 3\n\n7\n")
        self.assertEqual(extract_samples(text), [
            {"input": "2 3\n###\n#.#", "output": "###\n..."}, {"input": "5", "output": "7"},
        ])

    def test_statement_with_double_blank_lines_everywhere(self):
        text = "Sample Input 1\n\n\n3\n\nSample Output 1\n\n\n8\n\nConsider f(1,2).\n"
        self.assertEqual(extract_samples(text), [{"input": "3", "output": "8"}])

    def test_numeric_mode_keeps_integers_exact(self):
        self.assertFalse(compare_output("99999 0.5", "100000 0.5", "numeric", 1e-4))
        self.assertTrue(compare_output("5.0 0.50001", "5 0.5", "numeric", 1e-4))
        self.assertTrue(has_main("int main() noexcept { return 0; }"))
        self.assertEqual(clean_contract({"numeric_tolerance": 10**309})["numeric_tolerance"], 1e-4)

    def test_oracle_extraction(self):
        a = "def oracle(stdin):\n    return stdin"
        b = "def oracle(stdin):\n    return 'b'"
        blocks = f"```py\n{a}\n```\n```python\n{b}\n```\n```python\ndef helper(): pass\n```"
        self.assertEqual(extract_python(blocks), b)
        self.assertEqual(extract_python(a), a)
        self.assertEqual(extract_python("```python\n" + a), "")
        self.assertEqual(extract_python("\"\"\"\n" + a + '\n\"\"\"'), "")

    def test_numeric_relative_tolerance_and_non_finite_values(self):
        self.assertTrue(compare_output("yes nan inf 1000.09", "yes nan inf 1000", "numeric"))
        for got, want in [("nan", "1"), ("NaN", "nan"), ("Infinity", "inf"), ("-inf", "inf"), ("1000.11", "1000")]:
            self.assertFalse(compare_output(got, want, "numeric"))
        self.assertTrue(compare_output("0.00005", "0", "numeric"))

    def test_line_modes_keep_leading_spaces(self):
        for mode in ("exact", "unordered_lines"):
            self.assertFalse(compare_output(" x\ny", "x\ny", mode))
            self.assertFalse(compare_output("x\n y", "x\ny", mode))
            self.assertTrue(compare_output(" x  \r\ny\t\r\n \r\n", " x\ny", mode))
        self.assertTrue(compare_output("a\n b", " b\na", "unordered_lines"))
        self.assertFalse(compare_output("\nx", "x", "exact"))

    def test_output_limit_is_logged_and_repairable(self):
        grade = grade_cases(
            [{"input": "input", "expected": "matching", "source": "sample"}],
            [{"status": "output_limit", "stdout": "matching", "stderr": "Stdout exceeded the limit."}],
            "tokens", 1e-4, "Public tests",
        )
        self.assertEqual(grade["passed"], 0)
        self.assertEqual(grade["status"], "output_limit")
        self.assertIn("from the problem statement", grade["log"])
        self.assertIn("Stdout exceeded", grade["log"])
        self.assertTrue(should_repair("output_limit", 1))
        self.assertIn("output limit", headline({"execution_status": "output_limit"}))


class SandboxHarnessTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.inputs = self.root / "inputs.json"
        self.results = self.root / "results.json"

    def harness(self, source):
        path = self.root / "harness.py"
        path.write_text(source, encoding="utf-8")
        return runpy.run_path(str(path))["main"]

    def test_cpp_output_cap_stderr_timeout_and_oom(self):
        binary = self.root / "solution"
        binary.touch()
        behavior = [
            ("é" * docker.OUTPUT_LIMIT, "z" * 5000, 0),
            ("x" * (docker.OUTPUT_LIMIT + 1), "", 0),
            ("", "", -9), ("", "", 137), ("", "", None),
        ]
        self.inputs.write_text(json.dumps([""] * len(behavior)), encoding="utf-8")
        runner = self.harness(docker.CASE_RUNNER.replace('dir="/tmp"', "dir=None"))

        def popen(*args, stdout, stderr, **kwargs):
            text, errors, status = behavior.pop(0)
            stdout.write(text)
            stderr.write(errors)

            class Child:
                returncode = status

                def communicate(self, case, timeout):
                    if status is None:
                        raise subprocess.TimeoutExpired("solution", timeout)

            return Child()

        argv = ["harness.py", str(binary), str(self.inputs), "1", str(self.results), "256m"]
        with patch("sys.argv", argv), patch.object(subprocess, "Popen", popen), patch.dict(runner.__globals__, {"_kill": lambda child: None}):
            runner()
        rows = json.loads(self.results.read_text(encoding="utf-8"))
        self.assertEqual([row["status"] for row in rows], ["success", "output_limit", "runtime_error", "runtime_error", "timeout"])
        self.assertEqual(len(rows[0]["stdout"]), docker.OUTPUT_LIMIT)
        self.assertEqual(len(rows[0]["stderr"]), 4000)
        for row in rows[2:4]:
            self.assertTrue(row["killed"])
            self.assertIn("Killed: probably out of memory (limit 256m)", row["stderr"])
        self.assertFalse(rows[4]["killed"])

    def test_oracle_output_cap(self):
        module = self.root / "oracle.py"
        module.write_text("def oracle(case):\n    return 'x' * int(case)\n", encoding="utf-8")
        self.inputs.write_text(json.dumps([str(docker.OUTPUT_LIMIT), str(docker.OUTPUT_LIMIT + 1)]), encoding="utf-8")
        runner = self.harness(docker.ORACLE_RUNNER)
        argv = ["harness.py", str(module), str(self.inputs), str(self.results)]
        with patch("sys.argv", argv), patch.object(os, "dup2"), patch.object(
            runner.__globals__["signal"], "signal",
        ), patch.object(runner.__globals__["signal"], "alarm", create=True), patch.object(
            runner.__globals__["signal"], "SIGALRM", 14, create=True,
        ):
            runner()
        rows = json.loads(self.results.read_text(encoding="utf-8"))
        self.assertTrue(rows[0]["ok"])
        self.assertEqual(len(rows[0]["output"]), docker.OUTPUT_LIMIT)
        self.assertFalse(rows[1]["ok"])
        self.assertIn("1,000,000-character limit", rows[1]["error"])


class ReportTests(unittest.TestCase):
    def test_trace_names_are_unique_and_include_v2_fields(self):
        fields = {
            "samples": [{"input": "", "output": "hello"}],
            "oracle_report": [{"name": "A", "status": "usable", "detail": ""}],
            "attempts": [{"index": 1, "status": "public_only", "public_passed": 1, "public_total": 1, "samples_passed": 1}],
            "best_attempt": 1,
            "stop_reason": "public_only",
        }
        with tempfile.TemporaryDirectory() as tmp, patch.object(report, "ROOT", Path(tmp)), patch.dict(
            os.environ, {"GROQ_MODEL": "trace-test-model"},
        ):
            first, second = report.save_trace(fields), report.save_trace(fields)
            self.assertNotEqual(first, second)
            saved = json.loads(first.read_text(encoding="utf-8"))
        self.assertEqual(saved["model"], "trace-test-model")
        for key, value in fields.items():
            self.assertEqual(saved[key], value)
