"""
SleepBrain v1.2.0: Drop-In 5-Line Python SDK (`SleepBrainEngine`).

Lets any AI agent (Claude Code, Cursor, LangGraph, CrewAI, or local Qwen 1.5B)
plug into SleepBrain's persistent SQLite Skill Store, Zero-Template Sleep Compiler,
DriftGuard, and SelfHealingSleep in 5 lines of Python — with cross-process state
persistence across Wake and Sleep restarts.
"""

import ast
import copy
from dataclasses import dataclass, field
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from sleepbrain.composite import CompositeSkillSynthesizer
from sleepbrain.contracts import extract_default_kwargs, validate_contract
from sleepbrain.healer import DriftGuard, MorningDiff, SelfHealingSleep
from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.router import SkillCostRouter
from sleepbrain.sandbox import HardenedASTGate
from sleepbrain.skill_store import (
    SkillRecord,
    SkillRetriever,
    SkillStore,
    validate_skill_name,
)


def _validate_sdk_int(val: Any, field: str, min_val: Optional[int] = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"`{field}` must be an integer (bool not allowed)")
    if val < -(1 << 62) or val > (1 << 62):
        raise ValueError(f"`{field}` out of 64-bit signed integer bounds")
    if min_val is not None and val < min_val:
        raise ValueError(f"`{field}` must be >= {min_val}")
    return val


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
    Drop-in Local Auto-Automation Compiler, Composite Pipeline Fuser & Self-Healing Skill Cache.

    Example:
        sb = SleepBrainEngine("./.sleepbrain")
        sb.record_trace("Parse euro prices", code, sample_in, expected_out)
        diff = sb.sleep(day=1)
        res = sb.route_and_run("Parse euro prices in 'total'", new_rows)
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
        self.composer = CompositeSkillSynthesizer(self.store, timeout_s=timeout_s)
        self.guard = DriftGuard(self.store, timeout_s=timeout_s)
        self.healer = SelfHealingSleep(self.store, self.guard, self.synthesizer)
        self._session_chains: Dict[str, List[Dict[str, Any]]] = {}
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
        is_repo = False
        if isinstance(wake_code, str):
            try:
                _wt = ast.parse(wake_code)
                is_repo = any(
                    isinstance(n, ast.FunctionDef) and n.name == "fix_repo"
                    for n in _wt.body
                )
            except SyntaxError:
                is_repo = False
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

    def record_chain_trace(
        self,
        task_description: str,
        steps: List[Dict[str, Any]],
        sample_input: Any,
        golden_output: Any,
        composite_name: Optional[str] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
        day: Optional[int] = None,
    ) -> int:
        """Record a verified multi-step tool sequence (`skill_A -> skill_B -> ...`) for Sleep fusion."""
        if not isinstance(steps, list) or len(steps) < 2:
            raise ValueError("`steps` must be a list of at least 2 step dicts")
        norm_steps: List[Dict[str, Any]] = []
        for idx, st in enumerate(steps):
            if not isinstance(st, dict) or not isinstance(st.get("skill_name"), str) or not st.get("skill_name"):
                raise ValueError(f"Step #{idx} missing valid `skill_name`")
            validate_skill_name(st["skill_name"])
            kw = st.get("kwargs")
            if kw is not None and not isinstance(kw, dict):
                raise ValueError(f"Step #{idx} `kwargs` must be a dict")
            norm_steps.append({"skill_name": st["skill_name"], "kwargs": dict(kw or {})})
        if composite_name is not None:
            validate_skill_name(composite_name)
        ok_con, con_msg = validate_contract(output_contract)
        if not ok_con:
            raise ValueError(f"Invalid output_contract: {con_msg}")
        eff_day = self.store.get_current_day(default=1) if day is None else _validate_sdk_int(day, "day")
        return self.store.enqueue_chain_trace(
            task_description=task_description,
            steps=norm_steps,
            sample_input=sample_input,
            golden_output=golden_output,
            composite_name=composite_name,
            output_contract=output_contract,
            day=eff_day,
        )

    def commit_chain(
        self,
        session_id: str,
        task_description: str,
        composite_name: Optional[str] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
        day: Optional[int] = None,
    ) -> Optional[int]:
        """Persist consecutive successful `call_skill(..., session_id=...)` steps as a chain trace."""
        buf = self._session_chains.pop(session_id, [])
        if len(buf) < 2:
            return None
        for i in range(1, len(buf)):
            if buf[i]["pre_input"] != buf[i - 1]["output"]:
                return None
        steps = [{"skill_name": x["skill_name"], "kwargs": x["kwargs"]} for x in buf]
        return self.record_chain_trace(
            task_description=task_description,
            steps=steps,
            sample_input=buf[0]["pre_input"],
            golden_output=buf[-1]["output"],
            composite_name=composite_name,
            output_contract=output_contract,
            day=day,
        )

    def sleep(
        self,
        day: int = 1,
        expiry_days: int = 3,
        min_uses: int = 2,
        min_chain_occurrences: int = 2,
    ) -> MorningDiff:
        """
        Run offline Sleep Consolidation:
          1. Compiles & counterfactual-verifies all pending Wake traces.
          2. Self-heals quarantined skills & re-fuses dependent composites (0 regressions).
          3. Detects recurring multi-tool chains & fuses them into Depth-2+ composites.
          4. Prunes stale unused tools (dependency-safe).
          5. Exports clean runnable Python to `<workspace_dir>/compiled_skills.py`.
        """
        day = _validate_sdk_int(day, "day")
        expiry_days = _validate_sdk_int(expiry_days, "expiry_days", min_val=0)
        min_uses = _validate_sdk_int(min_uses, "min_uses", min_val=1)
        min_chain_occurrences = _validate_sdk_int(min_chain_occurrences, "min_chain_occurrences", min_val=1)
        self.store.set_current_day(day)
        db_pending = self.store.list_pending_traces(status="pending")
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

        diff = self.healer.run_sleep(
            day=day,
            expiry_days=expiry_days,
            min_uses=min_uses,
            skip_prune=True,
        )

        # Stage 3: Detect recurring multi-tool pipelines and fuse into Depth-2+ composite skills
        pending_chains = self.store.list_chain_traces(status="pending")
        grouped = self.composer.detect_recurring_chains(
            pending_chains, min_occurrences=min_chain_occurrences
        )
        fused_names: List[str] = []
        existing_composites = [
            s for s in self.store.list_skills(status=None) if s.depth >= 2 and s.composite_steps
        ]
        for chain_key, grp in grouped.items():
            # Reuse existing composite with identical skill sequence if active (avoid duplicates)
            matching_comp = next(
                (
                    s for s in existing_composites
                    if tuple(st.get("skill") for st in s.composite_steps if isinstance(st, dict)) == chain_key
                ),
                None,
            )
            if matching_comp is not None and matching_comp.status == "quarantined":
                continue
            target_comp_name = matching_comp.name if matching_comp is not None else None
            valid_grp = list(grp)
            comp_rec, comp_status = self.composer.fuse_traces(
                valid_grp,
                day=day,
                composite_name=target_comp_name,
                persist=True,
            )
            if comp_rec is None and len(valid_grp) > 1:
                # Filter out individual poisoned/mismatched traces so healthy repeats still fuse
                cleaned_grp = []
                bad_traces = []
                for ch in valid_grp:
                    chk_rec, _ = self.composer.fuse_traces(
                        [ch], day=day, composite_name=target_comp_name, persist=False
                    )
                    if chk_rec is not None:
                        cleaned_grp.append(ch)
                    else:
                        bad_traces.append(ch)
                for bch in bad_traces:
                    if bch.chain_id is not None:
                        self.store.mark_chain_status(bch.chain_id, "failed")
                eff_min = max(1, int(min_chain_occurrences))
                if len(cleaned_grp) >= eff_min:
                    comp_rec, comp_status = self.composer.fuse_traces(
                        cleaned_grp,
                        day=day,
                        composite_name=target_comp_name,
                        persist=True,
                    )
                    valid_grp = cleaned_grp
                else:
                    valid_grp = []
            elif comp_rec is None:
                for ch in valid_grp:
                    if ch.chain_id is not None:
                        self.store.mark_chain_status(ch.chain_id, "failed")
                valid_grp = []

            if comp_rec is not None:
                if comp_rec.name not in fused_names:
                    fused_names.append(comp_rec.name)
                for ch in valid_grp:
                    if ch.chain_id is not None:
                        self.store.mark_chain_status(ch.chain_id, "fused")
            else:
                failed_msgs.append(f"chain({'->'.join(chain_key)}): {comp_status}")

        diff.compiled = compiled_names
        diff.fused = fused_names
        diff.failed_traces = failed_msgs
        diff.pruned = self.store.prune_stale(
            current_day=day, expiry_days=expiry_days, min_uses=min_uses
        )
        all_skills = self.store.list_skills(status=None)
        diff.active_skills = len([s for s in all_skills if s.status == "active"])
        diff.total_tokens_saved = sum(s.tokens_saved for s in all_skills)
        diff.total_ms_saved = round(sum(s.ms_saved for s in all_skills), 1)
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

    def plan_route(self, task_description: str, sample_input: Any) -> Dict[str, Any]:
        """Compute a zero-oracle-leakage Cost-Router execution plan."""
        return SkillCostRouter.plan(self.store, task_description=task_description, sample_input=sample_input)

    def route_and_run(
        self,
        task_description: str,
        sample_input: Any,
        llm_fn: Optional[Callable[[str], Any]] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
        contract_fn: Optional[Callable[[Any], bool]] = None,
        day: Optional[int] = None,
        auto_record: bool = True,
        skill_name_hint: Optional[str] = None,
        composite_name_hint: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a task via the 3-tier Cost-Router (Composite -> Wake Chain -> LLM Fallback)."""
        if day is not None:
            day = _validate_sdk_int(day, "day")
        res = SkillCostRouter.route_and_run(
            self,
            task_description=task_description,
            sample_input=sample_input,
            llm_fn=llm_fn,
            output_contract=output_contract,
            contract_fn=contract_fn,
            day=day,
            auto_record=auto_record,
            skill_name_hint=skill_name_hint,
            composite_name_hint=composite_name_hint,
        )
        if res.get("quarantined_skills"):
            self.store.export_python_module(self.export_py_path, status="active")
        return res

    def call_skill(
        self,
        name: str,
        rows: Any,
        contract_fn: Optional[Callable[[Any], bool]] = None,
        day: Optional[int] = None,
        contract_specs: Optional[List[Dict[str, Any]]] = None,
        skill_kwargs: Optional[Dict[str, Any]] = None,
        session_id: Optional[str] = None,
        **kwargs: Any,
    ) -> Tuple[bool, Any, str]:
        """Run a compiled skill inside DriftGuard + SubprocessSandbox."""
        if day is not None:
            day = _validate_sdk_int(day, "day")
        merged_kw = dict(skill_kwargs or {})
        merged_kw.update(kwargs)
        pre_snapshot = copy.deepcopy(rows) if session_id else None
        ok, val, msg = self.guard.call_skill(
            name=name,
            args=(rows,),
            kwargs=merged_kw,
            contract_fn=contract_fn,
            contract_specs=contract_specs,
            day=day,
        )
        if ok and session_id:
            if len(self._session_chains) > 512 and session_id not in self._session_chains:
                oldest_sid = next(iter(self._session_chains))
                self._session_chains.pop(oldest_sid, None)
            buf = self._session_chains.setdefault(session_id, [])
            if buf and buf[-1]["output"] != pre_snapshot:
                buf.clear()
            if len(buf) >= 64:
                buf.pop(0)
            buf.append(
                {
                    "skill_name": name,
                    "kwargs": dict(merged_kw),
                    "pre_input": pre_snapshot,
                    "output": copy.deepcopy(val),
                }
            )
        elif not ok and session_id:
            self._session_chains.pop(session_id, None)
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
        if day is not None:
            day = _validate_sdk_int(day, "day")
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
                for a in list(fn.args.args[1:]) + list(fn.args.kwonlyargs):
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

            badge = f"v{sk.version} Composite d{sk.depth}" if sk.depth >= 2 else f"v{sk.version}"
            desc_str = f"[SleepBrain {badge}] {sk.docstring} | Signature: {sk.signature}"
            if fmt == "openai":
                schemas.append({
                    "type": "function",
                    "function": {
                        "name": sk.name,
                        "description": desc_str,
                        "parameters": input_schema,
                    },
                })
            elif fmt == "anthropic":
                schemas.append({
                    "name": sk.name,
                    "description": desc_str,
                    "input_schema": input_schema,
                })
            else:  # mcp
                schemas.append({
                    "name": f"skill:{sk.name}",
                    "description": desc_str,
                    "inputSchema": input_schema,
                })
        return schemas
