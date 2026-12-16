"""
SleepBrain v1.2.0: Persistent Wake-Time DriftGuard + Overnight SelfHealingSleep + MorningDiff.

Directly closes the Execution-Shift / Environment-Drift gap:
  - Text-memory dreaming silently hallucinates stale notes when schemas/APIs mutate.
  - Frozen compiled skill libraries crash permanently.
  - SleepBrain's `DriftGuard` detects runtime or contract failures (via Python
    callbacks, declarative JSON `output_contract` rules, or client `report_drift`) ->
    immediately quarantines the stale skill and persists the `DriftEvent` in SQLite ->
    and `SelfHealingSleep` re-compiles & regression-verifies the healed tool overnight
    (preserving cumulative telemetry and surviving process restarts!), emitting a
    clean plain-English `MorningDiff`!
"""

import ast
import copy
from dataclasses import asdict, dataclass, field
import threading
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from sleepbrain.contracts import evaluate_contract, extract_default_kwargs, validate_contract
from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.skill_store import (
    DriftEventRecord,
    EvidenceCase,
    SkillRecord,
    SkillStore,
)


@dataclass
class DriftEvent:
    skill_name: str
    day: int
    reason: str
    input_args: List[Any]
    input_kwargs: Dict[str, Any]
    healed_wake_code: Optional[str] = None
    expected_output: Any = None
    has_expected_output: bool = False
    event_id: Optional[int] = None


@dataclass
class MorningDiff:
    day: int
    compiled: List[str] = field(default_factory=list)
    fused: List[str] = field(default_factory=list)
    healed: List[str] = field(default_factory=list)
    quarantined: List[str] = field(default_factory=list)
    pruned: List[str] = field(default_factory=list)
    failed_traces: List[str] = field(default_factory=list)
    active_skills: int = 0
    total_tokens_saved: int = 0
    total_ms_saved: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def plain_english(self) -> str:
        fused_part = f"{len(self.fused)} composite tools fused, " if self.fused else ""
        return (
            f"Morning Diff (Day {self.day}): "
            f"{len(self.compiled)} new tools compiled, "
            f"{fused_part}"
            f"{len(self.healed)} drifted tools self-healed, "
            f"{len(self.quarantined)} quarantined, "
            f"{len(self.pruned)} stale tools pruned "
            f"({self.active_skills} active tools, ~{self.total_tokens_saved} tokens saved)."
        )


def _allowed_kwarg_names(source_code: str, fn_name: str) -> Set[str]:
    """Extract valid keyword parameter names (excluding positional arg #0) via AST."""
    try:
        tree = ast.parse(source_code)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == fn_name:
                pos_tail = [a.arg for a in node.args.args[1:]]
                kw_only = [a.arg for a in node.args.kwonlyargs]
                return set(pos_tail) | set(kw_only)
    except SyntaxError:
        pass
    return set()


def _extract_ast_defaults(src: str, fname: str) -> Dict[str, Any]:
    """Extract literal/signed numeric defaults from positional and kwonly args."""
    def _const_val(node: Optional[ast.AST]) -> Tuple[bool, Any]:
        if isinstance(node, ast.Constant):
            return True, node.value
        if (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and isinstance(node.operand.value, (int, float))
        ):
            return True, -node.operand.value
        return False, None

    try:
        tree = ast.parse(src)
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == fname:
                out: Dict[str, Any] = {}
                args_list = node.args.args
                defs = node.args.defaults
                offset = len(args_list) - len(defs)
                for a, d in zip(args_list[offset:], defs):
                    ok_c, val = _const_val(d)
                    if ok_c:
                        out[a.arg] = val
                for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults):
                    if d is not None:
                        ok_c, val = _const_val(d)
                        if ok_c:
                            out[a.arg] = val
                return out
    except SyntaxError:
        pass
    return {}


