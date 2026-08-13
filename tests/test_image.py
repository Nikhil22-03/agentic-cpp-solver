import shutil
import subprocess
import unittest

from docker_sandbox import Sandbox, run_oracles


def image_ready() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", "agentic-cpp-sandbox"],
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


@unittest.skipUnless(image_ready(), "agentic-cpp-sandbox image is not built")
class ImageTests(unittest.TestCase):
    def test_compile_and_run(self):
        code = '#include <iostream>\nint main(){std::cout<<"hi\\n";}\n'
        with Sandbox(code) as sandbox:
            compiled = sandbox.compile()
            self.assertTrue(compiled["ok"], compiled)
            runs = sandbox.run_all(["\n"])
        self.assertEqual(runs[0]["status"], "success")
        self.assertIn("hi", runs[0]["stdout"])

    def test_compile_error_and_nonzero_exit(self):
        with Sandbox("int main(){") as sandbox:
            compiled = sandbox.compile()
        self.assertFalse(compiled["ok"])
        self.assertEqual(compiled["status"], "compilation_error")

        with Sandbox("int main(){return 1;}\n") as sandbox:
            self.assertTrue(sandbox.compile()["ok"])
            runs = sandbox.run_all(["\n"])
        self.assertEqual(runs[0]["status"], "runtime_error")

    def test_timeout_is_reported(self):
        with Sandbox("int main(){for(;;){}}\n") as sandbox:
            self.assertTrue(sandbox.compile()["ok"])
            runs = sandbox.run_all([""], per_test_timeout=2)
        self.assertEqual(runs[0]["status"], "timeout")

    def test_oracle_runs_in_the_container(self):
        source = "def oracle(test_input: str) -> str:\n    return test_input.strip()\n"
        rows = run_oracles([source, source], ["4\n"])
        self.assertTrue(rows[0][0]["ok"], rows)
        self.assertEqual(rows[0][0]["output"].strip(), "4")
        self.assertEqual(rows[1][0]["output"].strip(), "4")


if __name__ == "__main__":
    unittest.main()
