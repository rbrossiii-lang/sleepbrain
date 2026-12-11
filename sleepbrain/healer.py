"""
SleepBrain v1.0 (Day 2): Wake-Time DriftGuard + Overnight SelfHealingSleep + MorningDiff.

Directly closes the Execution-Shift / Environment-Drift gap (SkillShift-Bench):
  - Text-memory dreaming silently hallucinates stale notes when schemas/APIs mutate.
  - Frozen compiled skill libraries crash permanently.
  - SleepBrain's `DriftGuard` detects runtime or contract failures -> immediately
    quarantines the stale skill -> safely falls back -> and `SelfHealingSleep`
    re-compiles & regression-verifies the healed tool overnight, emitting a clean
    plain-English `MorningDiff`!
"""

from dataclasses import asdict, dataclass, field
import copy
from typing import Any, Callable, Dict, List, Optional, Tuple

from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.sandbox import SubprocessSandbox
from sleepbrain.skill_store import EvidenceCase, SkillRecord, SkillStore


@dataclass
class DriftEvent:
    skill_name: str
    day: int
    reason: str
    input_args: List[Any]
    input_kwargs: Dict[str, Any]
    healed_wake_code: Optional[str] = None
    expected_output: Any = None


@dataclass
class MorningDiff:
    day: int
    compiled: List[str] = field(default_factory=list)
    healed: List[str] = field(default_factory=list)
    quarantined: List[str] = field(default_factory=list)
    pruned: List[str] = field(default_factory=list)
    active_skills: int = 0
    total_tokens_saved: int = 0
    total_ms_saved: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def plain_english(self) -> str:
        return (
            f"Morning Diff (Day {self.day}): "
            f"{len(self.compiled)} new tools compiled, "
            f"{len(self.healed)} drifted tools self-healed, "
            f"{len(self.quarantined)} quarantined, "
            f"{len(self.pruned)} stale tools pruned "
            f"({self.active_skills} active tools, ~{self.total_tokens_saved} tokens saved)."
        )


class DriftGuard:
    """
    Executes compiled skills inside `SubprocessSandbox` with automatic Drift Detection.
    If a skill crashes or violates its contract/validator under Execution Shift,
    it is immediately quarantined and a DriftEvent is queued for overnight Self-Healing.
    """

    def __init__(self, store: SkillStore, timeout_s: float = 3.0):
        self.store = store
        self.timeout_s = timeout_s
        self.drift_queue: List[DriftEvent] = []

    def call_skill(
        self,
        name: str,
        args: Tuple[Any, ...] = (),
        kwargs: Optional[Dict[str, Any]] = None,
        contract_fn: Optional[Callable[[Any], bool]] = None,
        day: int = 1,
        est_tokens_saved: int = 350,
        est_llm_ms: float = 8000.0,
    ) -> Tuple[bool, Any, str]:
        skill = self.store.get(name)
        if skill is None:
            return False, None, f"Skill `{name}` not found"
        if skill.status != "active":
            return False, None, f"Skill `{name}` is {skill.status} (fallback to AI)"

        if skill.signature.startswith(f"{skill.name}(files") and args and isinstance(args[0], dict):
            res = SubprocessSandbox.run_repo(
                code=skill.source_code,
                fn_name=skill.name,
                files=args[0],
                kwargs=kwargs or {},
                timeout_s=self.timeout_s,
            )
        else:
            res = SubprocessSandbox.run(
                code=skill.source_code,
                fn_name=skill.name,
                args=args,
                kwargs=kwargs or {},
                timeout_s=self.timeout_s,
            )

        drift_reason = None
        if not res.ok:
            drift_reason = f"Runtime failure under Execution Shift: {res.error}"
        elif contract_fn is not None:
            try:
                if not contract_fn(res.value):
                    drift_reason = "Postcondition contract violated under Execution Shift"
            except Exception as e:
                drift_reason = f"Contract validator raised {type(e).__name__}: {e}"

        if drift_reason:
            self.store.set_status(name, "quarantined")
            self.store.record_outcome(name, won=False, day=day)
            self.drift_queue.append(
                DriftEvent(
                    skill_name=name,
                    day=day,
                    reason=drift_reason,
                    input_args=copy.deepcopy(list(args)),
                    input_kwargs=copy.deepcopy(kwargs or {}),
                )
            )
            return False, None, f"QUARANTINED `{name}`: {drift_reason}"

        ms_saved = max(0.0, est_llm_ms - res.elapsed_ms)
        self.store.record_outcome(
            name,
            won=True,
            day=day,
            tokens_saved=est_tokens_saved,
            ms_saved=ms_saved,
        )
        return True, res.value, "ok"

    def attach_fallback_fix(self, skill_name: str, fixed_code: str, expected_output: Any):
        """Attach the AI's verified fallback fix to the latest DriftEvent for overnight healing."""
        for ev in reversed(self.drift_queue):
            if ev.skill_name == skill_name and ev.healed_wake_code is None:
                ev.healed_wake_code = fixed_code
                ev.expected_output = copy.deepcopy(expected_output)
                return