class DriftGuard:
    """
    Executes compiled skills inside `SubprocessSandbox` with automatic Drift Detection.
    If a skill crashes or violates its contract/validator under Execution Shift,
    it is immediately quarantined and persisted to SQLite for overnight Self-Healing.
    """

    def __init__(self, store: SkillStore, timeout_s: float = 3.0):
        self.store = store
        self.timeout_s = timeout_s
        self._q_lock = threading.RLock()
        self.drift_queue: List[DriftEvent] = []
        self._sync_from_store()

    def _sync_from_store(self):
        pending = self.store.list_drift_events(status="pending")
        with self._q_lock:
            unsaved = [ev for ev in self.drift_queue if ev.event_id is None]
            self.drift_queue = [
                DriftEvent(
                    skill_name=r.skill_name,
                    day=r.day,
                    reason=r.reason,
                    input_args=r.input_args,
                    input_kwargs=r.input_kwargs,
                    healed_wake_code=r.healed_wake_code,
                    expected_output=r.expected_output,
                    has_expected_output=r.has_expected_output,
                    event_id=r.event_id,
                )
                for r in pending
            ] + unsaved

    def call_skill(
        self,
        name: str,
        args: Tuple[Any, ...] = (),
        kwargs: Optional[Dict[str, Any]] = None,
        contract_fn: Optional[Callable[[Any], bool]] = None,
        contract_specs: Optional[List[Dict[str, Any]]] = None,
        day: Optional[int] = None,
        est_tokens_saved: int = 350,
        est_llm_ms: float = 8000.0,
    ) -> Tuple[bool, Any, str]:
        if contract_fn is not None and not callable(contract_fn):
            return False, None, "Invalid contract_fn: must be callable"

        if contract_specs is not None:
            ok_cs, msg_cs = validate_contract(contract_specs)
            if not ok_cs:
                return False, None, f"Invalid contract specification: {msg_cs}"

        skill = self.store.get(name)
        if skill is None:
            return False, None, f"Skill `{name}` not found"
        if skill.status != "active":
            return False, None, f"Skill `{name}` is {skill.status} (fallback to AI)"

        call_kw = dict(kwargs or {})
        allowed_kw = _allowed_kwarg_names(skill.source_code, skill.name)
        bad_kw = [k for k in call_kw.keys() if k not in allowed_kw]
        if bad_kw:
            return False, None, f"Invalid keyword argument(s) for `{name}`: {bad_kw}"

        eff_day = self.store.get_current_day(default=1) if day is None else int(day)
        is_repo_skill = bool(skill.is_repo) and bool(args) and isinstance(args[0], dict)

        if is_repo_skill:
            res = SubprocessSandbox.run_repo(
                code=skill.source_code,
                fn_name=skill.name,
                files=args[0],
                kwargs=call_kw,
                timeout_s=self.timeout_s,
            )
        else:
            res = SubprocessSandbox.run(
                code=skill.source_code,
                fn_name=skill.name,
                args=args,
                kwargs=call_kw,
                timeout_s=self.timeout_s,
            )

        drift_reason = None
        if not res.ok:
            if str(res.error).startswith("SerializationError"):
                return False, None, f"Invalid input ({res.error})"
            drift_reason = f"Runtime failure under Execution Shift: {res.error}"
        elif contract_fn is not None:
            try:
                if not contract_fn(res.value):
                    drift_reason = "Postcondition contract violated under Execution Shift"
            except Exception as e:
                drift_reason = f"Contract validator raised {type(e).__name__}: {e}"

        if drift_reason is None:
            merged_specs = list(skill.output_contract or []) + list(contract_specs or [])
            if merged_specs:
                default_kw = extract_default_kwargs(skill.source_code, skill.name)
                ok_dec, dec_reason = evaluate_contract(
                    merged_specs,
                    res.value,
                    input_args=args,
                    call_kwargs=call_kw,
                    default_kwargs=default_kw,
                )
                if not ok_dec:
                    drift_reason = dec_reason

        if drift_reason:
            self._record_quarantine(
                skill_name=name,
                day=eff_day,
                reason=drift_reason,
                input_args=list(args),
                input_kwargs=call_kw,
            )
            return False, None, f"QUARANTINED `{name}`: {drift_reason}"

        ms_saved = max(0.0, est_llm_ms - res.elapsed_ms)
        self.store.record_outcome(
            name,
            won=True,
            day=eff_day,
            tokens_saved=est_tokens_saved,
            ms_saved=ms_saved,
        )
        return True, res.value, "ok"

    def _cascade_quarantine_dependents(self, skill_name: str, day: int, reason: str) -> List[str]:
        """Immediately quarantine any active composite tools depending on a drifted skill."""
        cascaded: List[str] = []
        for dep in self.store.list_dependents(skill_name, status="active", recursive=True):
            self.store.set_status(dep.name, "quarantined")
            cascaded.append(dep.name)
        return cascaded

    def _record_quarantine(
        self,
        skill_name: str,
        day: int,
        reason: str,
        input_args: List[Any],
        input_kwargs: Dict[str, Any],
        healed_wake_code: Optional[str] = None,
        expected_output: Any = None,
        has_expected_output: bool = False,
        record_failure_outcome: bool = True,
    ) -> int:
        ev_id, _, _ = self.store.quarantine_skill_atomic(
            skill_name=skill_name,
            day=day,
            reason=reason,
            input_args=copy.deepcopy(input_args),
            input_kwargs=copy.deepcopy(input_kwargs or {}),
            healed_wake_code=healed_wake_code,
            expected_output=copy.deepcopy(expected_output) if has_expected_output else None,
            has_expected_output=has_expected_output,
            record_failure_outcome=record_failure_outcome,
            revert_recent_win=False,
        )
        with self._q_lock:
            self.drift_queue.append(
                DriftEvent(
                    skill_name=skill_name,
                    day=day,
                    reason=reason,
                    input_args=copy.deepcopy(input_args),
                    input_kwargs=copy.deepcopy(input_kwargs or {}),
                    healed_wake_code=healed_wake_code,
                    expected_output=copy.deepcopy(expected_output) if has_expected_output else None,
                    has_expected_output=has_expected_output,
                    event_id=ev_id,
                )
            )
        return ev_id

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
        """Quarantine a skill on downstream/semantic drift and persist a DriftEvent."""
        skill = self.store.get(skill_name)
        if skill is None:
            raise ValueError(f"Skill `{skill_name}` not found")

        is_repo = bool(skill.is_repo)
        if fixed_code is not None:
            extra = {"ast", "typing", "synthesized_repo_skills"} if is_repo else None
            ok_gate, gate_msg = HardenedASTGate.check(fixed_code, extra_allowed_imports=extra)
            if not ok_gate:
                raise ValueError(f"Unsafe fixed_code rejected by HardenedASTGate: {gate_msg}")

        eff_day = self.store.get_current_day(default=1) if day is None else int(day)
        eff_has_exp = bool(has_expected_output or (expected_output is not None))
        update_unfixed = bool(fixed_code is not None and eff_has_exp)

        ev_id, _, _ = self.store.quarantine_skill_atomic(
            skill_name=skill_name,
            day=eff_day,
            reason=reason,
            input_args=[copy.deepcopy(sample_input)],
            input_kwargs=copy.deepcopy(input_kwargs or {}),
            healed_wake_code=fixed_code,
            expected_output=copy.deepcopy(expected_output) if eff_has_exp else None,
            has_expected_output=eff_has_exp,
            record_failure_outcome=True,
            revert_recent_win=True,
            update_latest_unfixed=update_unfixed,
        )
        self._sync_from_store()
        return ev_id

    def attach_fallback_fix(self, skill_name: str, fixed_code: str, expected_output: Any) -> bool:
        """Attach the AI's verified fallback fix to the latest DriftEvent for overnight healing."""
        skill = self.store.get(skill_name)
        if skill is None:
            raise ValueError(f"Skill `{skill_name}` not found")
        is_repo = bool(skill.is_repo)
        extra = {"ast", "typing", "synthesized_repo_skills"} if is_repo else None
        ok_gate, gate_msg = HardenedASTGate.check(fixed_code, extra_allowed_imports=extra)
        if not ok_gate:
            raise ValueError(f"Unsafe fixed_code rejected by HardenedASTGate: {gate_msg}")

        attached_unsaved_mem = False
        with self._q_lock:
            for ev in reversed(self.drift_queue):
                if ev.skill_name == skill_name and ev.healed_wake_code is None:
                    ev.healed_wake_code = fixed_code
                    ev.expected_output = copy.deepcopy(expected_output)
                    ev.has_expected_output = True
                    if ev.event_id is None:
                        attached_unsaved_mem = True
                    break
        attached_db = self.store.attach_drift_fix(skill_name, fixed_code, expected_output)
        if attached_db:
            self._sync_from_store()
        return attached_db or attached_unsaved_mem


