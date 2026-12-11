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
    "sys",
    "os",
    "subprocess",
    "importlib",
    "ctypes",
    "types",
    "inspect",
    "weakref",
    "marshal",
    "pickle",
    "builtins",
}


_FORBIDDEN_ATTR_NAMES: Set[str] = {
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
    "object",
    "__builtins__",
    "__loader__",
    "__spec__",
    "sys",
    "os",
    "subprocess",
    "importlib",
    "ctypes",
    "types",
    "inspect",
    "weakref",
    "marshal",
    "pickle",
    "builtins",
    "bltns",
    "enum",
    "codecs",
    "functools",
    "copyreg",
    "random",
    "abc",
    "contextmanager",
    "main",
    "gi_frame",
    "gi_code",
    "cr_frame",
    "cr_code",
    "ag_frame",
    "ag_code",
    "tb_frame",
    "f_globals",
    "f_builtins",
    "f_locals",
    "f_back",
    "f_code",
    "func_globals",
    "func_code",
}


class HardenedASTGate:
    """Static AST analyzer rejecting unsafe imports, calls, format traversal, and frame/dunder escapes."""

    @staticmethod
    def _has_unsafe_format_string(fmt_str: str) -> bool:
        import string as _string
        try:
            for _, field_name, _, _ in _string.Formatter().parse(fmt_str):
                if field_name and ("." in field_name or "[" in field_name or "__" in field_name):
                    return True
        except Exception:
            return True
        return False

    @classmethod
    def check(cls, code: str, extra_allowed_imports: Optional[Set[str]] = None) -> Tuple[bool, str]:
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"SyntaxError: {e}"

        allowed = ALLOWED_IMPORTS | (extra_allowed_imports or set())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in allowed:
                        return False, f"Forbidden import: {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                if root not in allowed:
                    return False, f"Forbidden from-import: {node.module}"
            elif isinstance(node, ast.Name):
                if node.id in FORBIDDEN_NAMES or node.id in _FORBIDDEN_ATTR_NAMES or (
                    node.id.startswith("__") and node.id.endswith("__")
                ):
                    return False, f"Forbidden identifier: {node.id}"
            elif isinstance(node, ast.Attribute):
                if node.attr.startswith("__") or (
                    node.attr in _FORBIDDEN_ATTR_NAMES
                    and not (
                        node.attr == "compile"
                        and isinstance(node.value, ast.Name)
                        and node.value.id == "re"
                    )
                ):
                    return False, f"Forbidden attribute access: {node.attr}"
                if node.attr == "type" and not extra_allowed_imports:
                    return False, "Forbidden attribute access: type"
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_NAMES:
                    return False, f"Forbidden call: {node.func.id}()"
                if isinstance(node.func, ast.Attribute) and node.func.attr in ("format", "format_map"):
                    if isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str):
                        if cls._has_unsafe_format_string(node.func.value.value):
                            return False, "Forbidden attribute/item traversal inside format string"
                    else:
                        return False, "Forbidden dynamic str.format() call"
            elif isinstance(node, ast.Subscript):
                sl = node.slice
                if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                    if sl.value in _FORBIDDEN_ATTR_NAMES or sl.value.startswith("__"):
                        return False, f"Forbidden subscript key: {sl.value}"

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
import ast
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
import types
import typing

def _safe_mod(mod, extra_block=()):
    blocked = {
        "sys", "os", "subprocess", "importlib", "ctypes", "types",
        "inspect", "weakref", "marshal", "pickle", "builtins", "open",
        "argparse", "typing", "bltns", "enum", "codecs", "functools",
        "copyreg", "random", "abc", "contextmanager", "main",
    } | set(extra_block)
    attrs = {}
    for k in dir(mod):
        if k.startswith("_") or k in blocked:
            continue
        val = getattr(mod, k)
        if isinstance(val, types.ModuleType):
            continue
        attrs[k] = val
    return types.SimpleNamespace(**attrs)

