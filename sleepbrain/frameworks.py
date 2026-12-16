"""
SleepBrain v1.5.0: Zero-Dependency Multi-Framework Tool Runtime.

Unified schema export & live tool-call dispatch across:
  - OpenAI tool-calling (`function` schema + `role="tool"` message)
  - Anthropic tool-use (`tool_use` -> `tool_result` block)
  - LangGraph / LangChain (`args_schema` tool spec + `ToolMessage`-shaped output)
  - MCP (`skill:<name>` schema & payload)

Every framework routes through the same persistent SQLite WAL `SkillStore`,
isolated `SubprocessSandbox`, and `DriftGuard` self-quarantine protection.
"""

import ast
import json
import math
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sleepbrain.contracts import extract_default_kwargs, validate_contract
from sleepbrain.healer import _allowed_kwarg_names
from sleepbrain.skill_store import SkillRecord, SkillStore, validate_skill_name


SUPPORTED_FRAMEWORKS = ("mcp", "openai", "anthropic", "langgraph", "langchain")


def _reject_nonfinite_json_const(arg: str):
    raise ValueError(f"Non-finite JSON constant {arg!r} not allowed in tool arguments")


def _assert_finite(val: Any, path: str = "$") -> None:
    if val is None or isinstance(val, (bool, int, str)):
        return
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"Non-finite float {val!r} at {path}")
        return
    if isinstance(val, list):
        for i, item in enumerate(val):
            _assert_finite(item, f"{path}[{i}]")
        return
    if isinstance(val, dict):
        for k, v in val.items():
            if not isinstance(k, str):
                raise ValueError(f"Non-string key {k!r} at {path}")
            _assert_finite(v, f"{path}.{k}")
        return
    raise ValueError(f"Unsupported non-JSON value type {type(val).__name__} at {path}")


def lifted_param_properties(sk: SkillRecord) -> Dict[str, Any]:
    defaults = extract_default_kwargs(sk.source_code, sk.name)
    props: Dict[str, Any] = {}
    try:
        tree = ast.parse(sk.source_code)
        fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == sk.name), None)
        if fn:
            for a in list(fn.args.args[1:]) + list(fn.args.kwonlyargs):
                dval = defaults.get(a.arg)
                desc = f"Optional lifted parameter `{a.arg}` (default={dval!r})."
                if isinstance(dval, bool):
                    props[a.arg] = {"type": "boolean", "description": desc}
                elif isinstance(dval, int):
                    props[a.arg] = {"type": "integer", "description": desc}
                elif isinstance(dval, float):
                    props[a.arg] = {"type": "number", "description": desc}
                elif isinstance(dval, str):
                    props[a.arg] = {"type": "string", "description": desc}
                else:
                    props[a.arg] = {"description": desc}
    except SyntaxError:
        pass
    return props


def skill_input_schema(sk: SkillRecord) -> Dict[str, Any]:
    lifted_props = lifted_param_properties(sk)
    if sk.is_repo:
        props: Dict[str, Any] = {
            "files": {"type": "object", "description": "Dict mapping relative file paths to source strings."},
            **lifted_props,
            "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
            "day": {"type": "integer", "description": "Optional logical day counter."},
            "contract": {"type": "array", "description": "Optional declarative JSON postcondition rules."},
        }
        return {"type": "object", "properties": props, "required": ["files"]}
    props = {
        "rows": {"type": ["array", "object"], "description": "List of input row dicts (or a single dict)."},
        **lifted_props,
        "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
        "day": {"type": "integer", "description": "Optional logical day counter."},
        "contract": {"type": "array", "description": "Optional declarative JSON postcondition rules."},
    }
    return {"type": "object", "properties": props, "required": ["rows"]}


def export_framework_schemas(store: SkillStore, fmt: str = "mcp") -> List[Dict[str, Any]]:
    """Export active compiled skills in `mcp`, `openai`, `anthropic`, or `langgraph`/`langchain` format."""
    norm_fmt = fmt.lower() if isinstance(fmt, str) else fmt
    if norm_fmt not in SUPPORTED_FRAMEWORKS:
        raise ValueError(
            f"Unsupported schema format {fmt!r}; expected one of {SUPPORTED_FRAMEWORKS}"
        )

    schemas: List[Dict[str, Any]] = []
    for sk in store.list_skills(status="active"):
        input_schema = skill_input_schema(sk)
        badge = f"v{sk.version} Composite d{sk.depth}" if sk.depth >= 2 else f"v{sk.version}"
        desc_str = f"[SleepBrain {badge}] {sk.docstring} | Signature: {sk.signature}"

        if norm_fmt == "openai":
            schemas.append({
                "type": "function",
                "function": {
                    "name": sk.name,
                    "description": desc_str,
                    "parameters": input_schema,
                },
            })
        elif norm_fmt == "anthropic":
            schemas.append({
                "name": sk.name,
                "description": desc_str,
                "input_schema": input_schema,
            })
        elif norm_fmt in ("langgraph", "langchain"):
            schemas.append({
                "name": sk.name,
                "description": desc_str,
                "args_schema": input_schema,
                "metadata": {
                    "provider": "sleepbrain",
                    "version": int(sk.version),
                    "depth": int(sk.depth),
                    "dependencies": list(sk.dependencies or []),
                    "is_repo": bool(sk.is_repo),
                },
            })
        else:  # mcp
            schemas.append({
                "name": f"skill:{sk.name}",
                "description": desc_str,
                "inputSchema": input_schema,
            })
    return schemas


