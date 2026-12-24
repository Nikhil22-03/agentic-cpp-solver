"""Container-side runner. The host requests another case only after scoring the last."""

import json
import os
import resource
import signal
import subprocess
import sys
from tempfile import TemporaryFile

LIMIT = 64 * 1024 * 1024
BINARY = "/tmp/bench-solution"


def send(status, payload=b""):
    sys.stdout.buffer.write(f"{status} {len(payload)}\n".encode("ascii"))
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT, LIMIT))
    # AtCoder allows deep recursion; the default 8 MB stack would crash correct programs.
    hard = resource.getrlimit(resource.RLIMIT_STACK)[1]
    resource.setrlimit(resource.RLIMIT_STACK, (hard, hard))


def cpu_time():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def oom_kills():
    try:
        with open("/sys/fs/cgroup/memory.events", encoding="ascii") as handle:
            return dict(line.split() for line in handle).get("oom_kill", "0")
    except OSError:
        return "0"


def execute(case):
    with TemporaryFile() as stdin, TemporaryFile() as stdout, TemporaryFile() as stderr:
        stdin.write(case.encode("utf-8"))
        stdin.seek(0)
        cpu_start = cpu_time()
        oom_start = oom_kills()
        proc = subprocess.Popen(
            [BINARY], stdin=stdin, stdout=stdout, stderr=stderr,
            start_new_session=True, preexec_fn=limits,
        )
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            status = "timeout"
        else:
            status = "success" if proc.returncode == 0 else "runtime_error"
            if proc.returncode == -signal.SIGKILL and oom_kills() != oom_start:
                send("runtime_error", b"Out of memory (1 GB).")
                return
            if proc.returncode == -signal.SIGXCPU or (
                proc.returncode == -signal.SIGKILL and cpu_time() - cpu_start >= 4.95
            ):
                status = "timeout"
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()

        if status == "success":
            stdout.seek(0)
            send(status, stdout.read(LIMIT))
        elif status == "timeout":
            send(status, b"CPU or wall time limit exceeded.")
        else:
            stderr.seek(0)
            send(status, stderr.read(1000) or f"exit {proc.returncode}".encode("ascii"))


def main():
    with TemporaryFile() as log:
        try:
            result = subprocess.run(
                ["g++", "-O2", "-std=c++17", "-o", BINARY, "/work/solution.cpp"],
                stdout=log, stderr=subprocess.STDOUT, timeout=60,
            )
        except subprocess.TimeoutExpired:
            send("compile_error", b"Compiler timed out after 60 seconds.")
            return
        if result.returncode:
            log.seek(0)
            send("compile_error", log.read(1000) or f"Compiler exit {result.returncode}".encode("ascii"))
            return
    send("ready")
    for line in sys.stdin.buffer:
        execute(json.loads(line))


if __name__ == "__main__":
    main()