def _exec_with_safe_imports(src, label, env):
    tree = ast.parse(src)
    kept_body = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                as_name = alias.asname or root
                if root in env:
                    env[as_name] = env[root]
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            mod_obj = env.get(root)
            if mod_obj is not None:
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    as_name = alias.asname or alias.name
                    if hasattr(mod_obj, alias.name):
                        env[as_name] = getattr(mod_obj, alias.name)
        else:
            kept_body.append(node)
    mod_ast = ast.Module(body=kept_body, type_ignores=[])
    ast.fix_missing_locations(mod_ast)
    exec(compile(mod_ast, label, "exec"), env, env)

def _main():
    payload = json.loads(sys.stdin.read())
    cpu_limit = int(payload.get("cpu_limit_s", 2))
    mem_mb = int(payload.get("mem_limit_mb", 256))
    repo_mode = bool(payload.get("repo_mode", False))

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
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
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
        "SyntaxError": SyntaxError,
    }
    if repo_mode:
        safe_builtins["__build_class__"] = __build_class__
        safe_builtins["object"] = object

    env = {
        "__name__": "__sleepbrain_sandbox__",
        "__builtins__": safe_builtins,
        "re": _safe_mod(re),
        "math": _safe_mod(math),
        "datetime": _safe_mod(datetime),
        "copy": _safe_mod(copy),
        "json": _safe_mod(json),
        "collections": _safe_mod(collections),
        "itertools": _safe_mod(itertools),
        "statistics": _safe_mod(statistics),
    }
    if repo_mode:
        env["ast"] = _safe_mod(ast)
        env["typing"] = _safe_mod(typing)

    extra_code = payload.get("extra_code", "")
    code = payload["code"]
    fn_name = payload["fn_name"]
    args = payload.get("args", [])
    kwargs = payload.get("kwargs", {})

    out_buf = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = out_buf
    try:
        if extra_code:
            _exec_with_safe_imports(extra_code, "<sleepbrain_lib>", env)
        _exec_with_safe_imports(code, "<sleepbrain_sandbox>", env)
        fn = env.get(fn_name)
        if not callable(fn):
            raise ValueError(f"Callable `{fn_name}` not found.")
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
    def _run_impl(
        cls,
        code: str,
        fn_name: str,
        args: Tuple[Any, ...] = (),
        kwargs: Optional[Dict[str, Any]] = None,
        extra_code: str = "",
        timeout_s: float = 3.0,
        cpu_limit_s: int = 2,
        mem_limit_mb: int = 256,
        repo_mode: bool = False,
    ) -> SandboxResult:
        t0 = time.perf_counter()
        extra_allowed = {"ast", "typing", "synthesized_repo_skills"} if repo_mode else None

        # 1. Static AST Safety Gate on BOTH extra_code and candidate code
        if extra_code:
            ok_ex, reason_ex = HardenedASTGate.check(extra_code, extra_allowed_imports=extra_allowed)
            if not ok_ex:
                return SandboxResult(
                    ok=False,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=f"ASTSafetyGate blocked library code: {reason_ex}",
                )

        ok_c, reason_c = HardenedASTGate.check(code, extra_allowed_imports=extra_allowed)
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
            "repo_mode": repo_mode,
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
        return cls._run_impl(
            code=code,
            fn_name=fn_name,
            args=args,
            kwargs=kwargs,
            extra_code=extra_code,
            timeout_s=timeout_s,
            cpu_limit_s=cpu_limit_s,
            mem_limit_mb=mem_limit_mb,
            repo_mode=False,
        )

    @classmethod
    def run_repo(
        cls,
        code: str,
        fn_name: str,
        files: Dict[str, str],
        kwargs: Optional[Dict[str, Any]] = None,
        extra_code: str = "",
        timeout_s: float = 3.0,
        cpu_limit_s: int = 2,
        mem_limit_mb: int = 256,
    ) -> SandboxResult:
        return cls._run_impl(
            code=code,
            fn_name=fn_name,
            args=(files,),
            kwargs=kwargs,
            extra_code=extra_code,
            timeout_s=timeout_s,
            cpu_limit_s=cpu_limit_s,
            mem_limit_mb=mem_limit_mb,
            repo_mode=True,
        )