class SelfHealingSleep:
    """
    Overnight Sleep Consolidation + Self-Healing Engine:
      1. Heals quarantined skills using fallback fixes verified against BOTH new
         drift evidence AND non-conflicting prior Replayable Evidence (0 regressions!).
      2. Re-fuses and re-verifies dependent composite skills whenever constituent
         dependencies upgrade (`v1 -> v2`), resolving cascaded quarantines cleanly.
      3. Preserves accumulated usage/token/latency telemetry across version upgrades.
      4. Prunes stale unused tools (dependency-safe) and persists `MorningDiff`.
    """

    def __init__(self, store: SkillStore, guard: DriftGuard, synthesizer: LLMSkillSynthesizer):
        self.store = store
        self.guard = guard
        self.synthesizer = synthesizer

    def run_sleep(
        self,
        day: Optional[int] = None,
        expiry_days: int = 3,
        min_uses: int = 2,
        skip_prune: bool = False,
        owner_id: Optional[str] = None,
        claimed_events: Optional[List[DriftEventRecord]] = None,
    ) -> MorningDiff:
        resolved_day = self.store.get_current_day(default=1) if day is None else max(1, int(day))
        if day is not None:
            self.store.set_current_day(resolved_day)
        diff = MorningDiff(day=resolved_day)
        quarantined_names = [s.name for s in self.store.list_skills(status="quarantined")]
        diff.quarantined = list(quarantined_names)

        using_claims = (owner_id is not None) or (claimed_events is not None)
        if claimed_events is not None:
            raw_db_events = list(claimed_events)
        elif owner_id is not None:
            raw_db_events = self.store.claim_drift_events(owner_id)
        else:
            raw_db_events = self.store.list_drift_events(status="pending")

        claimed_ids: Set[int] = {
            r.event_id for r in raw_db_events if using_claims and r.event_id is not None
        }
        resolved_ids: Set[int] = set()

        def _mark_terminal(eid: Optional[int], status: str):
            if eid is not None:
                self.store.resolve_drift_event(eid, status=status)
                resolved_ids.add(eid)

        def _release_eid(eid: Optional[int]):
            if eid is not None and eid in claimed_ids and eid not in resolved_ids:
                self.store.release_drift_event_claim(eid, owner_id=owner_id)
                claimed_ids.discard(eid)

        try:
            db_events = [
                DriftEvent(
                    skill_name=r.skill_name,
                    day=r.day,
                    reason=r.reason,
                    input_args=r.input_args,
                    input_kwargs=r.input_kwargs,
                    healed_wake_code=r.healed_wake_code,
                    expected_output=r.expected_output,
                    has_expected_output=r.has_expected_output,
                    event_id=r.event_id,
                )
                for r in raw_db_events
            ]
            events_to_process: List[DriftEvent] = list(db_events)
            with self.guard._q_lock:
                for ev in self.guard.drift_queue:
                    if ev.event_id is None:
                        events_to_process.append(ev)

            # Process Depth-1 atomic skills before Depth-2+ composites
            def _ev_depth(ev_item: DriftEvent) -> Tuple[int, str]:
                sk = self.store.get(ev_item.skill_name)
                return (sk.depth if sk else 99, ev_item.skill_name)

            events_to_process.sort(key=_ev_depth)

            healed_set: Set[str] = set()
            remaining_queue: List[DriftEvent] = []
            failed_event_ids: Set[int] = set()

            for ev in events_to_process:
                has_exp = ev.has_expected_output or (ev.expected_output is not None)
                if not ev.healed_wake_code or not has_exp:
                    remaining_queue.append(ev)
                    continue

                old_skill = self.store.get(ev.skill_name)
                if old_skill is None:
                    _mark_terminal(ev.event_id, "dropped")
                    continue

                is_repo_skill = bool(old_skill.is_repo)
                if is_repo_skill:
                    heal_code = ev.healed_wake_code
                    heal_sig = old_skill.signature
                    try:
                        htree = ast.parse(heal_code)
                        target_fn = next(
                            (n for n in htree.body if isinstance(n, ast.FunctionDef) and n.name == old_skill.name),
                            None,
                        )
                        if target_fn is None:
                            fdefs = [n for n in htree.body if isinstance(n, ast.FunctionDef)]
                            chosen_fn = next(
                                (n for n in fdefs if n.name in ("fix_repo", "solve")),
                                next(
                                    (n for n in fdefs if n.args.args and n.args.args[0].arg == "files"),
                                    fdefs[0] if len(fdefs) == 1 else None,
                                ),
                            )
                            if chosen_fn is not None:
                                chosen_fn.name = old_skill.name
                                heal_code = ast.unparse(htree)
                                target_fn = chosen_fn
                        if target_fn is not None:
                            arg_names = [a.arg for a in target_fn.args.args]
                            heal_sig = f"{old_skill.name}({', '.join(arg_names)})"
                    except SyntaxError:
                        pass

                    sample_files = ev.input_args[0] if ev.input_args and isinstance(ev.input_args[0], dict) else {}
                    chk = SubprocessSandbox.run_repo(
                        code=heal_code,
                        fn_name=old_skill.name,
                        files=sample_files,
                        kwargs=ev.input_kwargs,
                        timeout_s=self.guard.timeout_s,
                    )
                    if not chk.ok or chk.value != ev.expected_output:
                        if ev.event_id is not None:
                            failed_event_ids.add(ev.event_id)
                            _mark_terminal(ev.event_id, "failed")
                        remaining_queue.append(ev)
                        continue
                    healed_rec = SkillRecord(
                        name=old_skill.name,
                        signature=heal_sig,
                        docstring=old_skill.docstring,
                        source_code=heal_code,
                        input_schema_keys=list(old_skill.input_schema_keys),
                        evidence=list(old_skill.evidence),
                        output_contract=list(old_skill.output_contract),
                        version=old_skill.version,
                        status="quarantined",
                        created_day=old_skill.created_day,
                        last_used_day=max(old_skill.last_used_day, resolved_day),
                        is_repo=True,
                    )
                else:
                    sample_in = ev.input_args[0] if ev.input_args else []
                    healed_rec, _ = self.synthesizer.synthesize(
                        task_description=old_skill.docstring,
                        wake_code=ev.healed_wake_code,
                        sample_input=sample_in,
                        golden_output=ev.expected_output,
                        skill_name=old_skill.name,
                        day=resolved_day,
                        persist=False,
                        input_kwargs=ev.input_kwargs,
                        output_contract=old_skill.output_contract,
                    )
                    if healed_rec is None:
                        if ev.event_id is not None:
                            failed_event_ids.add(ev.event_id)
                            _mark_terminal(ev.event_id, "failed")
                        remaining_queue.append(ev)
                        continue

                old_defaults = _extract_ast_defaults(old_skill.source_code, old_skill.name)
                new_defaults = _extract_ast_defaults(healed_rec.source_code, healed_rec.name)

                # Check declarative contract on new drift output too
                if old_skill.output_contract:
                    ok_new_c, _ = evaluate_contract(
                        old_skill.output_contract,
                        ev.expected_output,
                        input_args=tuple(ev.input_args),
                        call_kwargs=ev.input_kwargs,
                        default_kwargs=new_defaults,
                    )
                    if not ok_new_c:
                        self.store.set_status(old_skill.name, "quarantined")
                        self.guard._cascade_quarantine_dependents(
                            old_skill.name, day=resolved_day, reason="drift_heal_contract_failed"
                        )
                        if ev.event_id is not None:
                            failed_event_ids.add(ev.event_id)
                            _mark_terminal(ev.event_id, "failed")
                        remaining_queue.append(ev)
                        continue

                # Regression check: verify healed v(N+1) STILL passes ALL prior Wake evidence cases!
                allowed_new_kw = _allowed_kwarg_names(healed_rec.source_code, healed_rec.name)
                old_default_keys = set(old_defaults.keys())
                new_default_keys = set(new_defaults.keys())
                all_prior_ok = True
                preserved_evidence: List[EvidenceCase] = []
                for prior in old_skill.evidence:
                    full_prior_kw = {**old_defaults, **prior.input_kwargs}
                    replay_kwargs = {k: v for k, v in full_prior_kw.items() if k in allowed_new_kw}
                    if len(old_default_keys) == 1 and len(new_default_keys) == 1:
                        old_k = next(iter(old_default_keys))
                        new_k = next(iter(new_default_keys))
                        if old_k not in allowed_new_kw and new_k not in replay_kwargs and old_k in full_prior_kw:
                            replay_kwargs[new_k] = full_prior_kw[old_k]
                    if is_repo_skill and prior.input_args and isinstance(prior.input_args[0], dict):
                        r = SubprocessSandbox.run_repo(
                            code=healed_rec.source_code,
                            fn_name=healed_rec.name,
                            files=prior.input_args[0],
                            kwargs=replay_kwargs,
                            timeout_s=self.guard.timeout_s,
                        )
                    else:
                        r = SubprocessSandbox.run(
                            code=healed_rec.source_code,
                            fn_name=healed_rec.name,
                            args=tuple(prior.input_args),
                            kwargs=replay_kwargs,
                            timeout_s=self.guard.timeout_s,
                        )
                    if not r.ok or r.value != prior.expected_output:
                        all_prior_ok = False
                        break
                    preserved_evidence.append(
                        EvidenceCase(
                            input_args=prior.input_args,
                            input_kwargs=full_prior_kw,
                            expected_output=prior.expected_output,
                            source=prior.source,
                        )
                    )

                if not all_prior_ok:
                    self.store.set_status(old_skill.name, "quarantined")
                    self.guard._cascade_quarantine_dependents(
                        old_skill.name, day=resolved_day, reason="drift_heal_regression"
                    )
                    if ev.event_id is not None:
                        failed_event_ids.add(ev.event_id)
                        _mark_terminal(ev.event_id, "failed")
                    remaining_queue.append(ev)
                    continue

                # Materialize defaults on new drift_heal evidence so multi-gen v2->v3 heals remain sound
                filtered_ev_kw = {
                    **new_defaults,
                    **{k: v for k, v in ev.input_kwargs.items() if k in allowed_new_kw},
                }

                healed_rec.input_schema_keys = sorted(
                    set(old_skill.input_schema_keys) | set(healed_rec.input_schema_keys)
                )
                healed_rec.output_contract = list(old_skill.output_contract or healed_rec.output_contract)
                healed_rec.evidence = preserved_evidence + [
                    EvidenceCase(
                        input_args=ev.input_args,
                        input_kwargs=filtered_ev_kw,
                        expected_output=ev.expected_output,
                        source="drift_heal",
                    )
                ]
                healed_rec.version = old_skill.version + 1
                healed_rec.status = "active"
                healed_rec.uses = old_skill.uses
                healed_rec.wins = old_skill.wins
                healed_rec.failures = old_skill.failures
                healed_rec.tokens_saved = old_skill.tokens_saved
                healed_rec.ms_saved = old_skill.ms_saved
                healed_rec.created_day = old_skill.created_day
                healed_rec.last_used_day = max(old_skill.last_used_day, resolved_day)
                healed_rec.is_repo = is_repo_skill
                healed_rec.last_win_tokens = 0
                healed_rec.last_win_ms = 0.0
                healed_rec.depth = old_skill.depth
                healed_rec.dependencies = list(old_skill.dependencies)
                expected_dep_versions: Dict[str, int] = {}
                deps_ok = True
                if old_skill.depth >= 2:
                    refreshed_steps = []
                    for sm in old_skill.composite_steps:
                        if isinstance(sm, dict):
                            sc = dict(sm)
                            dname = str(sc.get("skill", ""))
                            dep_r = self.store.get(dname)
                            if dep_r is None or dep_r.status != "active":
                                deps_ok = False
                                break
                            sc["version"] = dep_r.version
                            expected_dep_versions[dname] = dep_r.version
                            refreshed_steps.append(sc)
                    healed_rec.composite_steps = refreshed_steps
                else:
                    healed_rec.composite_steps = []

                if not deps_ok:
                    self.store.set_status(old_skill.name, "quarantined")
                    _release_eid(ev.event_id)
                    remaining_queue.append(ev)
                    continue

                ev_ids_for_promote = [ev.event_id] if ev.event_id is not None else []
                promoted, _ = self.store.promote_healed_skill(
                    healed_rec,
                    expected_version=old_skill.version,
                    expected_dep_versions=expected_dep_versions or None,
                    resolved_event_ids=ev_ids_for_promote,
                    claim_owner=owner_id,
                )
                if not promoted:
                    # Concurrency/CAS conflict: release claim back to pending for next tick
                    _release_eid(ev.event_id)
                    remaining_queue.append(ev)
                    continue

                if ev.event_id is not None:
                    resolved_ids.add(ev.event_id)
                remaining_queue = [
                    r for r in remaining_queue
                    if not (
                        r.skill_name == old_skill.name
                        and (
                            r.event_id is None
                            or (ev.event_id is not None and r.event_id <= ev.event_id)
                        )
                    )
                ]
                healed_set.add(healed_rec.name)
                if healed_rec.name not in diff.healed:
                    diff.healed.append(healed_rec.name)

            # Dependency-Aware Composite Re-Fusion Pass (topological depth ASC: Depth 2 -> Depth 3 -> ...)
            from sleepbrain.composite import CompositeSkillSynthesizer
            comp_synth = CompositeSkillSynthesizer(self.store, timeout_s=self.guard.timeout_s)
            composites = sorted(
                [s for s in self.store.list_skills(status=None) if s.depth >= 2 and s.status != "pruned" and s.composite_steps],
                key=lambda s: (s.depth, s.name),
            )
            for comp in composites:
                if comp.name in healed_set:
                    continue
                if any(not isinstance(sm, dict) for sm in comp.composite_steps):
                    self.store.set_status(comp.name, "quarantined")
                    self.guard._cascade_quarantine_dependents(comp.name, day=resolved_day, reason="corrupted_composite_steps")
                    continue
                dep_records: List[SkillRecord] = []
                all_deps_active = True
                dep_changed = False
                for st_meta in comp.composite_steps:
                    dname = st_meta.get("skill", "")
                    drec = self.store.get(dname)
                    if drec is None or drec.status != "active":
                        all_deps_active = False
                        break
                    dep_records.append(drec)
                    if dname in healed_set or drec.version != st_meta.get("version"):
                        dep_changed = True
                if not all_deps_active or not dep_changed:
                    continue

                comp_pending = [
                    ev for ev in remaining_queue
                    if ev.skill_name == comp.name and ev.event_id not in failed_event_ids
                ]
                extra_ev: List[EvidenceCase] = []
                probe_events: List[DriftEvent] = []
                for ev in comp_pending:
                    if ev.has_expected_output or ev.expected_output is not None:
                        extra_ev.append(
                            EvidenceCase(
                                input_args=ev.input_args,
                                input_kwargs=ev.input_kwargs,
                                expected_output=ev.expected_output,
                                source="drift_heal",
                            )
                        )
                    else:
                        probe_events.append(ev)

                healed_comp, _ = comp_synth.refuse_from_dependencies(
                    comp,
                    day=resolved_day,
                    extra_evidence=extra_ev,
                )
                if healed_comp is None:
                    self.store.set_status(comp.name, "quarantined")
                    self.guard._cascade_quarantine_dependents(comp.name, day=resolved_day, reason="parent_composite_refusion_failed")
                    continue

                # Also verify any runtime/contract failure inputs that lacked explicit golden_output
                probes_ok = True
                comp_defaults = _extract_ast_defaults(healed_comp.source_code, healed_comp.name)
                allowed_comp_kw = _allowed_kwarg_names(healed_comp.source_code, healed_comp.name)
                for pev in probe_events:
                    p_kw = {k: v for k, v in (pev.input_kwargs or {}).items() if k in allowed_comp_kw}
                    if healed_comp.is_repo and pev.input_args and isinstance(pev.input_args[0], dict):
                        pr = SubprocessSandbox.run_repo(
                            code=healed_comp.source_code,
                            fn_name=healed_comp.name,
                            files=pev.input_args[0],
                            kwargs=p_kw,
                            timeout_s=self.guard.timeout_s,
                        )
                    else:
                        pr = SubprocessSandbox.run(
                            code=healed_comp.source_code,
                            fn_name=healed_comp.name,
                            args=tuple(pev.input_args),
                            kwargs=p_kw,
                            timeout_s=self.guard.timeout_s,
                        )
                    if not pr.ok:
                        probes_ok = False
                        break
                    if healed_comp.output_contract:
                        ok_pc, _ = evaluate_contract(
                            healed_comp.output_contract,
                            pr.value,
                            input_args=tuple(pev.input_args),
                            call_kwargs=p_kw,
                            default_kwargs=comp_defaults,
                        )
                        if not ok_pc:
                            probes_ok = False
                            break

                if not probes_ok:
                    self.store.set_status(comp.name, "quarantined")
                    self.guard._cascade_quarantine_dependents(comp.name, day=resolved_day, reason="parent_composite_probe_failed")
                    continue

                comp_dep_versions = {
                    str(sm["skill"]): int(sm["version"])
                    for sm in healed_comp.composite_steps
                    if isinstance(sm, dict) and sm.get("skill") and sm.get("version") is not None
                }
                comp_ev_ids = [ev.event_id for ev in comp_pending if ev.event_id is not None]
                promoted_c, _ = self.store.promote_healed_skill(
                    healed_comp,
                    expected_version=comp.version,
                    expected_dep_versions=comp_dep_versions,
                    resolved_event_ids=comp_ev_ids,
                    claim_owner=owner_id,
                )
                if not promoted_c:
                    for eid in comp_ev_ids:
                        _release_eid(eid)
                    continue

                for eid in comp_ev_ids:
                    resolved_ids.add(eid)
                remaining_queue = [
                    r for r in remaining_queue
                    if not (r.skill_name == comp.name and r.event_id not in failed_event_ids)
                ]
                healed_set.add(healed_comp.name)
                if healed_comp.name not in diff.healed:
                    diff.healed.append(healed_comp.name)

            with self.guard._q_lock:
                live_ids = {id(x) for x in events_to_process}
                extra_unsaved = [
                    ev for ev in self.guard.drift_queue
                    if ev.event_id is None and id(ev) not in live_ids
                ]
                rem_ids = {r.event_id for r in remaining_queue if r.event_id is not None}
                merged_q = list(remaining_queue) + extra_unsaved
                for r in self.store.list_drift_events(status="pending"):
                    if (
                        r.event_id not in rem_ids
                        and r.event_id not in resolved_ids
                        and r.event_id not in claimed_ids
                    ):
                        merged_q.append(
                            DriftEvent(
                                skill_name=r.skill_name,
                                day=r.day,
                                reason=r.reason,
                                input_args=r.input_args,
                                input_kwargs=r.input_kwargs,
                                healed_wake_code=r.healed_wake_code,
                                expected_output=r.expected_output,
                                has_expected_output=r.has_expected_output,
                                event_id=r.event_id,
                            )
                        )
                self.guard.drift_queue = merged_q
        finally:
            if using_claims:
                for eid in sorted(claimed_ids - resolved_ids):
                    self.store.release_drift_event_claim(eid, owner_id=owner_id)

        if not skip_prune:
            diff.pruned = self.store.prune_stale(current_day=resolved_day, expiry_days=expiry_days, min_uses=min_uses)
            active = self.store.list_skills(status="active")
            all_skills = self.store.list_skills(status=None)
            diff.active_skills = len(active)
            diff.total_tokens_saved = sum(s.tokens_saved for s in all_skills)
            diff.total_ms_saved = round(sum(s.ms_saved for s in all_skills), 1)
            self.store.save_morning_diff(resolved_day, diff.to_dict())
        return diff
