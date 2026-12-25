"""Compile and run untrusted C++ and oracle code in one local image.

The image is the Dockerfile in this repo, tagged agentic-cpp-sandbox.
Nothing here uses the host Python exec. Oracle code and student code run
only inside the container.
"""

import json
import os
import subprocess
import tempfile
import uuid
from pathlib import Path

DEFAULT_IMAGE = "agentic-cpp-sandbox"
OUTPUT_LIMIT = 1_000_000

CASE_RUNNER = f"OUTPUT_LIMIT = {OUTPUT_LIMIT}\n" + r'''
import json
import os
import signal
import subprocess
import sys
import tempfile

FILE_LIMIT = 64 * 1024 * 1024


def limit_files():
    """Stop a program that prints forever before it fills the disk."""
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_LIMIT, FILE_LIMIT))


def main():
    binary, inputs_path, limit, output_path, memory = sys.argv[1:]
    with open(inputs_path, encoding="utf-8") as handle:
        cases = json.load(handle)
    if not os.path.exists(binary):
        rows = [{"status": "runtime_error", "stdout": "", "stderr": f"missing {binary}"} for _ in cases]
        _dump(output_path, rows)
        return
    seconds = float(limit)
    rows = []
    for case in cases:
        with tempfile.TemporaryFile(mode="w+", dir="/tmp", encoding="utf-8", errors="replace", newline="") as out, \
             tempfile.TemporaryFile(mode="w+", dir="/tmp", encoding="utf-8", errors="replace") as err:
            proc = subprocess.Popen(
                [binary], stdin=subprocess.PIPE, stdout=out, stderr=err,
                text=True, encoding="utf-8", errors="replace", start_new_session=True,
                preexec_fn=limit_files,
            )
            timed_out = False
            try:
                proc.communicate(case, timeout=seconds)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill(proc)
            out.seek(0)
            stdout = out.read(OUTPUT_LIMIT + 1)
            err.seek(0)
            stderr = err.read(4000)
        killed = not timed_out and proc.returncode in {-9, 137}
        if killed:
            stderr = f"Killed: probably out of memory (limit {memory})\n" + stderr
            status = "runtime_error"
        elif len(stdout) > OUTPUT_LIMIT:
            status = "output_limit"
            stdout = ""
            stderr = f"Stdout exceeded the {OUTPUT_LIMIT:,}-character limit.\n" + stderr
        elif timed_out:
            status = "timeout"
            stderr = "Timed out.\n" + stderr
        elif proc.returncode == 0:
            status = "success"
        else:
            stderr = stderr or f"exit {proc.returncode}"
            status = "runtime_error"
        rows.append({"status": status, "stdout": stdout, "stderr": stderr[:4000], "killed": killed})
    _dump(output_path, rows)


def _kill(proc):
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        pass


def _dump(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle)


if __name__ == "__main__":
    main()
'''

ORACLE_RUNNER = f"OUTPUT_LIMIT = {OUTPUT_LIMIT}\n" + r'''
import importlib.util
import json
import os
import signal
import sys


class CaseTimeout(Exception):
    pass


def _alarm(signum, frame):
    raise CaseTimeout("case timed out")


def main():
    module_path, inputs_path, output_path = sys.argv[1:]
    with open(inputs_path, encoding="utf-8") as handle:
        cases = json.load(handle)
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    signal.signal(signal.SIGALRM, _alarm)
    try:
        spec = importlib.util.spec_from_file_location("oracle_mod", module_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        fn = getattr(module, "oracle", None)
        if not callable(fn):
            raise RuntimeError("oracle() was not defined")
    except Exception as exc:
        rows = [{"ok": False, "error": f"{type(exc).__name__}: {exc}"} for _ in cases]
        _dump(output_path, rows)
        return
    rows = []
    for case in cases:
        signal.alarm(3)
        try:
            output = str(fn(case))
            if len(output) > OUTPUT_LIMIT:
                rows.append({"ok": False, "error": f"Oracle output exceeded the {OUTPUT_LIMIT:,}-character limit."})
            else:
                rows.append({"ok": True, "output": output})
        except CaseTimeout:
            rows.append({"ok": False, "error": "case timed out"})
        except Exception as exc:
            rows.append({"ok": False, "error": f"{type(exc).__name__}: {exc}"[:4000]})
        finally:
            signal.alarm(0)
    _dump(output_path, rows)


def _dump(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle)


if __name__ == "__main__":
    main()
'''


