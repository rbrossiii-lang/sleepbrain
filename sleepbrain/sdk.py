"""
SleepBrain v1.2.0: Drop-In 5-Line Python SDK (`SleepBrainEngine`).

Lets any AI agent (Claude Code, Cursor, LangGraph, CrewAI, or local Qwen 1.5B)
plug into SleepBrain's persistent SQLite Skill Store, Zero-Template Sleep Compiler,
DriftGuard, and SelfHealingSleep in 5 lines of Python — with cross-process state
persistence across Wake and Sleep restarts.
"""

import ast
from dataclasses import dataclass, field
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from sleepbrain.contracts import extract_default_kwargs, validate_contract
from sleepbrain.healer import DriftGuard, MorningDiff, SelfHealingSleep
from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.sandbox import HardenedASTGate
from sleepbrain.skill_store import (
    SkillRecord,
    SkillRetriever,
    SkillStore,
    validate_skill_name,
)


@dataclass
class PendingTrace:
    task_description: str
    wake_code: str
    sample_input: Any
    golden_output: Any
    skill_name: Optional[str] = None
    output_contract: List[Dict[str, Any]] = field(default_factory=list)
    trace_id: Optional[int] = None


class SleepBrainEngine:
    """
    Drop-in Local Auto-Automation Compiler & Self-Healing Skill Cache.

    Example:
        sb = SleepBrainEngine("./.sleepbrain")
        sb.record_trace("Parse euro prices", code, sample_in, expected_out)
        diff = sb.sleep(day=1)
        ok, out, msg = sb.call_skill("skill_parse_euro_prices", new_rows, field="total")
    """

    def __init__(
        self,
        workspace_dir: str = ".sleepbrain",
        llm_fn: Optional[Callable[[str], str]] = None,
        timeout_s: float = 3.0,
    ):
        self.workspace_dir = workspace_dir
        os.makedirs(workspace_dir, exist_ok=True)
        self.db_path = os.path.join(workspace_dir, "store.db")
        self.export_py_path = os.path.join(workspace_dir, "compiled_skills.py")
        self.store = SkillStore(self.db_path)
        self.synthesizer = LLMSkillSynthesizer(self.store, llm_fn=llm_fn, timeout_s=timeout_s)
        self.guard = DriftGuard(self.store, timeout_s=timeout_s)
        self.healer = SelfHealingSleep(self.store, self.guard, self.synthesizer)
        self.pending_traces: List[PendingTrace] = [
            PendingTrace(
                task_description=r.task_description,
                wake_code=r.wake_code,
                sample_input=r.sample_input,
                golden_output=r.golden_output,
                skill_name=r.skill_name,
                output_contract=r.output_contract,
                trace_id=r.trace_id,
            )
            for r in self.store.list_pending_traces(status="pending")
        ]
        latest = self.store.get_latest_morning_diff()
        self.last_diff: Optional[MorningDiff] = (
            MorningDiff(**latest) if isinstance(latest, dict) else None
        )

    def close(self):
        self.store.close()

    def record_trace(
        self,
        task_description: str,
        wake_code: str,
        sample_input: Any,
        golden_output: Any,
        skill_name: Optional[str] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
    ):
        """Record a verified Wake solution to be compiled into a reusable Python tool during Sleep."""
        if skill_name is not None:
            validate_skill_name(skill_name)
        is_repo = isinstance(wake_code, str) and "def fix_repo(" in wake_code
        extra = {"ast", "typing", "synthesized_repo_skills"} if is_repo else None
        ok_gate, gate_msg = HardenedASTGate.check(wake_code, extra_allowed_imports=extra)
        if not ok_gate:
            raise ValueError(f"Unsafe wake_code rejected by HardenedASTGate: {gate_msg}")

        ok_con, con_msg = validate_contract(output_contract)
        if not ok_con:
            raise ValueError(f"Invalid output_contract: {con_msg}")

        tid = self.store.enqueue_pending_trace(
            task_description=task_description,
            wake_code=wake_code,
            sample_input=sample_input,
            golden_output=golden_output,
            skill_name=skill_name,
            output_contract=output_contract,
        )
        self.pending_traces.append(
            PendingTrace(
                task_description=task_description,
                wake_code=wake_code,
                sample_input=sample_input,
                golden_output=golden_output,
                skill_name=skill_name,
                output_contract=list(output_contract or []),
                trace_id=tid,
            )
        )

    def sleep(self, day: int = 1, expiry_days: int = 3, min_uses: int = 2) -> MorningDiff:
        """
        Run offline Sleep Consolidation:
          1. Compiles & counterfactual-verifies all pending Wake traces.
          2. Self-heals quarantined skills against new drift traces (0 regressions).
          3. Prunes stale unused tools.
          4. Exports clean runnable Python to `<workspace_dir>/compiled_skills.py`.
        """
        self.store.set_current_day(day)
        db_pending = self.store.list_pending_traces(status="pending")
        seen_ids = {r.trace_id for r in db_pending if r.trace_id is not None}
        traces_to_compile: List[PendingTrace] = [
            PendingTrace(
                task_description=r.task_description,
                wake_code=r.wake_code,
                sample_input=r.sample_input,
                golden_output=r.golden_output,
                skill_name=r.skill_name,
                output_contract=r.output_contract,
                trace_id=r.trace_id,
            )
            for r in db_pending
        ]
        for tr in self.pending_traces:
            if tr.trace_id is None:
                traces_to_compile.append(tr)

        compiled_names: List[str] = []
        failed_msgs: List[str] = []
        for tr in traces_to_compile:
            rec, status = self.synthesizer.synthesize(
                task_description=tr.task_description,
                wake_code=tr.wake_code,
                sample_input=tr.sample_input,
                golden_output=tr.golden_output,
                skill_name=tr.skill_name,
                day=day,
                output_contract=tr.output_contract,
            )
            if rec is not None:
                compiled_names.append(rec.name)
                if tr.trace_id is not None:
                    self.store.mark_trace_status(tr.trace_id, "compiled")
            else:
                failed_msgs.append(f"{tr.skill_name or tr.task_description[:40]}: {status}")
                if tr.trace_id is not None:
                    self.store.mark_trace_status(tr.trace_id, "failed")
        self.pending_traces.clear()

        diff = self.healer.run_sleep(day=day, expiry_days=expiry_days, min_uses=min_uses)
        diff.compiled = compiled_names
        diff.failed_traces = failed_msgs
        diff.active_skills = len(self.store.list_skills(status="active"))
        self.store.save_morning_diff(day, diff.to_dict())
        self.store.export_python_module(self.export_py_path, status="active")
        self.last_diff = diff
        return diff

    def retrieve(
        self,
        task_description: str,
        input_schema_keys: Optional[List[str]] = None,
        top_k: int = 3,
    ) -> List[Tuple[SkillRecord, float]]:
        """Retrieve relevant active skills using pure BM25 (zero oracle leakage)."""
        return SkillRetriever.retrieve(
            self.store,
            task_description=task_description,
            input_schema_keys=input_schema_keys,
            top_k=top_k,
        )

    def call_skill(
        self,
        name: str,
        rows: Any,
        contract_fn: Optional[Callable[[Any], bool]] = None,
        day: Optional[int] = None,
        contract_specs: Optional[List[Dict[str, Any]]] = None,
        skill_kwargs: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Tuple[bool, Any, str]:
        """Run a compiled skill inside DriftGuard + SubprocessSandbox."""
        merged_kw = dict(skill_kwargs or {})
        merged_kw.update(kwargs)
        ok, val, msg = self.guard.call_skill(
            name=name,
            args=(rows,),
            kwargs=merged_kw,
            contract_fn=contract_fn,
            contract_specs=contract_specs,
            day=day,
        )
        if not ok and msg.startswith("QUARANTINED"):
            self.store.export_python_module(self.export_py_path, status="active")
        return ok, val, msg

    def report_drift(
        self,
        skill_name: str,
        reason: str,
        sample_input: Any,
        input_kwargs: Optional[Dict[str, Any]] = None,
        fixed_code: Optional[str] = None,
        expected_output: Any = None,
        has_expected_output: bool = False,
        day: Optional[int] = None,
    ) -> int:
        """Report downstream/semantic drift on a skill, quarantining it and queueing overnight healing."""
        ev_id = self.guard.report_drift(
            skill_name=skill_name,
            reason=reason,
            sample_input=sample_input,
            input_kwargs=input_kwargs,
            fixed_code=fixed_code,
            expected_output=expected_output,
            has_expected_output=has_expected_output,
            day=day,
        )
        self.store.export_python_module(self.export_py_path, status="active")
        return ev_id

    def attach_drift_fix(self, skill_name: str, fixed_code: str, expected_output: Any) -> bool:
        """Attach an AI fallback fix for a quarantined skill so Sleep can self-heal it."""
        return self.guard.attach_fallback_fix(skill_name, fixed_code, expected_output)

    @staticmethod
    def _lifted_param_properties(sk: SkillRecord) -> Dict[str, Any]:
        defaults = extract_default_kwargs(sk.source_code, sk.name)
        props: Dict[str, Any] = {}
        try:
            tree = ast.parse(sk.source_code)
            fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == sk.name), None)
            if fn:
                for a in fn.args.args[1:]:
                    dval = defaults.get(a.arg)
                    desc = f"Optional lifted parameter `{a.arg}` (default={dval!r})."
                    props[a.arg] = {"type": "string", "description": desc} if isinstance(dval, str) else {"description": desc}
        except SyntaxError:
            pass
        return props

    def export_tool_schemas(self, fmt: str = "mcp") -> List[Dict[str, Any]]:
        """Export all active compiled skills as OpenAI, Anthropic, or MCP tool schemas."""
        schemas = []
        for sk in self.store.list_skills(status="active"):
            lifted_props = self._lifted_param_properties(sk)
            if sk.is_repo:
                props: Dict[str, Any] = {
                    "files": {"type": "object", "description": "Dict mapping relative file paths to source strings."},
                    **lifted_props,
                    "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
                    "day": {"type": "integer", "description": "Optional logical day counter."},
                    "contract": {"type": "array", "description": "Optional declarative JSON postcondition rules."},
                }
                input_schema = {"type": "object", "properties": props, "required": ["files"]}
            else:
                props = {
                    "rows": {"type": ["array", "object"], "description": "List of input row dicts (or a single dict)."},
                    **lifted_props,
                    "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
                    "day": {"type": "integer", "description": "Optional logical day counter."},
                    "contract": {"type": "array", "description": "Optional declarative JSON postcondition rules."},
                }
                input_schema = {"type": "object", "properties": props, "required": ["rows"]}

            if fmt == "openai":
                schemas.append({
                    "type": "function",
                    "function": {
                        "name": sk.name,
                        "description": f"[SleepBrain v{sk.version}] {sk.docstring} | Signature: {sk.signature}",
                        "parameters": input_schema,
                    },
                })
            elif fmt == "anthropic":
                schemas.append({
                    "name": sk.name,
                    "description": f"[SleepBrain v{sk.version}] {sk.docstring} | Signature: {sk.signature}",
                    "input_schema": input_schema,
                })
            else:  # mcp
                schemas.append({
                    "name": f"skill:{sk.name}",
                    "description": f"[SleepBrain v{sk.version}] {sk.docstring} | Signature: {sk.signature}",
                    "inputSchema": input_schema,
                })
        return schemas
