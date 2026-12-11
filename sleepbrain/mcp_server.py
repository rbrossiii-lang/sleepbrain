"""
SleepBrain v1.0 (Day 3): Zero-Dependency Local MCP Server (`sleepbrain mcp`).

Implements Model Context Protocol (JSON-RPC 2.0 over `stdio`) using ONLY Python's
standard library — zero external dependencies!

Supported methods:
  - `initialize`
  - `tools/list` (exposes core SleepBrain tools + dynamically registers EVERY
                  active Sleep-compiled Python function as `skill:<name>`!)
  - `tools/call` (executes core tools OR any compiled skill inside SubprocessSandbox)
  - `resources/list` (lists `sleepbrain://compiled_skills.py` & `sleepbrain://morning_diff`)
"""

import json
import sys
from typing import Any, Dict, List, Optional, TextIO

from sleepbrain.sdk import SleepBrainEngine


CORE_MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "sleepbrain_record_trace",
        "description": "Record a verified Wake Python function so SleepBrain can compile it into a reusable tool overnight.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_description": {"type": "string"},
                "wake_code": {"type": "string"},
                "sample_input": {"type": "array"},
                "golden_output": {},
                "skill_name": {"type": "string"},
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
        "name": "sleepbrain_dream_now",
        "description": "Run offline Sleep compilation, self-healing, and pruning right now; returns Morning Diff.",
        "inputSchema": {
            "type": "object",
            "properties": {"day": {"type": "integer", "default": 1}},
        },
    },
    {
        "name": "sleepbrain_morning_diff",
        "description": "Return the latest Morning Diff summary and active skill stats.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class SleepBrainMCPServer:
    """Zero-dependency JSON-RPC 2.0 MCP server over stdio."""

    def __init__(self, workspace_dir: str = ".sleepbrain"):
        self.engine = SleepBrainEngine(workspace_dir=workspace_dir)

    def handle_request(self, req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        # Notifications (no id) require no response
        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result = {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": "sleepbrain-mcp", "version": "1.0.0"},
                    "capabilities": {"tools": {"listChanged": True}, "resources": {}},
                }
            elif method == "tools/list":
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
                    ]
                }
            elif method == "tools/call":
                result = self._handle_tool_call(params.get("name", ""), params.get("arguments") or {})
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }

            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": f"{type(e).__name__}: {e}"},
            }

    def _handle_tool_call(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "sleepbrain_record_trace":
            self.engine.record_trace(
                task_description=args["task_description"],
                wake_code=args["wake_code"],
                sample_input=args["sample_input"],
                golden_output=args["golden_output"],
                skill_name=args.get("skill_name"),
            )
            payload = {"recorded": True, "pending_traces": len(self.engine.pending_traces)}
        elif name == "sleepbrain_retrieve_skills":
            hits = self.engine.retrieve(
                task_description=args["task_description"],
                input_schema_keys=args.get("input_schema_keys"),
                top_k=int(args.get("top_k", 3)),
            )
            payload = {
                "skills": [
                    {"name": f"skill:{sk.name}", "signature": sk.signature, "score": sc}
                    for sk, sc in hits
                ]
            }
        elif name == "sleepbrain_dream_now":
            diff = self.engine.sleep(day=int(args.get("day", 1)))
            payload = {"morning_diff": diff.to_dict(), "summary": diff.plain_english()}
        elif name == "sleepbrain_morning_diff":
            active = self.engine.store.list_skills(status="active")
            payload = {
                "active_skills": [s.name for s in active],
                "last_diff": self.engine.last_diff.to_dict() if self.engine.last_diff else None,
            }
        elif name.startswith("skill:"):
            skill_name = name[len("skill:"):]
            payload_arg = args["files"] if "files" in args else args.get("rows", [])
            kw = args.get("kwargs") or {}
            ok, val, msg = self.engine.call_skill(skill_name, payload_arg, **kw)
            payload = {"ok": ok, "value": val, "message": msg}
        else:
            raise ValueError(f"Unknown tool: {name}")

        return {
            "content": [{"type": "text", "text": json.dumps(payload)}],
            "isError": (name.startswith("skill:") and not payload.get("ok", True)),
        }

    def serve_stdio(self, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None):
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError:
                continue
            resp = self.handle_request(req)
            if resp is not None:
                out.write(json.dumps(resp) + "\n")
                out.flush()
        self.engine.close()