class SelfHealingSleep:
    """
    Overnight Sleep Consolidation + Self-Healing Engine:
      1. Heals quarantined skills using fallback fixes verified against BOTH new
         drift evidence AND non-conflicting prior Replayable Evidence (0 regressions!).
      2. Prunes stale unused tools.
      3. Emits a concise `MorningDiff` report.
    """

    def __init__(self, store: SkillStore, guard: DriftGuard, synthesizer: LLMSkillSynthesizer):
        self.store = store
        self.guard = guard
        self.synthesizer = synthesizer

    def run_sleep(self, day: int, expiry_days: int = 3, min_uses: int = 2) -> MorningDiff:
        diff = MorningDiff(day=day)
        quarantined_names = [s.name for s in self.store.list_skills(status="quarantined")]
        diff.quarantined = list(quarantined_names)

        remaining_queue: List[DriftEvent] = []
        for ev in self.guard.drift_queue:
            if not ev.healed_wake_code or ev.expected_output is None:
                remaining_queue.append(ev)
                continue

            old_skill = self.store.get(ev.skill_name)
            if old_skill is None:
                continue

            # Re-synthesize candidate v2 WITHOUT persisting until regression passes!
            is_repo_skill = old_skill.signature.startswith(f"{old_skill.name}(files")
            if is_repo_skill and f"def {old_skill.name}(files" in ev.healed_wake_code:
                sample_files = ev.input_args[0] if ev.input_args and isinstance(ev.input_args[0], dict) else {}
                chk = SubprocessSandbox.run_repo(
                    code=ev.healed_wake_code,
                    fn_name=old_skill.name,
                    files=sample_files,
                    timeout_s=self.guard.timeout_s,
                )
                if not chk.ok or chk.value != ev.expected_output:
                    remaining_queue.append(ev)
                    continue
                healed_rec = SkillRecord(
                    name=old_skill.name,
                    signature=old_skill.signature,
                    docstring=old_skill.docstring,
                    source_code=ev.healed_wake_code,
                    input_schema_keys=old_skill.input_schema_keys,
                    evidence=list(old_skill.evidence),
                    version=old_skill.version,
                    status="quarantined",
                    created_day=old_skill.created_day,
                    last_used_day=day,
                )
            else:
                sample_in = ev.input_args[0] if ev.input_args and isinstance(ev.input_args[0], list) else []
                healed_rec, status = self.synthesizer.synthesize(
                    task_description=old_skill.docstring,
                    wake_code=ev.healed_wake_code,
                    sample_input=sample_in,
                    golden_output=ev.expected_output,
                    skill_name=old_skill.name,
                    day=day,
                    persist=False,
                )
                if healed_rec is None:
                    remaining_queue.append(ev)
                    continue

            # Extract old & new default kwargs via AST so cross-schema Day-1 replay binds old field names cleanly!
            def _default_kwargs(src: str, fname: str) -> Dict[str, Any]:
                import ast as _ast
                try:
                    tree = _ast.parse(src)
                    for node in tree.body:
                        if isinstance(node, _ast.FunctionDef) and node.name == fname:
                            args_list = node.args.args
                            defs = node.args.defaults
                            offset = len(args_list) - len(defs)
                            out = {}
                            for a, d in zip(args_list[offset:], defs):
                                if isinstance(d, _ast.Constant):
                                    out[a.arg] = d.value
                            return out
                except Exception:
                    pass
                return {}

            old_defaults = _default_kwargs(old_skill.source_code, old_skill.name)
            new_defaults = _default_kwargs(healed_rec.source_code, healed_rec.name)

            # Regression check: verify healed v2 STILL passes ALL prior Wake evidence cases!
            all_prior_ok = True
            for prior in old_skill.evidence:
                replay_kwargs = dict(prior.input_kwargs)
                for k, v in old_defaults.items():
                    if k in new_defaults and k not in replay_kwargs and new_defaults[k] != v:
                        replay_kwargs[k] = v
                if is_repo_skill and prior.input_args and isinstance(prior.input_args[0], dict):
                    r = SubprocessSandbox.run_repo(
                        code=healed_rec.source_code,
                        fn_name=healed_rec.name,
                        files=prior.input_args[0],
                        kwargs=replay_kwargs,
                    )
                else:
                    r = SubprocessSandbox.run(
                        code=healed_rec.source_code,
                        fn_name=healed_rec.name,
                        args=tuple(prior.input_args),
                        kwargs=replay_kwargs,
                    )
                if not r.ok or r.value != prior.expected_output:
                    all_prior_ok = False
                    break

            if not all_prior_ok:
                # Keep quarantined rather than promoting a regression!
                self.store.set_status(old_skill.name, "quarantined")
                remaining_queue.append(ev)
                continue

            # Merge old + new evidence and re-promote as active healed v2!
            healed_rec.input_schema_keys = sorted(
                set(old_skill.input_schema_keys) | set(healed_rec.input_schema_keys)
            )
            healed_rec.evidence = old_skill.evidence + [
                EvidenceCase(
                    input_args=ev.input_args,
                    input_kwargs=ev.input_kwargs,
                    expected_output=ev.expected_output,
                    source="drift_heal",
                )
            ]
            healed_rec.version = old_skill.version + 1
            healed_rec.status = "active"
            self.store.upsert(healed_rec)
            diff.healed.append(healed_rec.name)

        self.guard.drift_queue = remaining_queue
        diff.pruned = self.store.prune_stale(current_day=day, expiry_days=expiry_days, min_uses=min_uses)

        active = self.store.list_skills(status="active")
        diff.active_skills = len(active)
        diff.total_tokens_saved = sum(s.tokens_saved for s in active)
        diff.total_ms_saved = round(sum(s.ms_saved for s in active), 1)
        return diff