class SandboxError(RuntimeError):
    pass


def image_name() -> str:
    return os.getenv("SANDBOX_IMAGE", DEFAULT_IMAGE)


def docker_bind(host_path: str) -> str:
    return os.path.abspath(host_path).replace("\\", "/")


def run_args(name: str, workdir: str, command: list[str], image: str, memory: str, extra_env=None) -> list[str]:
    args = [
        "docker", "run", "--name", name, "--rm",
        "--pull=never",
        "--network=none",
        f"--memory={memory}",
        f"--memory-swap={memory}",
        "--pids-limit=64",
        "--cpus=1",
        "--cap-drop=ALL",
        "--security-opt", "no-new-privileges",
        "-v", f"{docker_bind(workdir)}:/work",
        "-w", "/work",
    ]
    for item in extra_env or []:
        args.extend(["-e", item])
    args.append(image)
    args.extend(command)
    return args


def _write(directory: str, name: str, content: str) -> None:
    path = Path(directory) / name
    path.write_text(content, encoding="utf-8", newline="\n")


def _kill_container(name: str) -> None:
    subprocess.run(["docker", "kill", name], capture_output=True, text=True, timeout=20)
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=20)


def _environment_error(stderr: str) -> str | None:
    text = stderr.lower()
    if "no such image" in text or "unable to find image" in text or "pull access denied" in text:
        return (
            "Sandbox image is not built. From the project directory run: "
            "docker build -t agentic-cpp-sandbox ."
        )
    if "cannot connect to the docker daemon" in text or "error during connect" in text or "the docker daemon" in text:
        return "Docker is not running. Start Docker Desktop and try again."
    return None


def _invoke(workdir: str, command: list[str], timeout: float, memory: str, names: list[str], extra_env=None) -> dict:
    name = f"cpp-{uuid.uuid4().hex[:12]}"
    names.append(name)
    args = run_args(name, workdir, command, image_name(), memory, extra_env)
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
        )
    except subprocess.TimeoutExpired:
        _kill_container(name)
        return {
            "ok": False,
            "status": "timeout",
            "stdout": "",
            "stderr": "Timed out. The container was killed.",
            "returncode": None,
        }
    except FileNotFoundError as exc:
        raise SandboxError("Docker is not on PATH. Install Docker Desktop and start it.") from exc
    stdout = (proc.stdout or "")[:8000]
    stderr = (proc.stderr or "")[:4000]
    if proc.returncode != 0:
        problem = _environment_error(stderr + "\n" + stdout)
        if problem:
            raise SandboxError(problem)
        if proc.returncode == 125:  # Docker itself failed, so the program never ran.
            raise SandboxError(f"Docker could not start the container: {stderr[:500]}")
    if proc.returncode in {-9, 137}:
        stderr = (f"Killed: probably out of memory (limit {memory})\n" + stderr)[:4000]
    return {
        "ok": proc.returncode == 0,
        "status": "success" if proc.returncode == 0 else "error",
        "stdout": stdout,
        "stderr": stderr,
        "returncode": proc.returncode,
    }


def _cleanup(names: list[str]) -> None:
    for name in names:
        try:
            _kill_container(name)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _blank_runs(count: int, status: str, stderr: str) -> list[dict]:
    return [{"status": status, "stdout": "", "stderr": stderr} for _ in range(count)]


