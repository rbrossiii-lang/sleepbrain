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
    WorkspaceSleepLock,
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
        lock_timeout_s: float = 30.0,
        monotonic_day: bool = False,
        skip_prune: bool = False,
        on_lock_acquired: Optional[Callable[[], None]] = None,
    ) -> MorningDiff:
        """
        Run offline Sleep Consolidation (cross-process lock-safe):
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

        with WorkspaceSleepLock(self.workspace_dir, lock_name=".sleep.lock", timeout_s=lock_timeout_s):
            if on_lock_acquired is not None:
                on_lock_acquired()
            self.store.recover_orphaned_claims()
            self.store.set_current_day(day, monotonic=monotonic_day)
            eff_day = self.store.get_current_day(default=day) if monotonic_day else day

            claimed_traces = self.store.claim_pending_traces(limit=500)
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
                for r in claimed_traces
            ]
            for tr in self.pending_traces:
                if tr.trace_id is None:
                    traces_to_compile.append(tr)
            self.pending_traces.clear()

            compiled_names: List[str] = []
            failed_msgs: List[str] = []
            for tr in traces_to_compile:
                try:
                    rec, status = self.synthesizer.synthesize(
                        task_description=tr.task_description,
                        wake_code=tr.wake_code,
                        sample_input=tr.sample_input,
                        golden_output=tr.golden_output,
                        skill_name=tr.skill_name,
                        day=eff_day,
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
                except Exception as exc:
                    failed_msgs.append(f"{tr.skill_name or tr.task_description[:40]}: {type(exc).__name__}: {exc}")
                    if tr.trace_id is not None:
                        self.store.mark_trace_status(tr.trace_id, "failed")

            diff = self.healer.run_sleep(
                day=eff_day,
                expiry_days=expiry_days,
                min_uses=min_uses,
                skip_prune=True,
                monotonic_day=monotonic_day,
            )

            # Stage 3: Atomically claim chains, fuse >= min_chain_occurrences, and release < threshold back to pending
            claimed_chains = self.store.claim_chain_traces(limit=500)
            all_grouped = self.composer.detect_recurring_chains(claimed_chains, min_occurrences=1)
            eff_min = max(1, int(min_chain_occurrences))
            fused_names: List[str] = []
            existing_composites = [
                s for s in self.store.list_skills(status=None) if s.depth >= 2 and s.composite_steps
            ]
            for chain_key, grp in all_grouped.items():
                if len(grp) < eff_min:
                    for ch in grp:
                        if ch.chain_id is not None:
                            self.store.mark_chain_status(ch.chain_id, "pending")
                    continue

                matching_comp = next(
                    (
                        s for s in existing_composites
                        if tuple(st.get("skill") for st in s.composite_steps if isinstance(st, dict)) == chain_key
                    ),
                    None,
                )
                if matching_comp is not None and matching_comp.status == "quarantined":
                    for ch in grp:
                        if ch.chain_id is not None:
                            self.store.mark_chain_status(ch.chain_id, "pending")
                    continue

                target_comp_name = matching_comp.name if matching_comp is not None else None
                valid_grp = list(grp)
                comp_rec, comp_status = self.composer.fuse_traces(
                    valid_grp,
                    day=eff_day,
                    composite_name=target_comp_name,
                    persist=True,
                )
                had_chain_failure = False
                if comp_rec is None and len(valid_grp) > 1:
                    cleaned_grp = []
                    bad_traces = []
                    for ch in valid_grp:
                        chk_rec, _ = self.composer.fuse_traces(
                            [ch], day=eff_day, composite_name=target_comp_name, persist=False
                        )
                        if chk_rec is not None:
                            cleaned_grp.append(ch)
                        else:
                            bad_traces.append(ch)
                    for bch in bad_traces:
                        if bch.chain_id is not None:
                            self.store.mark_chain_status(bch.chain_id, "failed")
                    if bad_traces:
                        had_chain_failure = True
                    if len(cleaned_grp) >= eff_min:
                        comp_rec, comp_status = self.composer.fuse_traces(
                            cleaned_grp,
                            day=eff_day,
                            composite_name=target_comp_name,
                            persist=True,
                        )
                        valid_grp = cleaned_grp
                        if comp_rec is None:
                            had_chain_failure = True
                    else:
                        for cch in cleaned_grp:
                            if cch.chain_id is not None:
                                self.store.mark_chain_status(cch.chain_id, "pending")
                        valid_grp = []
                        had_chain_failure = True
                elif comp_rec is None:
                    had_chain_failure = bool(valid_grp)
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
                elif had_chain_failure:
                    failed_msgs.append(f"chain({'->'.join(chain_key)}): {comp_status}")

            diff.compiled = compiled_names
            diff.fused = fused_names
            diff.failed_traces = failed_msgs
            if not skip_prune:
                diff.pruned = self.store.prune_stale(
                    current_day=eff_day, expiry_days=expiry_days, min_uses=min_uses
                )
            snap = self.store.read_mcp_snapshot()
            all_skills = snap["skills"]
            diff.active_skills = len([s for s in all_skills if s.status == "active"])
            diff.total_tokens_saved = sum(s.tokens_saved for s in all_skills)
            diff.total_ms_saved = round(sum(s.ms_saved for s in all_skills), 1)
            self.store.save_morning_diff(eff_day, diff.to_dict())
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
        reserved = {"rows", "files", "kwargs", "day", "contract"}
        try:
            tree = ast.parse(sk.source_code)
            fn = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == sk.name), None)
            if fn:
                for a in list(fn.args.posonlyargs) + list(fn.args.args[1:]) + list(fn.args.kwonlyargs):
                    if a.arg in reserved:
                        continue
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
                    elif isinstance(dval, list):
                        props[a.arg] = {"type": "array", "description": desc}
                    elif isinstance(dval, dict):
                        props[a.arg] = {"type": "object", "description": desc}
                    else:
                        props[a.arg] = {"type": "string", "description": desc}
        except SyntaxError:
            pass
        return props

    def export_tool_schemas(self, fmt: str = "mcp") -> List[Dict[str, Any]]:
        """Export all active compiled skills as OpenAI, Anthropic, LangChain, or MCP tool schemas."""
        return self.to_framework_tools(framework=fmt)

    def to_framework_tools(self, framework: str = "openai") -> List[Dict[str, Any]]:
        """Export active skills via FrameworkToolBridge (`openai | anthropic | langchain | mcp`)."""
        from sleepbrain.frameworks import FrameworkToolBridge
        return FrameworkToolBridge(self).export_tools(framework=framework)

    def dispatch_tool_call(
        self,
        tool_name: str,
        arguments: Any,
        framework: str = "openai",
        day: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Dispatch a tool invocation payload from OpenAI, Anthropic, LangChain, or MCP through DriftGuard."""
        from sleepbrain.frameworks import FrameworkToolBridge
        return FrameworkToolBridge(self).dispatch_call(
            tool_name=tool_name, arguments=arguments, framework=framework, day=day
        )

    def export_pack(
        self,
        output_path: Optional[str] = None,
        skill_names: Optional[List[str]] = None,
        pack_name: str = "sleepbrain_pack",
        pack_version: str = "1.0.0",
        signing_key: Optional[str] = None,
        include_skill_md: bool = False,
    ) -> Dict[str, Any]:
        """Export verified active skills + transitive dependencies into a canonical Skill Pack."""
        from sleepbrain.pack import export_skill_pack
        return export_skill_pack(
            self,
            output_path=output_path,
            skill_names=skill_names,
            pack_name=pack_name,
            pack_version=pack_version,
            signing_key=signing_key,
            include_skill_md=include_skill_md,
        )

    def import_pack(
        self,
        pack_source: str,
        on_conflict: str = "skip",
        verify_key: Optional[str] = None,
        require_signature: bool = False,
        allow_repo_skills: bool = False,
        day: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Zero-trust import of a Skill Pack with AST, sandbox, counterfactual, and contract re-verification."""
        from sleepbrain.pack import import_skill_pack
        return import_skill_pack(
            self,
            pack_source=pack_source,
            on_conflict=on_conflict,
            verify_key=verify_key,
            require_signature=require_signature,
            allow_repo_skills=allow_repo_skills,
            day=day,
        )

    def create_watch_daemon(
        self,
        interval_s: float = 1.0,
        expiry_days: int = 3,
        min_uses: int = 2,
        min_chain_occurrences: int = 2,
        prune_interval_cycles: int = 30,
    ):
        """Construct an interrupt-safe background DreamWatchDaemon for this workspace."""
        from sleepbrain.watch import DreamWatchDaemon
        return DreamWatchDaemon(
            workspace_dir=self.workspace_dir,
            interval_s=interval_s,
            expiry_days=expiry_days,
            min_uses=min_uses,
            min_chain_occurrences=min_chain_occurrences,
            prune_interval_cycles=prune_interval_cycles,
            llm_fn=self.synthesizer.llm_fn,
            timeout_s=self.guard.timeout_s,
        )

    def watch_once(
        self,
        expiry_days: int = 3,
        min_uses: int = 2,
        min_chain_occurrences: int = 2,
        force_prune: bool = False,
    ) -> Dict[str, Any]:
        """Execute one non-blocking DreamWatchDaemon consolidation pass."""
        daemon = self.create_watch_daemon(
            expiry_days=expiry_days,
            min_uses=min_uses,
            min_chain_occurrences=min_chain_occurrences,
        )
        try:
            return daemon.run_cycle(force_prune=force_prune)
        finally:
            daemon.close()
