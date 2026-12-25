"""Needs Docker and the sandbox image, like test_sandbox.py."""

import os
import unittest

from docker_sandbox import OUTPUT_LIMIT, Sandbox, SandboxError, run_oracles
from grading import sanitizer_result


class DockerTests(unittest.TestCase):
    def run_code(self, body, sanitizer=False, **kwargs):
        try:
            with Sandbox("#include <bits/stdc++.h>\nusing namespace std;\nint main() {" + body + "}") as box:
                self.assertTrue(box.compile(sanitizer=sanitizer)["ok"])
                return box.run_all([""], binary="./solution_san" if sanitizer else "./solution", **kwargs)[0]
        except SandboxError as exc:
            if os.getenv("REQUIRE_DOCKER"):
                raise
            self.skipTest(str(exc))

    def test_long_output_is_kept(self):
        run = self.run_code("cout << string(200000, 'x');")
        self.assertEqual((run["status"], len(run["stdout"])), ("success", 200000))

    def test_endless_output_is_stopped(self):
        run = self.run_code('while (true) puts("xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx");')
        self.assertEqual((run["status"], run["stdout"]), ("output_limit", ""))

    def test_out_of_memory_is_named(self):
        run = self.run_code("vector<vector<int>> v; while (true) v.emplace_back(1 << 20, 1);")
        self.assertEqual(run["status"], "runtime_error")
        self.assertIn("probably out of memory", run["stderr"])

    def test_sanitizer_separates_bugs_from_slow_runs(self):
        slow = self.run_code("volatile long long x = 0; while (true) x = x + 1 & 7;", True, per_test_timeout=1)
        self.assertEqual(sanitizer_result(slow), "inconclusive")
        env = ["UBSAN_OPTIONS=halt_on_error=1:print_stacktrace=1"]
        bug = self.run_code("volatile int x = 50000; volatile int y = x * x; cout << y;", True, memory="768m", extra_env=env)
        self.assertEqual(sanitizer_result(bug), "failed")

    def test_oracles_compare_past_4000_characters(self):
        sources = [f"def oracle(t):\n    return 'x' * 5000 + '{c}'" for c in "ab"]
        try:
            a, b = run_oracles(sources, ["1"])
        except SandboxError as exc:
            self.skipTest(str(exc))
        self.assertNotEqual(a[0]["output"], b[0]["output"])
        big, = run_oracles([f"def oracle(t):\n    return 'x' * {OUTPUT_LIMIT + 1}"], ["1"])
        self.assertFalse(big[0]["ok"])


if __name__ == "__main__":
    unittest.main()