class Sandbox:
    def __init__(self, source: str):
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = self._tmp.name
        self._names: list[str] = []
        _write(self.workdir, "solution.cpp", source)
        _write(self.workdir, "run_cases.py", CASE_RUNNER)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False

    def close(self) -> None:
        _cleanup(self._names)
        try:
            self._tmp.cleanup()
        except PermissionError:
            pass

    def compile(self, sanitizer: bool = False) -> dict:
        binary = "solution_san" if sanitizer else "solution"
        command = ["g++", "-std=c++17", "-fno-diagnostics-color"]
        memory = "768m" if sanitizer else "512m"
        if sanitizer:
            command += ["-O1", "-g", "-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
        else:
            command += ["-O2", "-Wall", "-Wextra"]
        command += ["-o", binary, "solution.cpp"]
        result = _invoke(self.workdir, command, timeout=40, memory=memory, names=self._names)
        if result["status"] == "timeout":
            return {"ok": False, "status": "timeout", "log": "Compiler timed out. The container was killed."}
        if result["returncode"] != 0:
            log = result["stderr"] or result["stdout"] or "Compilation failed."
            return {
                "ok": False, "status": "compilation_error", "log": log[:8000],
                "killed": result["returncode"] in {-9, 137},
            }
        return {"ok": True, "status": "success", "log": ""}

    def run_all(self, inputs: list[str], binary: str = "./solution", per_test_timeout: float = 3, memory: str = "256m", extra_env=None) -> list[dict]:
        count = len(inputs)
        if count == 0:
            return []
        _write(self.workdir, "inputs.json", json.dumps(inputs))
        (Path(self.workdir) / "case_out.json").unlink(missing_ok=True)
        result = _invoke(
            self.workdir,
            ["python3", "run_cases.py", binary, "inputs.json", str(per_test_timeout), "case_out.json", memory],
            timeout=per_test_timeout * count + 20,
            memory=memory,
            names=self._names,
            extra_env=extra_env,
        )
        if result["status"] == "timeout":
            return _blank_runs(count, "timeout", "Sandbox timed out. The container was killed.")
        return _read_case_rows(self.workdir, count, result)


def _read_case_rows(workdir: str, count: int, result: dict) -> list[dict]:
    path = Path(workdir) / "case_out.json"
    if path.exists():
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, list):
            rows = []
            for index in range(count):
                item = parsed[index] if index < len(parsed) and isinstance(parsed[index], dict) else None
                if item is None:
                    rows.append({"status": "runtime_error", "stdout": "", "stderr": "missing result"})
                else:
                    rows.append(
                        {
                            "status": item.get("status") or "runtime_error",
                            "stdout": str(item.get("stdout") or ""),
                            "stderr": str(item.get("stderr") or ""),
                            "killed": bool(item.get("killed")),
                        }
                    )
            return rows
    detail = result.get("stderr") or result.get("stdout") or "sandbox run failed"
    return _blank_runs(count, "runtime_error", detail[:4000])


def run_oracles(sources: list[str], inputs: list[str]) -> list[list[dict]]:
    if not inputs:
        return [[] for _ in sources]
    names: list[str] = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "oracle_runner.py", ORACLE_RUNNER)
            _write(tmp, "inputs.json", json.dumps(inputs))
            outer = min(45, 4 * len(inputs) + 10)
            results = []
            for index, source in enumerate(sources):
                filename = f"oracle_{index}.py"
                outfile = f"out_{index}.json"
                _write(tmp, filename, source)
                invoked = _invoke(
                    tmp,
                    ["python3", "oracle_runner.py", filename, "inputs.json", outfile],
                    timeout=outer,
                    memory="256m",
                    names=names,
                )
                results.append(_read_oracle_rows(tmp, outfile, inputs, invoked))
            return results
    finally:
        _cleanup(names)


def _read_oracle_rows(workdir: str, filename: str, inputs: list[str], invoked: dict) -> list[dict]:
    if invoked["status"] == "timeout":
        return [{"ok": False, "error": "oracle timed out"} for _ in inputs]
    path = Path(workdir) / filename
    parsed = None
    if path.exists():
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            parsed = None
    rows = []
    for index in range(len(inputs)):
        item = parsed[index] if isinstance(parsed, list) and index < len(parsed) and isinstance(parsed[index], dict) else None
        if item is None:
            detail = invoked.get("stderr") or "oracle runner produced no result"
            rows.append({"ok": False, "error": detail[:500]})
        elif item.get("ok"):
            rows.append({"ok": True, "output": str(item.get("output", ""))})
        else:
            rows.append({"ok": False, "error": str(item.get("error") or "oracle failed")})
    return rows


def run_cpp_code(source_code: str, test_input: str = "") -> dict:
    """Run one program against one input. Kept for the old notebook import."""
    try:
        with Sandbox(source_code) as sandbox:
            compiled = sandbox.compile()
            if not compiled["ok"]:
                status = "timeout" if compiled["status"] == "timeout" else "compilation_error"
                return {"status": status, "logs": compiled["log"]}
            run = sandbox.run_all([test_input])[0]
    except SandboxError as exc:
        return {"status": "sandbox_error", "logs": str(exc)}
    if run["status"] != "success":
        return {"status": run["status"], "logs": run["stderr"] or run["stdout"]}
    return {"status": "success", "logs": run["stdout"]}
