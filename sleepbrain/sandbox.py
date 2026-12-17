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
    "gi_yieldfrom",
    "gi_running",
    "gi_suspended",
    "cr_frame",
    "cr_code",
    "cr_running",
    "cr_await",
    "ag_frame",
    "ag_code",
    "ag_running",
    "ag_await",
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
            for _, field_name, format_spec, _ in _string.Formatter().parse(fmt_str):
                if field_name and ("." in field_name or "[" in field_name or "__" in field_name):
                    return True
                if format_spec and ("{" in format_spec or "}" in format_spec or "." in format_spec or "[" in format_spec or "__" in format_spec):
                    return True
        except Exception:
            return True
        return False

    @staticmethod
    def _is_forbidden_ident(name: Optional[str]) -> bool:
        if not name:
            return False
        return (
            name in FORBIDDEN_NAMES
            or name in _FORBIDDEN_ATTR_NAMES
            or name.startswith("__")
        )

    @classmethod
    def check(cls, code: str, extra_allowed_imports: Optional[Set[str]] = None) -> Tuple[bool, str]:
        if not isinstance(code, str) or len(code) > 250_000:
            return False, "Code payload invalid or exceeds 250KB limit"
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return False, f"SyntaxError: {e}"

        allowed = ALLOWED_IMPORTS | (extra_allowed_imports or set())
        verified_format_attr_ids: Set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("format", "format_map"):
                    if isinstance(node.func.value, ast.Constant) and isinstance(node.func.value.value, str):
                        if cls._has_unsafe_format_string(node.func.value.value):
                            return False, "Forbidden attribute/item traversal inside format string"
                        verified_format_attr_ids.add(id(node.func))
                    else:
                        return False, "Forbidden dynamic str.format() call"

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if alias.name == "*" or root not in allowed:
                        return False, f"Forbidden import: {alias.name}"
                    if alias.asname and (alias.asname.startswith("_") or cls._is_forbidden_ident(alias.asname)):
                        return False, f"Forbidden import alias: {alias.asname}"
            elif isinstance(node, ast.ImportFrom):
                if getattr(node, "level", 0) != 0:
                    return False, "Forbidden relative import"
                root = (node.module or "").split(".")[0]
                if root not in allowed:
                    return False, f"Forbidden from-import: {node.module}"
                for alias in node.names:
                    if alias.name == "*" or alias.name.startswith("_") or cls._is_forbidden_ident(alias.name):
                        return False, f"Forbidden from-import symbol: {alias.name}"
                    if alias.asname and (alias.asname.startswith("_") or cls._is_forbidden_ident(alias.asname)):
                        return False, f"Forbidden from-import alias: {alias.asname}"
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if getattr(node, "decorator_list", None) and not extra_allowed_imports:
                    return False, "Forbidden decorator on definition"
                for tp in getattr(node, "type_params", ()) or ():
                    tp_name = getattr(tp, "name", None)
                    if cls._is_forbidden_ident(tp_name):
                        return False, f"Forbidden type parameter name: {tp_name}"
                if cls._is_forbidden_ident(node.name) and not (
                    isinstance(node, ast.FunctionDef)
                    and node.name == "__init__"
                    and extra_allowed_imports
                ):
                    return False, f"Forbidden definition name: {node.name}"
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    all_args = list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
                    if node.args.vararg:
                        all_args.append(node.args.vararg)
                    if node.args.kwarg:
                        all_args.append(node.args.kwarg)
                    for a in all_args:
                        if cls._is_forbidden_ident(a.arg):
                            return False, f"Forbidden parameter name: {a.arg}"
            elif hasattr(ast, "TypeAlias") and isinstance(node, ast.TypeAlias):
                return False, "Forbidden type alias statement"
            elif isinstance(node, ast.ExceptHandler):
                if cls._is_forbidden_ident(node.name):
                    return False, f"Forbidden exception binding name: {node.name}"
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                for nm in node.names:
                    if cls._is_forbidden_ident(nm):
                        return False, f"Forbidden scope identifier: {nm}"
            elif isinstance(node, ast.Name):
                if cls._is_forbidden_ident(node.id):
                    return False, f"Forbidden identifier: {node.id}"
            elif isinstance(node, ast.MatchClass):
                for attr in getattr(node, "kwd_attrs", []):
                    if (
                        attr.startswith("__")
                        or attr in _FORBIDDEN_ATTR_NAMES
                        or attr in ("format", "format_map")
                        or (attr == "type" and not extra_allowed_imports)
                    ):
                        return False, f"Forbidden match class attribute: {attr}"
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)):
                if cls._is_forbidden_ident(getattr(node, "name", None)):
                    return False, f"Forbidden match binding name: {node.name}"
            elif isinstance(node, ast.MatchMapping):
                if cls._is_forbidden_ident(getattr(node, "rest", None)):
                    return False, f"Forbidden match mapping name: {node.rest}"
            elif isinstance(node, ast.Attribute):
                if node.attr in ("format", "format_map") and id(node) not in verified_format_attr_ids:
                    return False, f"Forbidden attribute access: {node.attr}"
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

def _safe_typing_ns():
    return types.SimpleNamespace(
        Any=typing.Any,
        Callable=typing.Callable,
        Dict=typing.Dict,
        Iterable=typing.Iterable,
        List=typing.List,
        Mapping=typing.Mapping,
        Optional=typing.Optional,
        Sequence=typing.Sequence,
        Set=typing.Set,
        Tuple=typing.Tuple,
        Union=typing.Union,
    )

def _exec_with_safe_imports(src, label, env):
    blocked_names = {
        "sys", "os", "subprocess", "importlib", "ctypes", "types",
        "inspect", "weakref", "marshal", "pickle", "builtins", "open",
        "__builtins__", "__name__", "eval", "exec", "compile", "getattr",
    }
    tree = ast.parse(src)
    kept_body = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                as_name = alias.asname or root
                if as_name.startswith("_") or as_name in blocked_names:
                    raise ImportError(f"Blocked import alias: {as_name}")
                if root in env:
                    env[as_name] = env[root]
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            mod_obj = env.get(root)
            if mod_obj is not None:
                for alias in node.names:
                    if alias.name == "*" or alias.name.startswith("_") or alias.name in blocked_names:
                        raise ImportError(f"Blocked import symbol: {alias.name}")
                    as_name = alias.asname or alias.name
                    if as_name.startswith("_") or as_name in blocked_names:
                        raise ImportError(f"Blocked import alias: {as_name}")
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
        env["typing"] = _safe_typing_ns()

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
        print(json.dumps({"ok": True, "value": val, "stdout": out_buf.getvalue()[:50000]}, allow_nan=False))
    except BaseException as e:
        sys.stdout = old_stdout
        print(json.dumps({
            "ok": False,
            "error": f"{type(e).__name__}: {e}",
            "stdout": out_buf.getvalue()[:50000],
        }, allow_nan=False))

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

        try:
            payload = json.dumps({
                "code": code,
                "extra_code": extra_code,
                "fn_name": fn_name,
                "args": list(args),
                "kwargs": kwargs or {},
                "cpu_limit_s": cpu_limit_s,
                "mem_limit_mb": mem_limit_mb,
                "repo_mode": repo_mode,
            }, allow_nan=False)
        except (TypeError, ValueError) as e:
            return SandboxResult(
                ok=False,
                elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                error=f"SerializationError: {e}",
            )

        try:
            proc = subprocess.run(
                [sys.executable, "-I", "-c", _WORKER_SCRIPT],
                input=payload,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                env={"LC_ALL": "C.UTF-8"},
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