def _parse_framework_payload(payload: Dict[str, Any], fmt: str = "auto") -> Tuple[str, str, str, Dict[str, Any]]:
    """Extract `(detected_fmt, call_id, skill_name, args_dict)` from any framework tool-call envelope."""
    if not isinstance(payload, dict):
        raise ValueError("Tool-call payload must be a dict")

    f = fmt.lower() if isinstance(fmt, str) else "auto"
    if f != "auto" and f not in SUPPORTED_FRAMEWORKS:
        raise ValueError(f"Unsupported framework format {fmt!r}; expected 'auto' or one of {SUPPORTED_FRAMEWORKS}")

    detected = f
    if detected == "auto":
        if "function" in payload and isinstance(payload["function"], dict):
            detected = "openai"
        elif payload.get("type") == "tool_use" or ("input" in payload and "arguments" not in payload and "args" not in payload):
            detected = "anthropic"
        elif "args" in payload and "arguments" not in payload:
            detected = "langgraph"
        else:
            detected = "mcp"

    call_id = str(payload.get("id") or payload.get("tool_call_id") or "")
    raw_name: Any = None
    raw_args: Any = None

    if detected == "openai":
        fn_block = payload.get("function")
        if not isinstance(fn_block, dict):
            raise ValueError("OpenAI tool_call payload missing dict `function` block")
        raw_name = fn_block.get("name")
        raw_args = fn_block.get("arguments", {})
    elif detected == "anthropic":
        raw_name = payload.get("name")
        raw_args = payload.get("input", {})
    elif detected in ("langgraph", "langchain"):
        raw_name = payload.get("name")
        raw_args = payload.get("args", {})
    else:  # mcp
        raw_name = payload.get("name")
        raw_args = payload.get("arguments", {})

    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError("Tool-call payload missing string tool `name`")
    skill_name = raw_name[len("skill:"):] if raw_name.startswith("skill:") else raw_name
    validate_skill_name(skill_name)

    if isinstance(raw_args, str):
        parsed_args = json.loads(raw_args, parse_constant=_reject_nonfinite_json_const)
    elif isinstance(raw_args, dict):
        parsed_args = raw_args
    elif raw_args is None:
        parsed_args = {}
    else:
        raise ValueError("Tool arguments must be a dict or JSON object string")

    if not isinstance(parsed_args, dict):
        raise ValueError("Parsed tool arguments must be a JSON object")
    _assert_finite(parsed_args, path="$.arguments")
    return detected, call_id, skill_name, parsed_args


def _format_response_message(
    detected_fmt: str,
    call_id: str,
    skill_name: str,
    ok: bool,
    val: Any,
    msg: str,
    quarantined: bool,
    latency_ms: float,
) -> Dict[str, Any]:
    body_obj = {
        "ok": ok,
        "skill_name": skill_name,
        "result": val if ok else None,
        "error": None if ok else msg,
        "quarantined": quarantined,
        "latency_ms": round(latency_ms, 2),
    }
    serialized = json.dumps(body_obj, ensure_ascii=True, allow_nan=False)

    if detected_fmt == "openai":
        return {
            "role": "tool",
            "tool_call_id": call_id,
            "name": skill_name,
            "content": serialized,
        }
    if detected_fmt == "anthropic":
        return {
            "type": "tool_result",
            "tool_use_id": call_id,
            "is_error": not ok,
            "content": serialized,
        }
    if detected_fmt in ("langgraph", "langchain"):
        return {
            "role": "tool",
            "tool_call_id": call_id,
            "name": skill_name,
            "content": serialized,
            "status": "success" if ok else "error",
        }
    return body_obj


