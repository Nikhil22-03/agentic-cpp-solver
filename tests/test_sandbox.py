import unittest
from pathlib import Path

from docker_sandbox import docker_bind, run_args


class SandboxCommandTests(unittest.TestCase):
    def test_run_args_are_locked_down(self):
        args = run_args(
            "cpp-test",
            r"C:\tmp\work",
            ["g++", "solution.cpp"],
            image="agentic-cpp-sandbox",
            memory="512m",
        )
        self.assertIn("--network=none", args)
        self.assertIn("--pull=never", args)
        self.assertIn("--cap-drop=ALL", args)
        self.assertIn("--pids-limit=64", args)
        self.assertIn("--memory=512m", args)
        self.assertIn("--memory-swap=512m", args)
        self.assertIn("agentic-cpp-sandbox", args)
        self.assertNotIn("gcc:latest", args)
        self.assertIn("C:/tmp/work:/work", args)
        self.assertLess(args.index("agentic-cpp-sandbox"), args.index("g++"))

    def test_bind_path_uses_forward_slashes(self):
        bound = docker_bind(str(Path.cwd()))
        self.assertNotIn("\\", bound)

    def test_pipeline_does_not_exec_on_the_host(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("agent_nodes.py", "docker_sandbox.py", "grading.py", "app.py", "cli.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("exec(", text)
            self.assertNotIn("eval(", text)


if __name__ == "__main__":
    unittest.main()
