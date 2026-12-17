"""
SleepBrain v1.5.0: Zero-Dependency Multi-Framework Tool Bridge (`FrameworkToolBridge`).

Exposes Sleep-compiled, self-healing local Python skills across all major agent
frameworks using strict JSON Schemas and uniform `DriftGuard` + `SubprocessSandbox`
execution:
  - OpenAI Function/Tool Calling (`openai`) + JSON string argument dispatching
  - Anthropic Messages `tool_use` / `tool_result` (`anthropic`)
  - LangChain / LangGraph portable callable tool specs (`langchain`)
  - Model Context Protocol (`mcp`)
  - `agentskills.io` / MCP SEP-2640 companion `SKILL.md` documentation generator
"""

import hashlib
import json
import math
import time
from typing import Any, Callable, Dict, List, Optional, Set

from sleepbrain.contracts import extract_default_kwargs, validate_contract
from sleepbrain.healer import _allowed_kwarg_names
from sleepbrain.skill_store import SkillRecord


def _reject_nonfinite(tok: str):
    raise ValueError(f"Non-standard JSON constant not allowed: {tok}")


def _validate_finite(obj: Any, path: str = "arguments", _depth: int = 0):
    if _depth > 64:
        raise ValueError(f"`{path}` exceeds maximum JSON nesting depth (64)")
    if isinstance(obj, float) and not math.isfinite(obj):
        raise ValueError(f"Non-finite float `{obj}` not allowed at `{path}`")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _validate_finite(item, f"{path}[{idx}]", _depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise ValueError(f"Non-string JSON object key at `{path}`")
            _validate_finite(v, f"{path}.{k}", _depth + 1)


def _short_tool_name(name: str, used: Set[str]) -> str:
    if len(name) <= 64 and name not in used:
        used.add(name)
        return name
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:8]
    cand = f"{name[:55]}_{digest}"
    idx = 2
    while cand in used:
        suffix = f"_{digest}_{idx}"
        cand = f"{name[: 64 - len(suffix)]}{suffix}"
        idx += 1
    used.add(cand)
    return cand


