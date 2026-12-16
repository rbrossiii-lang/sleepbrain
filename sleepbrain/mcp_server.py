"""
SleepBrain v1.2.0: Zero-Dependency Local MCP Server (`sleepbrain mcp`).

Implements Model Context Protocol (JSON-RPC 2.0 over `stdio`) using ONLY Python's
standard library — zero external dependencies!

Supported methods:
  - `initialize` / `notifications/initialized` / `ping`
  - `tools/list` (exposes 6 core SleepBrain tools + dynamically registers EVERY
                  active Sleep-compiled Python function as `skill:<name>`!)
  - `tools/call` (executes core tools OR any compiled skill inside SubprocessSandbox
                  + DriftGuard with declarative contracts and kwargs isolation)
  - `resources/list` & `resources/read` (`sleepbrain://compiled_skills.py`,
                  `sleepbrain://morning_diff`, `sleepbrain://skill_store/stats`)
  - Server push notification `notifications/tools/list_changed` on tool updates!
"""

import json
import math
import os
import sys
import time
from typing import Any, Dict, List, Optional, TextIO

from sleepbrain.contracts import extract_default_kwargs, validate_contract
from sleepbrain.healer import _allowed_kwarg_names
from sleepbrain.sdk import SleepBrainEngine


MAX_MCP_LINE_BYTES = 10 * 1024 * 1024  # 10 MB safety cap against OOM DoS
_MAX_SQLITE_INT = 1 << 62
_MAX_JSON_DEPTH = 64


