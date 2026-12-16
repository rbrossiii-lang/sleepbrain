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
import math
import os
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union
import uuid

from sleepbrain.composite import CompositeSkillSynthesizer
from sleepbrain.contracts import extract_default_kwargs, validate_contract
from sleepbrain.frameworks import dispatch_framework_tool_call, export_framework_schemas
from sleepbrain.healer import DriftGuard, MorningDiff, SelfHealingSleep
from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.pack import SkillPackManager
from sleepbrain.router import SkillCostRouter
from sleepbrain.sandbox import HardenedASTGate
from sleepbrain.skill_store import (
    SkillRecord,
    SkillRetriever,
    SkillStore,
    validate_skill_name,
)
from sleepbrain.watch import DreamWatchDaemon, WatchConfig, read_watch_status


def _validate_sdk_int(val: Any, field: str, min_val: Optional[int] = None) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"`{field}` must be an integer (bool not allowed)")
    if val < -(1 << 62) or val > (1 << 62):
        raise ValueError(f"`{field}` out of 64-bit signed integer bounds")
    if min_val is not None and val < min_val:
        raise ValueError(f"`{field}` must be >= {min_val}")
    return val


def _validate_sdk_float(
    val: Any,
    field: str,
    min_val: float = 0.0,
    allow_zero: bool = False,
) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"`{field}` must be a number")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"`{field}` must be finite")
    if allow_zero:
        if fval < min_val:
            raise ValueError(f"`{field}` must be >= {min_val}")
    else:
        if fval <= min_val:
            raise ValueError(f"`{field}` must be > {min_val}")
    return fval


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
        self.timeout_s = _validate_sdk_float(timeout_s, "timeout_s", min_val=0.0, allow_zero=False)
        self.workspace_dir = workspace_dir
        os.makedirs(workspace_dir, exist_ok=True)
        self.db_path = os.path.join(workspace_dir, "store.db")
        self.export_py_path = os.path.join(workspace_dir, "compiled_skills.py")
        self.store = SkillStore(self.db_path)
        self.synthesizer = LLMSkillSynthesizer(self.store, llm_fn=llm_fn, timeout_s=self.timeout_s)
        self.composer = CompositeSkillSynthesizer(self.store, timeout_s=self.timeout_s)
        self.guard = DriftGuard(self.store, timeout_s=self.timeout_s)
        self.healer = SelfHealingSleep(self.store, self.guard, self.synthesizer)
        self.pack_manager = SkillPackManager(self.store, export_py_path=self.export_py_path)
        self._lock = threading.RLock()
        self._watch_daemon: Optional[DreamWatchDaemon] = None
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
        st = self.stop_watch(timeout_s=15.0)
        if st and st.get("daemon_running"):
            return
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
        with self._lock:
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
        with self._lock:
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
        day: Optional[int] = None,
        expiry_days: int = 3,
        min_uses: int = 2,
        min_chain_occurrences: int = 2,
        owner_id: Optional[str] = None,
        wait_for_lease_s: float = 15.0,
        lease_ttl_s: float = 60.0,
        skip_noop: bool = False,
    ) -> MorningDiff:
        """
        Run offline Sleep Consolidation:
          1. Acquires the cross-process WAL `"sleep_consolidation"` lease.
          2. Compiles & counterfactual-verifies claimed pending Wake traces.
          3. Self-heals quarantined skills & re-fuses dependent composites (0 regressions).
          4. Detects recurring multi-tool chains & fuses them into Depth-2+ composites.
          5. Prunes stale unused tools (dependency-safe).
          6. Exports clean runnable Python to `<workspace_dir>/compiled_skills.py`.
        """
        resolved_day = (
            self.store.get_current_day(default=1)
            if day is None
            else _validate_sdk_int(day, "day", min_val=1)
        )
        expiry_days = _validate_sdk_int(expiry_days, "expiry_days", min_val=0)
        min_uses = _validate_sdk_int(min_uses, "min_uses", min_val=1)
        min_chain_occurrences = _validate_sdk_int(
            min_chain_occurrences, "min_chain_occurrences", min_val=1
        )
        wait_s = _validate_sdk_float(
            wait_for_lease_s, "wait_for_lease_s", min_val=0.0, allow_zero=True
        )
        ttl_s = _validate_sdk_float(max(2.0, float(lease_ttl_s)), "lease_ttl_s", min_val=0.1)

        eff_owner = owner_id or f"sdk:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        deadline = time.monotonic() + wait_s
        got_lease = False
        while True:
            if self.store.acquire_lease("sleep_consolidation", eff_owner, ttl_s=ttl_s):
                got_lease = True
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        if not got_lease:
            raise RuntimeError("Sleep consolidation lease is currently held by another process")

        try:
            if day is not None:
                self.store.set_current_day(resolved_day)

            claimed_traces = self.store.claim_pending_traces(eff_owner)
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
            with self._lock:
                for tr in self.pending_traces:
                    if tr.trace_id is None:
                        traces_to_compile.append(tr)
                self.pending_traces.clear()

            compiled_names: List[str] = []
            failed_msgs: List[str] = []
            for tr in traces_to_compile:
                rec, status = self.synthesizer.synthesize(
                    task_description=tr.task_description,
                    wake_code=tr.wake_code,
                    sample_input=tr.sample_input,
                    golden_output=tr.golden_output,
                    skill_name=tr.skill_name,
                    day=resolved_day,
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

            self.store.renew_lease("sleep_consolidation", eff_owner, ttl_s=ttl_s)

            diff = self.healer.run_sleep(
                day=resolved_day if day is not None else None,
                expiry_days=expiry_days,
                min_uses=min_uses,
                skip_prune=True,
                owner_id=eff_owner,
            )

            self.store.renew_lease("sleep_consolidation", eff_owner, ttl_s=ttl_s)

            # Stage 3: Detect recurring multi-tool pipelines and fuse into Depth-2+ composite skills
            claimed_chains = self.store.claim_chain_traces(eff_owner)
            grouped = self.composer.detect_recurring_chains(
                claimed_chains, min_occurrences=min_chain_occurrences
            )
            fused_names: List[str] = []
            existing_composites = [
                s for s in self.store.list_skills(status=None) if s.depth >= 2 and s.composite_steps
            ]
            for chain_key, grp in grouped.items():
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
                            self.store.release_chain_trace_claim(ch.chain_id, owner_id=eff_owner)
                    continue
                target_comp_name = matching_comp.name if matching_comp is not None else None
                valid_grp = list(grp)
                comp_rec, comp_status = self.composer.fuse_traces(
                    valid_grp,
                    day=resolved_day,
                    composite_name=target_comp_name,
                    persist=True,
                )
                if comp_rec is None and "quarantined" in (comp_status or "").lower():
                    for ch in valid_grp:
                        if ch.chain_id is not None:
                            self.store.release_chain_trace_claim(ch.chain_id, owner_id=eff_owner)
                    continue
                if comp_rec is None and len(valid_grp) > 1:
                    cleaned_grp = []
                    bad_traces = []
                    for ch in valid_grp:
                        chk_rec, _ = self.composer.fuse_traces(
                            [ch], day=resolved_day, composite_name=target_comp_name, persist=False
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
                            day=resolved_day,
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

            self.store.renew_lease("sleep_consolidation", eff_owner, ttl_s=ttl_s)

            diff.compiled = compiled_names
            diff.fused = fused_names
            diff.failed_traces = failed_msgs
            diff.pruned = self.store.prune_stale(
                current_day=resolved_day, expiry_days=expiry_days, min_uses=min_uses
            )
            all_skills = self.store.list_skills(status=None)
            diff.active_skills = len([s for s in all_skills if s.status == "active"])
            diff.total_tokens_saved = sum(s.tokens_saved for s in all_skills)
            diff.total_ms_saved = round(sum(s.ms_saved for s in all_skills), 1)
            did_work = bool(
                diff.compiled or diff.fused or diff.healed or diff.pruned or diff.failed_traces
            )
            if (not skip_noop) or did_work:
                self.store.save_morning_diff(resolved_day, diff.to_dict())
                self.store.export_python_module(self.export_py_path, status="active")
                self.last_diff = diff
            return diff
        finally:
            try:
                self.store.release_claimed_traces(eff_owner)
            except Exception:
                pass
            try:
                self.store.release_claimed_chains(eff_owner)
            except Exception:
                pass
            try:
                self.store.release_claimed_drift_events(eff_owner)
            except Exception:
                pass
            try:
                self.store.release_lease("sleep_consolidation", eff_owner)
            except Exception:
                pass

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
            with self._lock:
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
            with self._lock:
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

    # ------------------------------------------------------------------
    # Background Dream Watch Daemon
    # ------------------------------------------------------------------
    def watch_once(self, force: bool = False, **watch_kwargs: Any) -> Dict[str, Any]:
        """Run a single Watch tick (or forced consolidation cycle) and return cycle telemetry."""
        cfg = WatchConfig(**watch_kwargs) if watch_kwargs else WatchConfig()
        daemon = DreamWatchDaemon(engine=self, config=cfg)
        return daemon.run_once(force=force).to_dict()

    def start_watch(
        self,
        config: Optional[WatchConfig] = None,
        on_cycle: Optional[Callable[[Any], None]] = None,
        **watch_kwargs: Any,
    ) -> DreamWatchDaemon:
        """Start the background Dream Watch thread inside this SleepBrainEngine."""
        with self._lock:
            if self._watch_daemon is not None and self._watch_daemon.is_running:
                return self._watch_daemon
            cfg = config or (WatchConfig(**watch_kwargs) if watch_kwargs else WatchConfig())
            daemon = DreamWatchDaemon(engine=self, config=cfg, on_cycle=on_cycle)
            daemon.start()
            self._watch_daemon = daemon
            return daemon

    def stop_watch(self, timeout_s: float = 5.0) -> Optional[Dict[str, Any]]:
        """Stop the background Dream Watch thread gracefully if running."""
        with self._lock:
            daemon = self._watch_daemon
        if daemon is None:
            return None
        res = daemon.stop(timeout_s=timeout_s)
        with self._lock:
            if not daemon.is_running and self._watch_daemon is daemon:
                self._watch_daemon = None
        return res

    def watch_status(self) -> Dict[str, Any]:
        """Inspect background Watch daemon status, lease state, and pending queue counts."""
        with self._lock:
            daemon = self._watch_daemon
        if daemon is not None:
            return daemon.status()
        status = read_watch_status(self.store)
        status["daemon_running"] = False
        return status

    # ------------------------------------------------------------------
    # Zero-Trust Portable Skill Packs (.sbpack.json)
    # ------------------------------------------------------------------
    def export_pack(
        self,
        skill_names: Optional[List[str]] = None,
        output_path: Optional[str] = None,
        include_dependents: bool = False,
        include_telemetry: bool = False,
        signing_key: Optional[Union[str, bytes]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Export active skills (with automatic dependency closure) as a deterministic `.sbpack.json` bundle."""
        return self.pack_manager.export_pack(
            skill_names=skill_names,
            output_path=output_path,
            include_dependents=include_dependents,
            include_telemetry=include_telemetry,
            signing_key=signing_key,
            metadata=metadata,
        )

    def import_pack(
        self,
        pack_or_path: Union[str, Dict[str, Any]],
        on_conflict: str = "error",
        signing_key: Optional[Union[str, bytes]] = None,
        require_signature: bool = False,
        allow_repo_skills: bool = True,
        require_evidence: bool = True,
        allow_local_regression: bool = False,
        day: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Zero-Trust verify and import a `.sbpack.json` SkillPack into this workspace."""
        if day is not None:
            day = _validate_sdk_int(day, "day", min_val=1)
        return self.pack_manager.import_pack(
            pack_or_path=pack_or_path,
            on_conflict=on_conflict,
            signing_key=signing_key,
            require_signature=require_signature,
            allow_repo_skills=allow_repo_skills,
            require_evidence=require_evidence,
            allow_local_regression=allow_local_regression,
            day=day,
            timeout_s=self.timeout_s,
        )

    # ------------------------------------------------------------------
    # Multi-Framework Schema Export & Dispatch
    # ------------------------------------------------------------------
    @staticmethod
    def _lifted_param_properties(sk: SkillRecord) -> Dict[str, Any]:
        from sleepbrain.frameworks import lifted_param_properties
        return lifted_param_properties(sk)

    def export_tool_schemas(self, fmt: str = "mcp") -> List[Dict[str, Any]]:
        """Export all active compiled skills as OpenAI, Anthropic, LangGraph/LangChain, or MCP tool schemas."""
        return export_framework_schemas(self.store, fmt=fmt)

    def dispatch_tool_call(
        self,
        payload: Dict[str, Any],
        fmt: str = "auto",
        day: Optional[int] = None,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute an OpenAI, Anthropic, LangGraph, or MCP tool call through SleepBrain's sandbox & DriftGuard."""
        if day is not None:
            day = _validate_sdk_int(day, "day")
        return dispatch_framework_tool_call(
            self,
            payload=payload,
            fmt=fmt,
            day=day,
            session_id=session_id,
        )