class FrameworkToolBridge:
    """Adapter converting active `SleepBrainEngine` tools across OpenAI, Anthropic, LangChain, and MCP."""

    def __init__(self, engine: Any):
        self.engine = engine

    def _alias_map(self, skills: List[SkillRecord]) -> Dict[str, str]:
        used: Set[str] = set()
        alias_to_real: Dict[str, str] = {}
        for sk in sorted(skills, key=lambda s: s.name):
            alias = _short_tool_name(sk.name, used)
            alias_to_real[alias] = sk.name
        return alias_to_real

    def _build_strict_schema(self, sk: SkillRecord, strict: bool = True) -> Dict[str, Any]:
        lifted = self.engine._lifted_param_properties(sk)
        if sk.is_repo:
            props: Dict[str, Any] = {
                **lifted,
                "files": {"type": "object", "description": "Dict mapping relative file paths to source strings."},
                "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
                "day": {"type": "integer", "description": "Optional logical day counter."},
                "contract": {"type": "array", "items": {"type": "object"}, "description": "Optional declarative JSON postcondition rules."},
            }
            schema: Dict[str, Any] = {"type": "object", "properties": props, "required": ["files"]}
            if strict:
                schema["additionalProperties"] = False
            return schema
        rows_prop: Dict[str, Any] = (
            {
                "anyOf": [
                    {"type": "array", "items": {"type": "object"}},
                    {"type": "object"},
                ],
                "description": "List of input row dicts (or a single dict).",
            }
            if strict
            else {"type": ["array", "object"], "description": "List of input row dicts (or a single dict)."}
        )
        props = {
            **lifted,
            "rows": rows_prop,
            "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
            "day": {"type": "integer", "description": "Optional logical day counter."},
            "contract": {"type": "array", "items": {"type": "object"}, "description": "Optional declarative JSON postcondition rules."},
        }
        schema = {"type": "object", "properties": props, "required": ["rows"]}
        if strict:
            schema["additionalProperties"] = False
        return schema

    def export_tools(self, framework: str = "openai") -> List[Dict[str, Any]]:
        """Export all active Sleep-compiled skills in the requested framework's tool format."""
        fw = framework.strip().lower()
        if fw not in ("openai", "anthropic", "langchain", "mcp"):
            raise ValueError(f"Unsupported framework `{framework}` (expected openai|anthropic|langchain|mcp)")

        skills = self.engine.store.list_skills(status="active")
        alias_to_real = self._alias_map(skills)
        real_to_alias = {real: alias for alias, real in alias_to_real.items()}

        out: List[Dict[str, Any]] = []
        for sk in skills:
            badge = f"v{sk.version} Composite d{sk.depth}" if sk.depth >= 2 else f"v{sk.version}"
            desc = f"[SleepBrain {badge}] {sk.docstring} | Signature: {sk.signature}"
            schema = self._build_strict_schema(sk, strict=(fw != "mcp"))
            short_id = real_to_alias.get(sk.name, sk.name)
            if fw == "openai":
                out.append(
                    {
                        "type": "function",
                        "function": {
                            "name": short_id,
                            "description": desc,
                            "parameters": schema,
                        },
                    }
                )
            elif fw == "anthropic":
                out.append(
                    {
                        "name": short_id,
                        "description": desc,
                        "input_schema": schema,
                    }
                )
            elif fw == "langchain":
                def _make_fn(target_name: str) -> Callable[..., Dict[str, Any]]:
                    def _run(**call_kwargs: Any) -> Dict[str, Any]:
                        return self.dispatch_call(target_name, call_kwargs, framework="langchain")
                    _run.__name__ = target_name
                    _run.__doc__ = desc
                    return _run

                out.append(
                    {
                        "name": sk.name,
                        "description": desc,
                        "args_schema": schema,
                        "func": _make_fn(sk.name),
                        "is_repo": bool(sk.is_repo),
                        "version": int(sk.version),
                        "depth": int(sk.depth),
                    }
                )
            else:  # mcp
                out.append(
                    {
                        "name": f"skill:{sk.name}",
                        "description": desc,
                        "inputSchema": schema,
                    }
                )
        return out

    def resolve_skill_name(self, tool_name: str, framework: Optional[str] = None) -> str:
        if not isinstance(tool_name, str) or not tool_name:
            raise ValueError("Missing tool_name")
        if tool_name.startswith("skill:"):
            cand = tool_name[len("skill:"):]
            direct = self.engine.store.get(cand)
            if direct is not None:
                return direct.name
            raise ValueError(f"Unknown SleepBrain tool: {tool_name!r}")

        cand = tool_name
        fw_norm = framework.strip().lower() if isinstance(framework, str) else ""
        skills = self.engine.store.list_skills(status="active")
        alias_map = self._alias_map(skills)
        if fw_norm in ("openai", "anthropic") and cand in alias_map:
            return alias_map[cand]
        direct = self.engine.store.get(cand)
        if direct is not None and (fw_norm not in ("openai", "anthropic") or len(direct.name) <= 64):
            return direct.name
        if cand in alias_map:
            return alias_map[cand]
        if direct is not None:
            return direct.name
        raise ValueError(f"Unknown SleepBrain tool: {tool_name!r}")

    def dispatch_call(
        self,
        tool_name: str,
        arguments: Any,
        framework: str = "openai",
        day: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Execute a tool call payload cleanly through `DriftGuard` + `SubprocessSandbox`."""
        if isinstance(arguments, str):
            try:
                args_obj = json.loads(arguments, parse_constant=_reject_nonfinite)
            except (json.JSONDecodeError, ValueError) as e:
                raise ValueError(f"Invalid JSON tool arguments: {e}") from e
        elif arguments is None:
            args_obj = {}
        else:
            args_obj = arguments

        if not isinstance(args_obj, dict):
            raise ValueError("Tool arguments must decode to a JSON object")
        _validate_finite(args_obj)

        skill_name = self.resolve_skill_name(tool_name, framework=framework)
        sk = self.engine.store.get(skill_name)
        if sk is None:
            raise ValueError(f"Skill `{skill_name}` not found")

        if sk.is_repo:
            if "files" not in args_obj or not isinstance(args_obj["files"], dict):
                raise ValueError(f"Repo tool `{skill_name}` requires `files` dict")
            for fp, src in args_obj["files"].items():
                if not isinstance(fp, str) or not isinstance(src, str):
                    raise ValueError(f"Repo tool `{skill_name}` requires string file paths and contents")
            payload_arg = args_obj["files"]
        else:
            if "rows" not in args_obj or not isinstance(args_obj["rows"], (list, dict)):
                raise ValueError(f"Tool `{skill_name}` requires `rows` (list or dict)")
            if isinstance(args_obj["rows"], list) and not all(isinstance(r, dict) for r in args_obj["rows"]):
                raise ValueError(f"Tool `{skill_name}` `rows` list elements must all be JSON objects")
            payload_arg = args_obj["rows"]

        kw_obj = args_obj.get("kwargs")
        if kw_obj is None:
            kw_obj = {}
        if not isinstance(kw_obj, dict):
            raise ValueError("`kwargs` must be an object")

        merged_kw: Dict[str, Any] = {}
        reserved_top = {"rows", "files", "kwargs", "day", "contract"}
        for k, v in args_obj.items():
            if k not in reserved_top:
                merged_kw[k] = v
        merged_kw.update(kw_obj)

        allowed_kw = _allowed_kwarg_names(sk.source_code, sk.name)
        defaults = extract_default_kwargs(sk.source_code, sk.name)
        for k, v in merged_kw.items():
            if k not in allowed_kw:
                raise ValueError(f"Unknown keyword argument `{k}` for `{skill_name}`")
            if k in defaults and defaults[k] is not None:
                if v is None:
                    raise ValueError(f"Keyword `{k}` cannot be null")
                dflt = defaults[k]
                if isinstance(dflt, bool):
                    if not isinstance(v, bool):
                        raise ValueError(f"Keyword `{k}` must be boolean")
                elif isinstance(dflt, int):
                    if isinstance(v, bool) or not isinstance(v, int):
                        raise ValueError(f"Keyword `{k}` must be integer")
                elif isinstance(dflt, float):
                    if isinstance(v, bool) or not isinstance(v, (int, float)):
                        raise ValueError(f"Keyword `{k}` must be number")
                elif not isinstance(v, type(dflt)):
                    raise ValueError(f"Keyword `{k}` must be {type(dflt).__name__}")

        raw_day = args_obj.get("day")
        if raw_day is None:
            raw_day = day
        if raw_day is not None:
            if isinstance(raw_day, bool) or not isinstance(raw_day, int):
                raise ValueError("`day` must be an integer")

        contract_val = args_obj.get("contract")
        if contract_val is not None:
            ok_cs, msg_cs = validate_contract(contract_val)
            if not ok_cs:
                raise ValueError(f"Invalid `contract`: {msg_cs}")

        t0 = time.perf_counter()
        ok, val, msg = self.engine.call_skill(
            skill_name,
            payload_arg,
            day=raw_day,
            contract_specs=contract_val,
            skill_kwargs=merged_kw,
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        updated = self.engine.store.get(skill_name)
        return {
            "framework": framework,
            "skill_name": skill_name,
            "ok": ok,
            "value": val,
            "message": msg,
            "quarantined": msg.startswith("QUARANTINED"),
            "version": updated.version if updated else sk.version,
            "elapsed_ms": elapsed_ms,
        }

    def dispatch_openai_tool_call(self, tool_call: Dict[str, Any], day: Optional[int] = None) -> Dict[str, Any]:
        """Handle an OpenAI `tool_calls[i]` object and return a `role='tool'` response dict."""
        fn_block = tool_call.get("function") if isinstance(tool_call, dict) else None
        if not isinstance(fn_block, dict) or not isinstance(fn_block.get("name"), str):
            raise ValueError("Invalid OpenAI tool_call object")
        res = self.dispatch_call(
            fn_block["name"],
            fn_block.get("arguments", "{}"),
            framework="openai",
            day=day,
        )
        return {
            "role": "tool",
            "tool_call_id": tool_call.get("id", ""),
            "name": fn_block["name"],
            "content": json.dumps(res),
            "result": res,
        }

    def dispatch_anthropic_tool_use(self, block: Dict[str, Any], day: Optional[int] = None) -> Dict[str, Any]:
        """Handle an Anthropic `tool_use` content block and return a `tool_result` block."""
        if not isinstance(block, dict) or block.get("type") != "tool_use" or not isinstance(block.get("name"), str):
            raise ValueError("Invalid Anthropic `tool_use` block")
        res = self.dispatch_call(
            block["name"],
            block.get("input", {}),
            framework="anthropic",
            day=day,
        )
        return {
            "type": "tool_result",
            "tool_use_id": block.get("id", ""),
            "is_error": not res["ok"],
            "content": json.dumps(res),
            "result": res,
        }

    def export_agent_skills_md(
        self,
        skill_names: Optional[List[str]] = None,
        pack_name: str = "sleepbrain-compiled-skills",
        pack_version: str = "1.0.0",
        manifest_sha256: Optional[str] = None,
    ) -> str:
        """Generate an `agentskills.io` / MCP SEP-2640 compatible `SKILL.md` manifest."""
        import re as _re

        def _md_inline(val: Any) -> str:
            cleaned = _re.sub(r"[\r\n\x00-\x1f]+", " ", str(val)).replace("---", "- - -").strip()
            return cleaned

        skills = self.engine.store.list_skills(status="active")
        if skill_names is not None:
            wanted = set(skill_names)
            skills = [s for s in skills if s.name in wanted]
        skills.sort(key=lambda s: (s.depth, s.name))

        safe_pack_name = _md_inline(pack_name)
        safe_pack_ver = _md_inline(pack_version)
        lines = [
            "---",
            f"name: {safe_pack_name}",
            f"version: {safe_pack_ver}",
            "description: Zero-trust sandbox-verified Python tools compiled by SleepBrain.",
            f"tool_count: {len(skills)}",
        ]
        if manifest_sha256:
            lines.append(f"manifest_sha256: {_md_inline(manifest_sha256)}")
        lines.extend([
            "---",
            "",
            f"# {safe_pack_name} (`sleepbrain-pack/v1`)",
            "",
            "Every tool listed below is AST-gated, counterfactual-tested, and executed inside SleepBrain's isolated `SubprocessSandbox` with `DriftGuard` protection.",
            "",
        ])
        for sk in skills:
            lines.append(f"## `{_md_inline(sk.name)}` (v{sk.version}, depth={sk.depth})")
            lines.append(f"- **Purpose:** {_md_inline(sk.docstring)}")
            lines.append(f"- **Signature:** `{_md_inline(sk.signature)}`")
            lines.append(f"- **SHA-256:** `{_md_inline(sk.sha256)}`")
            if sk.dependencies:
                lines.append(f"- **Dependencies:** {', '.join(f'`{_md_inline(d)}`' for d in sk.dependencies)}")
            if sk.output_contract:
                lines.append(f"- **Declarative Contract:** `{_md_inline(json.dumps(sk.output_contract))}`")
            lines.append("")
        return "\n".join(lines)