def _validate_json_finite(obj: Any, path: str = "params", _depth: int = 0) -> None:
    """Reject non-finite floats (NaN/Infinity) and excessive nesting anywhere in MCP payloads."""
    if _depth > _MAX_JSON_DEPTH:
        raise ValueError(f"`{path}` exceeds maximum JSON nesting depth ({_MAX_JSON_DEPTH})")
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError(f"Non-finite float value `{obj}` is not valid JSON at `{path}`")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _validate_json_finite(item, f"{path}[{idx}]", _depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise ValueError(f"Non-string JSON object key at `{path}`")
            _validate_json_finite(v, f"{path}.{k}", _depth + 1)


def _validate_mcp_int(val: Any, field: str, min_val: Optional[int] = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"`{field}` must be an integer")
    if val < -_MAX_SQLITE_INT or val > _MAX_SQLITE_INT:
        raise ValueError(f"`{field}` integer out of 64-bit SQLite bounds")
    if min_val is not None and val < min_val:
        raise ValueError(f"`{field}` must be >= {min_val}")
    return val


CORE_MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "sleepbrain_record_trace",
        "description": "Record a verified Wake Python function so SleepBrain can compile it into a reusable tool overnight.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_description": {"type": "string"},
                "wake_code": {"type": "string"},
                "sample_input": {"type": ["array", "object"]},
                "golden_output": {},
                "skill_name": {"type": "string"},
                "output_contract": {
                    "type": "array",
                    "description": "Optional declarative postcondition rules for DriftGuard.",
                    "items": {"type": "object"},
                },
            },
            "required": ["task_description", "wake_code", "sample_input", "golden_output"],
        },
    },
    {
        "name": "sleepbrain_retrieve_skills",
        "description": "Search active Sleep-compiled Python tools via BM25 (zero oracle leakage).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_description": {"type": "string"},
                "input_schema_keys": {"type": "array", "items": {"type": "string"}},
                "top_k": {"type": "integer", "default": 3},
            },
            "required": ["task_description"],
        },
    },
    {
        "name": "sleepbrain_report_drift",
        "description": "Report semantic or downstream failure on a compiled tool to quarantine it and queue overnight healing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "skill_name": {"type": "string"},
                "reason": {"type": "string"},
                "sample_input": {"type": ["array", "object"]},
                "input_kwargs": {"type": "object"},
                "fixed_code": {"type": "string"},
                "expected_output": {},
                "day": {"type": "integer"},
            },
            "required": ["skill_name", "reason", "sample_input"],
        },
    },
    {
        "name": "sleepbrain_attach_drift_fix",
        "description": "Attach a verified fallback fix for a quarantined skill so SleepBrain can self-heal it overnight.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "skill_name": {"type": "string"},
                "fixed_code": {"type": "string"},
                "expected_output": {},
            },
            "required": ["skill_name", "fixed_code", "expected_output"],
        },
    },
    {
        "name": "sleepbrain_record_chain",
        "description": "Record a verified multi-step tool sequence (skill_A -> skill_B -> ...) for overnight Sleep composite fusion.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_description": {"type": "string"},
                "steps": {"type": "array", "items": {"type": "object"}},
                "sample_input": {"type": ["array", "object"]},
                "golden_output": {},
                "composite_name": {"type": "string"},
                "output_contract": {"type": "array", "items": {"type": "object"}},
                "day": {"type": "integer"},
            },
            "required": ["task_description", "steps", "sample_input", "golden_output"],
        },
    },
    {
        "name": "sleepbrain_route_task",
        "description": "Autonomous Cost-Router: match and run composite or chained local tools in <100ms at 0 LLM tokens, or report uncovered/drifted steps for LLM escalation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_description": {"type": "string"},
                "sample_input": {"type": ["array", "object"]},
                "output_contract": {"type": "array", "items": {"type": "object"}},
                "day": {"type": "integer"},
                "execute": {"type": "boolean", "default": True},
                "auto_record": {"type": "boolean", "default": True},
                "composite_name_hint": {"type": "string"},
            },
            "required": ["task_description", "sample_input"],
        },
    },
    {
        "name": "sleepbrain_dream_now",
        "description": "Run offline Sleep compilation, composite fusion, self-healing, and pruning right now; returns Morning Diff.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "day": {"type": "integer"},
                "expiry_days": {"type": "integer", "default": 3},
                "min_uses": {"type": "integer", "default": 2},
                "min_chain_occurrences": {"type": "integer", "default": 2},
            },
        },
    },
    {
        "name": "sleepbrain_morning_diff",
        "description": "Return the latest Morning Diff summary, cumulative savings, and active/quarantined skill stats.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "sleepbrain_export_pack",
        "description": "Export active compiled skills (with automatic dependency closure) as a canonical signed `.sbpack.json` payload.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "skill_names": {"type": "array", "items": {"type": "string"}},
                "include_dependents": {"type": "boolean", "default": False},
                "include_telemetry": {"type": "boolean", "default": False},
                "signing_key": {"type": "string"},
            },
        },
    },
    {
        "name": "sleepbrain_import_pack",
        "description": "Zero-Trust verify and import an inline `sleepbrain.pack.v1` SkillPack JSON object into this workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pack": {"type": "object"},
                "on_conflict": {
                    "type": "string",
                    "enum": ["error", "skip", "overwrite", "bump_version"],
                    "default": "error",
                },
                "signing_key": {"type": "string"},
                "require_signature": {"type": "boolean", "default": False},
                "allow_repo_skills": {"type": "boolean", "default": False},
                "day": {"type": "integer"},
            },
            "required": ["pack"],
        },
    },
    {
        "name": "sleepbrain_watch_status",
        "description": "Inspect background Dream Watch daemon state, Sleep lease holder, and pending WAL queue counts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class SleepBrainMCPServer:
    """Zero-dependency JSON-RPC 2.0 MCP server over stdio."""

    def __init__(self, workspace_dir: str = ".sleepbrain"):
        self.engine = SleepBrainEngine(workspace_dir=workspace_dir)
        self._handshake_complete = False
        self._pending_notifications: List[Dict[str, Any]] = []
        self._last_catalog_digest: str = self.engine.store.get_active_catalog_digest()

    def handle_request(self, req: Any) -> Optional[Dict[str, Any]]:
        if not isinstance(req, dict):
            return {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid Request: expected JSON object"},
            }

        req_id = req.get("id")
        method = req.get("method")
        params = req.get("params")
        if params is None:
            params = {}

        if not isinstance(method, str) or not method:
            if req_id is None:
                return None
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32600, "message": "Invalid Request: missing method"},
            }

        # JSON-RPC 2.0: messages without `id` are notifications and MUST NOT receive a response
        if req_id is None:
            if method == "notifications/initialized":
                self._handshake_complete = True
                self._last_catalog_digest = self.engine.store.get_active_catalog_digest()
            return None

        if not isinstance(params, dict):
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Invalid params: expected object"},
            }

        try:
            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": "sleepbrain-mcp", "version": "1.5.0"},
                    "capabilities": {
                        "tools": {"listChanged": True},
                        "resources": {"listChanged": False},
                    },
                }
            elif method == "ping":
                self._sync_external_catalog_change()
                result = {}
            elif method == "tools/list":
                self._last_catalog_digest = self.engine.store.get_active_catalog_digest()
                dynamic_tools = self.engine.export_tool_schemas(fmt="mcp")
                result = {"tools": CORE_MCP_TOOLS + dynamic_tools}
            elif method == "resources/list":
                result = {
                    "resources": [
                        {
                            "uri": "sleepbrain://compiled_skills.py",
                            "name": "Compiled Python Skills",
                            "mimeType": "text/x-python",
                        },
                        {
                            "uri": "sleepbrain://morning_diff",
                            "name": "Latest Morning Diff",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "sleepbrain://skill_store/stats",
                            "name": "Skill Store Telemetry & Drift Queue",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "sleepbrain://watch_status",
                            "name": "Background Dream Watch Status & Lease",
                            "mimeType": "application/json",
                        },
                    ]
                }
            elif method == "resources/read":
                result = self._handle_resource_read(params.get("uri", ""))
            elif method == "tools/call":
                self._sync_external_catalog_change()
                tool_name = params.get("name")
                tool_args = params.get("arguments")
                if not isinstance(tool_name, str) or not tool_name:
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": "Invalid params: missing tool name"},
                    }
                if tool_args is None:
                    tool_args = {}
                if not isinstance(tool_args, dict):
                    return {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32602, "message": "Invalid params: arguments must be an object"},
                    }
                _validate_json_finite(tool_args, path=f"{tool_name}.arguments")
                result = self._handle_tool_call(tool_name, tool_args)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except ValueError as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": f"Invalid params: {e}"},
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": f"{type(e).__name__}: {e}"},
            }

    def _handle_resource_read(self, uri: str) -> Dict[str, Any]:
        if not isinstance(uri, str) or not uri:
            raise ValueError("Missing resource URI")
        if uri == "sleepbrain://compiled_skills.py":
            if os.path.exists(self.engine.export_py_path):
                with open(self.engine.export_py_path, encoding="utf-8") as f:
                    text = f.read()
            else:
                text = self.engine.store.combined_source(status="active")
            return {"contents": [{"uri": uri, "mimeType": "text/x-python", "text": text}]}
        if uri == "sleepbrain://morning_diff":
            latest = self.engine.store.get_latest_morning_diff()
            payload = {
                "last_diff": latest,
                "active_skills": [s.name for s in self.engine.store.list_skills(status="active")],
                "quarantined_skills": [s.name for s in self.engine.store.list_skills(status="quarantined")],
            }
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(payload, indent=2)}]}
        if uri == "sleepbrain://skill_store/stats":
            all_skills = self.engine.store.list_skills(status=None)
            pending_drift = self.engine.store.list_drift_events(status="pending")
            pending_chains = self.engine.store.list_chain_traces(status="pending")
            payload = {
                "current_day": self.engine.store.get_current_day(default=1),
                "pending_traces": len(self.engine.store.list_pending_traces(status="pending")),
                "pending_chains": len(pending_chains),
                "pending_drift_events": len(pending_drift),
                "skills": [
                    {
                        "name": s.name,
                        "version": s.version,
                        "depth": s.depth,
                        "dependencies": s.dependencies,
                        "status": s.status,
                        "uses": s.uses,
                        "wins": s.wins,
                        "failures": s.failures,
                        "tokens_saved": s.tokens_saved,
                        "ms_saved": round(s.ms_saved, 2),
                    }
                    for s in all_skills
                ],
            }
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(payload, indent=2)}]}
        if uri == "sleepbrain://watch_status":
            payload = self.engine.watch_status()
            return {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(payload, indent=2)}]}
        raise ValueError(f"Unknown resource URI: {uri}")

    def _sync_external_catalog_change(self):
        cur = self.engine.store.get_active_catalog_digest()
        if cur != self._last_catalog_digest:
            self._last_catalog_digest = cur
            self._queue_list_changed_if_ready()

    def _queue_list_changed_if_ready(self):
        self._last_catalog_digest = self.engine.store.get_active_catalog_digest()
        if self._handshake_complete:
            already = any(
                n.get("method") == "notifications/tools/list_changed"
                for n in self._pending_notifications
            )
            if not already:
                self._pending_notifications.append(
                    {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}
                )

    def _handle_tool_call(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "sleepbrain_record_trace":
            if not isinstance(args.get("task_description"), str) or not isinstance(args.get("wake_code"), str):
                raise ValueError("`task_description` and `wake_code` must be strings")
            if "sample_input" not in args or "golden_output" not in args:
                raise ValueError("Missing `sample_input` or `golden_output`")
            if args.get("output_contract") is not None:
                ok_c, msg_c = validate_contract(args["output_contract"])
                if not ok_c:
                    raise ValueError(f"Invalid `output_contract`: {msg_c}")
            self.engine.record_trace(
                task_description=args["task_description"],
                wake_code=args["wake_code"],
                sample_input=args["sample_input"],
                golden_output=args["golden_output"],
                skill_name=args.get("skill_name"),
                output_contract=args.get("output_contract"),
            )
            pending_count = len(self.engine.store.list_pending_traces(status="pending"))
            payload = {"recorded": True, "pending_traces": pending_count}

        elif name == "sleepbrain_record_chain":
            if not isinstance(args.get("task_description"), str):
                raise ValueError("`task_description` must be a string")
            if not isinstance(args.get("steps"), list) or len(args["steps"]) < 2:
                raise ValueError("`steps` must be a list of at least 2 step dicts")
            if "sample_input" not in args or "golden_output" not in args:
                raise ValueError("Missing `sample_input` or `golden_output`")
            raw_day = args.get("day")
            if raw_day is not None:
                raw_day = _validate_mcp_int(raw_day, "day")
            if args.get("composite_name") is not None and not isinstance(args.get("composite_name"), str):
                raise ValueError("`composite_name` must be a string")
            if args.get("output_contract") is not None:
                ok_c, msg_c = validate_contract(args["output_contract"])
                if not ok_c:
                    raise ValueError(f"Invalid `output_contract`: {msg_c}")
            cid = self.engine.record_chain_trace(
                task_description=args["task_description"],
                steps=args["steps"],
                sample_input=args["sample_input"],
                golden_output=args["golden_output"],
                composite_name=args.get("composite_name"),
                output_contract=args.get("output_contract"),
                day=raw_day,
            )
            pending_chains = len(self.engine.store.list_chain_traces(status="pending"))
            payload = {"recorded": True, "chain_id": cid, "pending_chains": pending_chains}

        elif name == "sleepbrain_route_task":
            if not isinstance(args.get("task_description"), str):
                raise ValueError("`task_description` must be a string")
            if "sample_input" not in args or not isinstance(args["sample_input"], (list, dict)):
                raise ValueError("`sample_input` must be a list or object")
            raw_day = args.get("day")
            if raw_day is not None:
                raw_day = _validate_mcp_int(raw_day, "day")
            execute = args.get("execute", True)
            if not isinstance(execute, bool):
                raise ValueError("`execute` must be a boolean")
            auto_record = args.get("auto_record", True)
            if not isinstance(auto_record, bool):
                raise ValueError("`auto_record` must be a boolean")
            contract_val = args.get("output_contract")
            if contract_val is not None:
                ok_c, msg_c = validate_contract(contract_val)
                if not ok_c:
                    raise ValueError(f"Invalid `output_contract`: {msg_c}")
            if not execute:
                payload = self.engine.plan_route(args["task_description"], args["sample_input"])
            else:
                payload = self.engine.route_and_run(
                    task_description=args["task_description"],
                    sample_input=args["sample_input"],
                    llm_fn=None,
                    output_contract=contract_val,
                    day=raw_day,
                    auto_record=auto_record,
                    composite_name_hint=args.get("composite_name_hint"),
                )
                if payload.get("quarantined_skills"):
                    self._queue_list_changed_if_ready()

        elif name == "sleepbrain_retrieve_skills":
            if not isinstance(args.get("task_description"), str):
                raise ValueError("`task_description` must be a string")
            isk = args.get("input_schema_keys")
            if isk is not None and (not isinstance(isk, list) or not all(isinstance(x, str) for x in isk)):
                raise ValueError("`input_schema_keys` must be a list of strings")
            raw_top_k = args.get("top_k", 3)
            if isinstance(raw_top_k, bool) or not isinstance(raw_top_k, int) or raw_top_k < 1:
                raise ValueError("`top_k` must be a positive integer (>= 1)")
            top_k_val = raw_top_k
            hits = self.engine.retrieve(
                task_description=args["task_description"],
                input_schema_keys=isk,
                top_k=top_k_val,
            )
            payload = {
                "skills": [
                    {
                        "name": f"skill:{sk.name}",
                        "skill_name": sk.name,
                        "version": sk.version,
                        "depth": sk.depth,
                        "dependencies": sk.dependencies,
                        "signature": sk.signature,
                        "docstring": sk.docstring,
                        "score": sc,
                    }
                    for sk, sc in hits
                ]
            }

        elif name == "sleepbrain_report_drift":
            if not isinstance(args.get("skill_name"), str) or not isinstance(args.get("reason"), str):
                raise ValueError("`skill_name` and `reason` must be strings")
            if "sample_input" not in args:
                raise ValueError("Missing `sample_input`")
            input_kwargs = args.get("input_kwargs")
            if input_kwargs is not None and not isinstance(input_kwargs, dict):
                raise ValueError("`input_kwargs` must be an object")
            raw_day = args.get("day")
            if raw_day is not None:
                raw_day = _validate_mcp_int(raw_day, "day")
            has_exp = "expected_output" in args
            ev_id = self.engine.report_drift(
                skill_name=args["skill_name"],
                reason=args["reason"],
                sample_input=args["sample_input"],
                input_kwargs=input_kwargs,
                fixed_code=args.get("fixed_code"),
                expected_output=args.get("expected_output"),
                has_expected_output=has_exp,
                day=raw_day,
            )
            self._queue_list_changed_if_ready()
            payload = {"quarantined": True, "skill_name": args["skill_name"], "event_id": ev_id}

        elif name == "sleepbrain_attach_drift_fix":
            if not isinstance(args.get("skill_name"), str) or not isinstance(args.get("fixed_code"), str):
                raise ValueError("`skill_name` and `fixed_code` must be strings")
            if "expected_output" not in args:
                raise ValueError("Missing `expected_output`")
            attached = self.engine.attach_drift_fix(
                skill_name=args["skill_name"],
                fixed_code=args["fixed_code"],
                expected_output=args["expected_output"],
            )
            payload = {"attached": attached, "skill_name": args["skill_name"]}

        elif name == "sleepbrain_dream_now":
            def _req_int(field: str, default: Optional[int] = None, min_val: Optional[int] = None) -> Optional[int]:
                val = args.get(field, default)
                if val is None:
                    return None
                return _validate_mcp_int(val, field, min_val=min_val)

            day_opt = _req_int("day", default=None)
            exp_val = _req_int("expiry_days", default=3, min_val=0)
            mu_val = _req_int("min_uses", default=2, min_val=1)
            mco_val = _req_int("min_chain_occurrences", default=2, min_val=1)
            cur_day = self.engine.store.get_current_day(default=1)
            day = day_opt if day_opt is not None else cur_day
            diff = self.engine.sleep(
                day=day,
                expiry_days=exp_val,
                min_uses=mu_val,
                min_chain_occurrences=mco_val,
            )
            tools_changed = bool(diff.compiled or diff.fused or diff.healed or diff.pruned or diff.quarantined)
            if tools_changed:
                self._queue_list_changed_if_ready()
            payload = {
                "morning_diff": diff.to_dict(),
                "summary": diff.plain_english(),
                "tools_changed": tools_changed,
            }

        elif name == "sleepbrain_morning_diff":
            active = self.engine.store.list_skills(status="active")
            quarantined = self.engine.store.list_skills(status="quarantined")
            pruned = self.engine.store.list_skills(status="pruned")
            all_skills = self.engine.store.list_skills(status=None)
            latest = self.engine.store.get_latest_morning_diff()
            payload = {
                "current_day": self.engine.store.get_current_day(default=1),
                "active_skills": [s.name for s in active],
                "quarantined_skills": [s.name for s in quarantined],
                "pruned_skills": [s.name for s in pruned],
                "pending_chains": len(self.engine.store.list_chain_traces(status="pending")),
                "pending_drift_events": len(self.engine.store.list_drift_events(status="pending")),
                "total_tokens_saved": sum(s.tokens_saved for s in all_skills),
                "total_ms_saved": round(sum(s.ms_saved for s in all_skills), 1),
                "last_diff": latest or (self.engine.last_diff.to_dict() if self.engine.last_diff else None),
            }

        elif name == "sleepbrain_export_pack":
            def _req_bool(key: str, default: bool = False) -> bool:
                v = args.get(key, default)
                if not isinstance(v, bool):
                    raise ValueError(f"`{key}` must be a boolean")
                return v

            sk_names = args.get("skill_names")
            if sk_names is not None and (
                not isinstance(sk_names, list) or any(not isinstance(x, str) for x in sk_names)
            ):
                raise ValueError("`skill_names` must be an array of strings")
            signing_key = args.get("signing_key")
            if signing_key is not None and not isinstance(signing_key, str):
                raise ValueError("`signing_key` must be a string")
            payload = self.engine.export_pack(
                skill_names=sk_names,
                output_path=None,
                include_dependents=_req_bool("include_dependents", False),
                include_telemetry=_req_bool("include_telemetry", False),
                signing_key=signing_key,
            )

        elif name == "sleepbrain_import_pack":
            def _req_bool_imp(key: str, default: bool = False) -> bool:
                v = args.get(key, default)
                if not isinstance(v, bool):
                    raise ValueError(f"`{key}` must be a boolean")
                return v

            pack_obj = args.get("pack")
            if not isinstance(pack_obj, dict):
                raise ValueError("`pack` must be an inline JSON SkillPack object (file paths not permitted over MCP)")
            on_conflict = args.get("on_conflict", "error")
            if not isinstance(on_conflict, str):
                raise ValueError("`on_conflict` must be a string")
            signing_key = args.get("signing_key")
            if signing_key is not None and not isinstance(signing_key, str):
                raise ValueError("`signing_key` must be a string")
            raw_day = args.get("day")
            if raw_day is not None:
                raw_day = _validate_mcp_int(raw_day, "day", min_val=1)
            payload = self.engine.import_pack(
                pack_or_path=pack_obj,
                on_conflict=on_conflict,
                signing_key=signing_key,
                require_signature=_req_bool_imp("require_signature", False),
                allow_repo_skills=_req_bool_imp("allow_repo_skills", False),
                day=raw_day,
            )
            if payload.get("imported") or payload.get("quarantined_dependents") or payload.get("refused_dependents"):
                self._queue_list_changed_if_ready()

        elif name == "sleepbrain_watch_status":
            payload = self.engine.watch_status()

        elif name.startswith("skill:"):
            skill_name = name[len("skill:"):]
            sk = self.engine.store.get(skill_name)
            if sk is None:
                raise ValueError(f"Unknown tool: {name}")
            is_repo = bool(sk.is_repo)
            if is_repo:
                if "files" not in args or not isinstance(args["files"], dict):
                    raise ValueError(f"Repo skill `{name}` requires a `files` dict")
                for fp, src in args["files"].items():
                    if not isinstance(fp, str) or not isinstance(src, str):
                        raise ValueError(f"Repo skill `{name}` requires string paths and string file contents")
                payload_arg = args["files"]
            else:
                if "rows" not in args or not isinstance(args["rows"], (list, dict)):
                    raise ValueError(f"Skill `{name}` requires `rows` (list or dict)")
                payload_arg = args["rows"]

            kw_obj = args.get("kwargs")
            if kw_obj is None:
                kw_obj = {}
            if not isinstance(kw_obj, dict):
                raise ValueError("`kwargs` must be an object")

            merged_kw: Dict[str, Any] = {}
            reserved_top = {"rows", "files", "kwargs", "day", "contract"}
            for k, v in args.items():
                if k not in reserved_top:
                    merged_kw[k] = v
            merged_kw.update(kw_obj)

            allowed_kw = _allowed_kwarg_names(sk.source_code, sk.name)
            defaults = extract_default_kwargs(sk.source_code, sk.name)
            for k, v in merged_kw.items():
                if k not in allowed_kw:
                    raise ValueError(f"Unknown keyword argument `{k}` for `{name}`")
                if k in defaults and defaults[k] is not None:
                    dflt = defaults[k]
                    if v is None:
                        raise ValueError(f"Keyword `{k}` must be {type(dflt).__name__} (not null)")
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

            raw_day = args.get("day")
            if raw_day is not None:
                raw_day = _validate_mcp_int(raw_day, "day")
            day_val = raw_day
            contract_val = args.get("contract")
            if contract_val is not None:
                ok_cs, msg_cs = validate_contract(contract_val)
                if not ok_cs:
                    raise ValueError(f"Invalid `contract`: {msg_cs}")

            t0 = time.perf_counter()
            ok, val, msg = self.engine.call_skill(
                skill_name,
                payload_arg,
                day=day_val,
                contract_specs=contract_val,
                skill_kwargs=merged_kw,
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            quarantined = bool(
                not ok and (msg.startswith("QUARANTINED") or "quarantined" in msg.lower())
            )
            if quarantined:
                self._queue_list_changed_if_ready()
            updated = self.engine.store.get(skill_name)
            payload = {
                "ok": ok,
                "value": val,
                "message": msg,
                "quarantined": quarantined,
                "version": updated.version if updated else sk.version,
                "elapsed_ms": elapsed_ms,
            }
        else:
            raise ValueError(f"Unknown tool: {name}")

        return {
            "content": [{"type": "text", "text": json.dumps(payload, allow_nan=False)}],
            "isError": (name.startswith("skill:") and not payload.get("ok", True)),
        }

    def serve_stdio(self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None):
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        read_limit = MAX_MCP_LINE_BYTES + 1
        try:
            while True:
                raw_line = inp.readline(read_limit)
                if not raw_line:
                    break
                at_limit = len(raw_line) >= read_limit and not raw_line.endswith("\n")
                if at_limit:
                    while True:
                        discard = inp.readline(65536)
                        if not discard or discard.endswith("\n"):
                            break
                too_long = at_limit or (len(raw_line.encode("utf-8", errors="ignore")) > MAX_MCP_LINE_BYTES)
                if too_long:
                    err_resp = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32600, "message": "Request line exceeds 10MB limit"},
                    }
                    out.write(json.dumps(err_resp) + "\n")
                    out.flush()
                    continue
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    def _reject_nonfinite(tok: str):
                        raise ValueError(f"Non-standard JSON constant not allowed: {tok}")

                    req = json.loads(line, parse_constant=_reject_nonfinite)
                except (json.JSONDecodeError, ValueError):
                    err_resp = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    }
                    out.write(json.dumps(err_resp) + "\n")
                    out.flush()
                    continue

                resp = self.handle_request(req)
                while self._pending_notifications:
                    notif = self._pending_notifications.pop(0)
                    out.write(json.dumps(notif) + "\n")
                    out.flush()
                if resp is not None:
                    out.write(json.dumps(resp) + "\n")
                    out.flush()
        finally:
            self.engine.close()
