"""
SleepBrain v1.2.0: Zero-Dependency MCP Stdio Subprocess Client.

Connects to a real `sleepbrain mcp` OS subprocess over `stdin`/`stdout`
JSON-RPC 2.0 pipes, performs the standard MCP handshake (`initialize` ->
`notifications/initialized` -> `ping`), handles server push notifications
(`notifications/tools/list_changed`), reads MCP resources, and invokes both
core SleepBrain tools and dynamically registered `skill:<name>` tools.
"""

from collections import deque
import json
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Sequence


class MCPError(RuntimeError):
    """Raised when an MCP JSON-RPC server returns an error or times out."""

    def __init__(self, code: int, message: str):
        super().__init__(f"MCP error {code}: {message}")
        self.code = code
        self.message = message


class MCPStdioClient:
    """Real OS-subprocess JSON-RPC 2.0 MCP client over stdio pipes."""

    def __init__(
        self,
        workspace_dir: str = ".sleepbrain",
        server_cmd: Optional[Sequence[str]] = None,
        timeout_s: float = 10.0,
        client_name: str = "sleepbrain-mcp-client",
        client_version: str = "1.5.0",
    ):
        self.workspace_dir = workspace_dir
        self.server_cmd = list(
            server_cmd
            or [sys.executable, "-m", "sleepbrain.cli", "mcp", "--workspace", workspace_dir]
        )
        self.timeout_s = timeout_s
        self.client_name = client_name
        self.client_version = client_version

        self.proc: Optional[subprocess.Popen] = None
        self._line_queue: queue.Queue[Optional[str]] = queue.Queue()
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None
        self._stderr_lines: Deque[str] = deque(maxlen=50)
        self._req_lock = threading.Lock()
        self._next_id = 1
        self.notifications: List[Dict[str, Any]] = []
        self.tools_dirty: bool = False
        self._tool_schemas: Dict[str, Dict[str, Any]] = {}
        self.server_info: Dict[str, Any] = {}
        self.call_latencies_ms: List[float] = []

    def __enter__(self) -> "MCPStdioClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()

    def _reader_loop(self):
        proc = self.proc
        if proc is None or proc.stdout is None:
            self._line_queue.put(None)
            return
        try:
            for line in proc.stdout:
                self._line_queue.put(line)
        except Exception:
            pass
        finally:
            self._line_queue.put(None)

    def _stderr_loop(self):
        proc = self.proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                s = line.rstrip("\r\n")
                if s:
                    self._stderr_lines.append(s)
        except Exception:
            pass

    def _stderr_tail(self) -> str:
        return "\n".join(self._stderr_lines)[-300:]

    def connect(self) -> Dict[str, Any]:
        if self.proc is not None:
            return self.server_info
        self._stderr_lines.clear()
        self._tool_schemas = {}
        self.proc = subprocess.Popen(
            self.server_cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._line_queue = queue.Queue()
        self._reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self._stderr_thread = threading.Thread(target=self._stderr_loop, daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()

        init_res = self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": self.client_name, "version": self.client_version},
            },
        )
        self.server_info = init_res
        self.notify("notifications/initialized", {})
        self.request("ping", {})
        return init_res

    def close(self):
        proc = self.proc
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        for t in (self._reader_thread, self._stderr_thread):
            if t is not None and t.is_alive():
                t.join(timeout=1.0)
        for pipe in (proc.stdout, proc.stderr):
            try:
                if pipe and not pipe.closed:
                    pipe.close()
            except Exception:
                pass
        self._reader_thread = None
        self._stderr_thread = None
        self.proc = None

    def notify(self, method: str, params: Optional[Dict[str, Any]] = None):
        with self._req_lock:
            if self.proc is None or self.proc.stdin is None:
                raise RuntimeError("MCPStdioClient is not connected")
            msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()

    def request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        with self._req_lock:
            if self.proc is None or self.proc.stdin is None:
                raise RuntimeError("MCPStdioClient is not connected")
            req_id = self._next_id
            self._next_id += 1
            msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            t0 = time.perf_counter()
            self.proc.stdin.write(json.dumps(msg) + "\n")
            self.proc.stdin.flush()

            deadline = time.monotonic() + self.timeout_s
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise MCPError(-32001, f"Timed out waiting for response to `{method}` ({self._stderr_tail()})")
                try:
                    raw = self._line_queue.get(timeout=rem)
                except queue.Empty:
                    raise MCPError(-32001, f"Timed out waiting for response to `{method}` ({self._stderr_tail()})")

                if raw is None:
                    raise MCPError(
                        -32002,
                        f"MCP server closed stdout unexpectedly during `{method}`: {self._stderr_tail()}",
                    )

                line = raw.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(parsed, dict):
                    continue

                if "id" not in parsed or parsed.get("id") is None:
                    if "method" in parsed:
                        self.notifications.append(parsed)
                        if parsed["method"] == "notifications/tools/list_changed":
                            self.tools_dirty = True
                        continue
                    if "error" in parsed:
                        err = parsed["error"]
                        raise MCPError(err.get("code", -32000), err.get("message", "Unknown JSON-RPC error"))
                    continue

                if parsed.get("id") != req_id:
                    continue

                self.call_latencies_ms.append(round((time.perf_counter() - t0) * 1000.0, 2))
                if "error" in parsed:
                    err = parsed["error"]
                    raise MCPError(err.get("code", -32000), err.get("message", "Unknown MCP error"))
                return parsed.get("result") or {}

    def list_tools(self) -> List[Dict[str, Any]]:
        res = self.request("tools/list", {})
        self.tools_dirty = False
        tools = list(res.get("tools", []))
        self._tool_schemas = {
            t["name"]: t.get("inputSchema", {})
            for t in tools
            if isinstance(t, dict) and isinstance(t.get("name"), str)
        }
        return tools

    def list_resources(self) -> List[Dict[str, Any]]:
        res = self.request("resources/list", {})
        return list(res.get("resources", []))

    def read_resource(self, uri: str) -> Dict[str, Any]:
        return self.request("resources/read", {"uri": uri})

    def call_tool(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        res = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        content = res.get("content") or []
        text = content[0].get("text", "{}") if content else "{}"
        payload = json.loads(text)
        payload["_isError"] = bool(res.get("isError", False))
        return payload

    def record_trace(
        self,
        task_description: str,
        wake_code: str,
        sample_input: Any,
        golden_output: Any,
        skill_name: Optional[str] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "task_description": task_description,
            "wake_code": wake_code,
            "sample_input": sample_input,
            "golden_output": golden_output,
        }
        if skill_name:
            args["skill_name"] = skill_name
        if output_contract:
            args["output_contract"] = output_contract
        return self.call_tool("sleepbrain_record_trace", args)

    def retrieve_skills(
        self,
        task_description: str,
        input_schema_keys: Optional[List[str]] = None,
        top_k: int = 3,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {"task_description": task_description, "top_k": top_k}
        if input_schema_keys is not None:
            args["input_schema_keys"] = input_schema_keys
        return self.call_tool("sleepbrain_retrieve_skills", args)

    def report_drift(
        self,
        skill_name: str,
        reason: str,
        sample_input: Any,
        input_kwargs: Optional[Dict[str, Any]] = None,
        fixed_code: Optional[str] = None,
        expected_output: Any = None,
        has_expected_output: bool = False,
        day: int = 1,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "skill_name": skill_name,
            "reason": reason,
            "sample_input": sample_input,
            "day": day,
        }
        if input_kwargs:
            args["input_kwargs"] = input_kwargs
        if fixed_code is not None:
            args["fixed_code"] = fixed_code
        if has_expected_output or expected_output is not None:
            args["expected_output"] = expected_output
        return self.call_tool("sleepbrain_report_drift", args)

    def attach_drift_fix(
        self,
        skill_name: str,
        fixed_code: str,
        expected_output: Any,
    ) -> Dict[str, Any]:
        return self.call_tool(
            "sleepbrain_attach_drift_fix",
            {
                "skill_name": skill_name,
                "fixed_code": fixed_code,
                "expected_output": expected_output,
            },
        )

    def dream_now(
        self,
        day: int = 1,
        expiry_days: int = 3,
        min_uses: int = 2,
        min_chain_occurrences: int = 2,
    ) -> Dict[str, Any]:
        return self.call_tool(
            "sleepbrain_dream_now",
            {
                "day": day,
                "expiry_days": expiry_days,
                "min_uses": min_uses,
                "min_chain_occurrences": min_chain_occurrences,
            },
        )

    def record_chain(
        self,
        task_description: str,
        steps: List[Dict[str, Any]],
        sample_input: Any,
        golden_output: Any,
        composite_name: Optional[str] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
        day: Optional[int] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "task_description": task_description,
            "steps": steps,
            "sample_input": sample_input,
            "golden_output": golden_output,
        }
        if composite_name is not None:
            args["composite_name"] = composite_name
        if output_contract is not None:
            args["output_contract"] = output_contract
        if day is not None:
            args["day"] = day
        return self.call_tool("sleepbrain_record_chain", args)

    def route_task(
        self,
        task_description: str,
        sample_input: Any,
        output_contract: Optional[List[Dict[str, Any]]] = None,
        day: Optional[int] = None,
        execute: bool = True,
        auto_record: bool = True,
        composite_name_hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "task_description": task_description,
            "sample_input": sample_input,
            "execute": execute,
            "auto_record": auto_record,
        }
        if output_contract is not None:
            args["output_contract"] = output_contract
        if day is not None:
            args["day"] = day
        if composite_name_hint is not None:
            args["composite_name_hint"] = composite_name_hint
        return self.call_tool("sleepbrain_route_task", args)

    def morning_diff(self) -> Dict[str, Any]:
        return self.call_tool("sleepbrain_morning_diff", {})

    def export_pack(
        self,
        skill_names: Optional[List[str]] = None,
        include_dependents: bool = False,
        include_telemetry: bool = False,
        signing_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "include_dependents": include_dependents,
            "include_telemetry": include_telemetry,
        }
        if skill_names is not None:
            args["skill_names"] = skill_names
        if signing_key is not None:
            args["signing_key"] = signing_key
        return self.call_tool("sleepbrain_export_pack", args)

    def import_pack(
        self,
        pack: Dict[str, Any],
        on_conflict: str = "error",
        signing_key: Optional[str] = None,
        require_signature: bool = False,
        allow_repo_skills: bool = False,
        day: Optional[int] = None,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "pack": pack,
            "on_conflict": on_conflict,
            "require_signature": require_signature,
            "allow_repo_skills": allow_repo_skills,
        }
        if signing_key is not None:
            args["signing_key"] = signing_key
        if day is not None:
            args["day"] = day
        return self.call_tool("sleepbrain_import_pack", args)

    def watch_status(self) -> Dict[str, Any]:
        return self.call_tool("sleepbrain_watch_status", {})

    def call_skill(
        self,
        skill_name: str,
        payload: Any,
        kwargs: Optional[Dict[str, Any]] = None,
        day: int = 1,
        contract: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        tool_key = f"skill:{skill_name}"
        if self.tools_dirty or tool_key not in self._tool_schemas:
            try:
                self.list_tools()
            except Exception:
                pass
        schema = self._tool_schemas.get(tool_key)
        args: Dict[str, Any] = {"day": day}
        if isinstance(schema, dict):
            props = schema.get("properties") or {}
            req_fields = set(schema.get("required") or [])
            is_repo = ("files" in req_fields or "files" in props) and ("rows" not in props)
        else:
            is_repo = isinstance(payload, dict) and any(
                isinstance(k, str) and k.endswith(".py") for k in payload.keys()
            )
        if is_repo:
            args["files"] = payload
        else:
            args["rows"] = payload
        if kwargs:
            args["kwargs"] = kwargs
        if contract:
            args["contract"] = contract
        return self.call_tool(tool_key, args)
