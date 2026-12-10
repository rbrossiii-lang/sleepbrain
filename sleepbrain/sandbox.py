"""
SleepBrain v1.0 (Day 1): Hardened Isolated Subprocess Sandbox.

Replaces in-process `exec()` with a true OS-isolated `python3 -I` child process
enforcing:
  1. Static AST Safety Gate (blocks unsafe imports, file I/O, eval/exec, dunders).
  2. OS resource limits (`RLIMIT_CPU`, `RLIMIT_AS` memory cap).
  3. Hard wall-clock timeout (`subprocess.run(..., timeout=...)`).
"""

import ast
from dataclasses import dataclass
import json
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple


ALLOWED_IMPORTS: Set[str] = {
    "re",
    "math",
    "datetime",
    "copy",
    "json",
    "collections",
    "itertools",
    "statistics",
}

FORBIDDEN_NAMES: Set[str] = {
    "eval",
    "exec",
    "compile",
    "open",
    "__import__",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "dir",
    "getattr",
    "setattr",
    "delattr",
    "hasattr",
    "memoryview",
    "type",
    "object",
    "__builtins__",
    "__loader__",
    "__spec__",
}


class HardenedASTGate:
    """Static AST analyzer rejecting unsafe imports, calls, and dunder escapes."""

    @staticmethod
    def check(code: str) -> Tuple[bool, str]:
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"SyntaxError: {e}"

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in ALLOWED_IMPORTS:
                        return False, f"Forbidden import: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                if root not in ALLOWED_IMPORTS:
                    return False, f"Forbidden from-import: {node.module}"
            elif isinstance(node, ast.Name):
                if node.id in FORBIDDEN_NAMES or (
                    node.id.startswith("__") and node.id.endswith("__")
                ):
                    return False, f"Forbidden identifier: {node.id}"
            elif isinstance(node, ast.Attribute):
                if node.attr.startswith("__") or node.attr in FORBIDDEN_NAMES:
                    return False, f"Forbidden attribute access: {node.attr}"
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_NAMES:
                    return False, f"Forbidden call: {node.func.id}()"

        return True, "safe"


@dataclass
class SandboxResult:
    ok: bool
    value: Any = None
    stdout: str = ""
    stderr: str = ""
    elapsed_ms: float = 0.0
    error: str = ""


_WORKER_SCRIPT = r'''
import collections
import copy
import datetime
import io
import itertools
import json
import math
import re
import resource
import statistics
import sys

def _main():
    payload = json.loads(sys.stdin.read())
    cpu_limit = int(payload.get("cpu_limit_s", 2))
    mem_mb = int(payload.get("mem_limit_mb", 256))

    # Enforce hard OS resource limits inside the isolated child process
    try:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit))
    except Exception:
        pass
    try:
        mem_bytes = mem_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
    except Exception:
        pass

    safe_builtins = {
        "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
        "enumerate": enumerate, "float": float, "int": int, "isinstance": isinstance,
        "len": len, "list": list, "max": max, "min": min, "range": range,
        "round": round, "set": set, "sorted": sorted, "str": str, "sum": sum,
        "tuple": tuple, "zip": zip, "map": map, "filter": filter,
        "None": None, "True": True, "False": False,
        "Exception": Exception, "ValueError": ValueError, "TypeError": TypeError,
        "KeyError": KeyError, "IndexError": IndexError, "ZeroDivisionError": ZeroDivisionError,
    }
    env = {
        "__builtins__": safe_builtins,
        "re": re, "math": math, "datetime": datetime, "copy": copy,
        "json": json, "collections": collections, "itertools": itertools,
        "statistics": statistics,
    }

    extra_code = payload.get("extra_code", "")
    code = payload["code"]
    fn_name = payload["fn_name"]
    args = payload.get("args", [])
    kwargs = payload.get("kwargs", {})

    def strip_imports(src):
        return "\n".join(
            ln for ln in src.splitlines()
            if not ln.strip().startswith("import ") and not ln.strip().startswith("from ")
        )

    out_buf = io.StringIO()
    old_stdout = sys.stdout
    try:
        if extra_code:
            exec(compile(strip_imports(extra_code), "<sleepbrain_lib>", "exec"), env, env)
        exec(compile(strip_imports(code), "<sleepbrain_sandbox>", "exec"), env, env)
        fn = env.get(fn_name)
        if not callable(fn):
            raise ValueError(f"Callable `{fn_name}` not found.")
        sys.stdout = out_buf
        val = fn(*args, **kwargs)
        sys.stdout = old_stdout
        print(json.dumps({"ok": True, "value": val, "stdout": out_buf.getvalue()}))
    except BaseException as e:
        sys.stdout = old_stdout
        print(json.dumps({
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "stdout": out_buf.getvalue(),
        }))

_main()
'''


class SubprocessSandbox:
    """Executes AST-verified Python code inside an isolated `python3 -I` child process."""

    @classmethod
    def run(
        cls,
        code: str,
        fn_name: str,
        args: Tuple[Any, ...] = (),
        kwargs: Optional[Dict[str, Any]] = None,
        extra_code: str = "",
        timeout_s: float = 3.0,
        cpu_limit_s: int = 2,
        mem_limit_mb: int = 256,
    ) -> SandboxResult:
        t0 = time.perf_counter()

        # 1. Static AST Safety Gate on BOTH extra_code and candidate code
        if extra_code:
            ok_ex, reason_ex = HardenedASTGate.check(extra_code)
            if not ok_ex:
                return SandboxResult(
                    ok=False,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=f"ASTSafetyGate blocked library code: {reason_ex}",
                )

        ok_c, reason_c = HardenedASTGate.check(code)
        if not ok_c:
            return SandboxResult(
                ok=False,
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error=f"ASTSafetyGate blocked: {reason_c}",
            )

        payload = json.dumps({
            "code": code,
            "extra_code": extra_code,
            "fn_name": fn_name,
            "args": list(args),
            "kwargs": kwargs or {},
            "cpu_limit_s": cpu_limit_s,
            "mem_limit_mb": mem_limit_mb,
        })

        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", _WORKER_SCRIPT],
                input=payload,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return SandboxResult(
                ok=False,
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error=f"TimeoutError: exceeded {timeout_s}s wall-clock limit",
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if proc.returncode != 0 and not proc.stdout.strip():
            return SandboxResult(
                ok=False,
                stderr=proc.stderr,
                elapsed_ms=elapsed_ms,
                error=f"ProcessError (exit {proc.returncode}): {proc.stderr.strip()[:240]}",
            )

        try:
            data = json.loads(proc.stdout.strip().splitlines()[-1])
        except Exception:
            return SandboxResult(
                ok=False,
                stdout=proc.stdout,
                stderr=proc.stderr,
                elapsed_ms=elapsed_ms,
                error=f"Malformed sandbox output: {proc.stdout[:180]} {proc.stderr[:180]}",
            )

        if data.get("ok"):
            return SandboxResult(
                ok=True,
                value=data.get("value"),
                stdout=data.get("stdout", ""),
                stderr=proc.stderr,
                elapsed_ms=elapsed_ms,
            )
        return SandboxResult(
            ok=False,
            stdout=data.get("stdout", ""),
            stderr=proc.stderr,
            elapsed_ms=elapsed_ms,
            error=data.get("error", "Unknown sandbox error"),
        )
