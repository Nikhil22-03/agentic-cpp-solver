"""One-input wrapper around the sandbox.

The pipeline does not import this module. graph.ipynb still does.
"""

from docker_sandbox import run_cpp_code

__all__ = ["run_cpp_code"]