def dispatch_framework_tool_call(
    engine: Any,
    payload: Dict[str, Any],
    fmt: str = "auto",
    day: Optional[int] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Execute an OpenAI, Anthropic, LangGraph/LangChain, or MCP tool call
    through `engine.call_skill(...)` and return both normalized metadata and a
    framework-native response message (`response_message`).
    """
    t0 = time.perf_counter()
    detected_fmt, call_id, skill_name, args_dict = _parse_framework_payload(payload, fmt=fmt)

    def _err_resp(err_msg: str, is_quarantined: bool = False) -> Dict[str, Any]:
        latency_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "ok": False,
            "framework": detected_fmt,
            "skill_name": skill_name,
            "tool_call_id": call_id,
            "result": None,
            "error": err_msg,
            "quarantined": is_quarantined,
            "message": err_msg,
            "latency_ms": round(latency_ms, 2),
            "response_message": _format_response_message(
                detected_fmt, call_id, skill_name, False, None, err_msg, is_quarantined, latency_ms
            ),
        }

    sk = engine.store.get(skill_name)
    if sk is None:
        return _err_resp(f"Skill `{skill_name}` not found")
    if sk.status != "active":
        return _err_resp(f"Skill `{skill_name}` is {sk.status} (fallback to AI)", is_quarantined=(sk.status == "quarantined"))

    if sk.is_repo:
        if "files" not in args_dict or not isinstance(args_dict["files"], dict):
            return _err_resp(f"Repo skill `{skill_name}` requires a `files` dict")
        for fp, src in args_dict["files"].items():
            if not isinstance(fp, str) or not isinstance(src, str):
                return _err_resp(f"Repo skill `{skill_name}` requires string paths and string file contents")
        primary_input = args_dict["files"]
    else:
        if "rows" not in args_dict or not isinstance(args_dict["rows"], (list, dict)):
            return _err_resp(f"Tool `{skill_name}` requires `rows` (list or dict)")
        primary_input = args_dict["rows"]

    raw_kw = args_dict.get("kwargs")
    if raw_kw is not None and not isinstance(raw_kw, dict):
        return _err_resp("Tool argument `kwargs` must be a dict")
    reserved_keys = {"rows", "files", "kwargs", "day", "contract", "session_id"}
    call_kwargs: Dict[str, Any] = {}
    for k, v in args_dict.items():
        if k not in reserved_keys:
            call_kwargs[k] = v
    if raw_kw:
        call_kwargs.update(raw_kw)

    allowed_kw = _allowed_kwarg_names(sk.source_code, sk.name)
    defaults = extract_default_kwargs(sk.source_code, sk.name)
    for k, v in call_kwargs.items():
        if k not in allowed_kw:
            return _err_resp(f"Unknown keyword argument `{k}` for `{skill_name}`")
        if k in defaults and defaults[k] is not None:
            dflt = defaults[k]
            if v is None:
                return _err_resp(f"Keyword `{k}` must be {type(dflt).__name__} (not null)")
            if isinstance(dflt, bool):
                if not isinstance(v, bool):
                    return _err_resp(f"Keyword `{k}` must be boolean")
            elif isinstance(dflt, int):
                if isinstance(v, bool) or not isinstance(v, int):
                    return _err_resp(f"Keyword `{k}` must be integer")
            elif isinstance(dflt, float):
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
                    return _err_resp(f"Keyword `{k}` must be finite number")
            elif not isinstance(v, type(dflt)):
                return _err_resp(f"Keyword `{k}` must be {type(dflt).__name__}")

    eff_day = day if day is not None else args_dict.get("day")
    if eff_day is not None and (isinstance(eff_day, bool) or not isinstance(eff_day, int) or eff_day < 1):
        return _err_resp("Tool argument `day` must be an integer >= 1 (bool not allowed)")

    eff_contract = args_dict.get("contract")
    if eff_contract is not None:
        ok_cs, msg_cs = validate_contract(eff_contract)
        if not ok_cs:
            return _err_resp(f"Invalid `contract`: {msg_cs}")

    # Security: session_id comes strictly from the trusted caller, never untrusted tool payloads
    ok, val, msg = engine.call_skill(
        skill_name,
        primary_input,
        day=eff_day,
        contract_specs=eff_contract,
        skill_kwargs=call_kwargs,
        session_id=session_id,
    )
    latency_ms = (time.perf_counter() - t0) * 1000.0
    quarantined = bool(
        not ok and (msg.startswith("QUARANTINED") or "quarantined" in msg.lower())
    )

    return {
        "ok": ok,
        "framework": detected_fmt,
        "skill_name": skill_name,
        "tool_call_id": call_id,
        "result": val if ok else None,
        "error": None if ok else msg,
        "quarantined": quarantined,
        "message": msg,
        "latency_ms": round(latency_ms, 2),
        "response_message": _format_response_message(
            detected_fmt, call_id, skill_name, ok, val, msg, quarantined, latency_ms
        ),
    }


def dispatch_framework_tool_calls(
    engine: Any,
    payloads: Sequence[Dict[str, Any]],
    fmt: str = "auto",
    day: Optional[int] = None,
    session_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Batch dispatch a sequence of OpenAI/Anthropic/LangGraph/MCP tool calls."""
    return [
        dispatch_framework_tool_call(engine, p, fmt=fmt, day=day, session_id=session_id)
        for p in payloads
    ]
