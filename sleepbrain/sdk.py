"""
SleepBrain v1.0 (Day 3): Drop-In 5-Line Python SDK (`SleepBrainEngine`).

Lets any AI agent (Claude Code, Cursor, LangGraph, CrewAI, or local Qwen 1.5B)
plug into SleepBrain's local SQLite Skill Store, Zero-Template Sleep Compiler,
DriftGuard, and SelfHealingSleep in 5 lines of Python.
"""

from dataclasses import dataclass
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from sleepbrain.healer import DriftGuard, MorningDiff, SelfHealingSleep
from sleepbrain.llm_synthesizer import LLMSkillSynthesizer
from sleepbrain.skill_store import SkillRecord, SkillRetriever, SkillStore


@dataclass
class PendingTrace:
    task_description: str
    wake_code: str
    sample_input: List[Dict[str, Any]]
    golden_output: Any
    skill_name: Optional[str] = None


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
        self.pending_traces: List[PendingTrace] = []
        self.last_diff: Optional[MorningDiff] = None

    def close(self):
        self.store.close()

    def record_trace(
        self,
        task_description: str,
        wake_code: str,
        sample_input: List[Dict[str, Any]],
        golden_output: Any,
        skill_name: Optional[str] = None,
    ):
        """Record a verified Wake solution to be compiled into a reusable Python tool during Sleep."""
        self.pending_traces.append(
            PendingTrace(
                task_description=task_description,
                wake_code=wake_code,
                sample_input=sample_input,
                golden_output=golden_output,
                skill_name=skill_name,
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
        compiled_names: List[str] = []
        for tr in self.pending_traces:
            rec, _ = self.synthesizer.synthesize(
                task_description=tr.task_description,
                wake_code=tr.wake_code,
                sample_input=tr.sample_input,
                golden_output=tr.golden_output,
                skill_name=tr.skill_name,
                day=day,
            )
            if rec is not None:
                compiled_names.append(rec.name)
        self.pending_traces.clear()

        diff = self.healer.run_sleep(day=day, expiry_days=expiry_days, min_uses=min_uses)
        diff.compiled = compiled_names
        diff.active_skills = len(self.store.list_skills(status="active"))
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
        day: int = 1,
        **kwargs: Any,
    ) -> Tuple[bool, Any, str]:
        """Run a compiled skill inside DriftGuard + SubprocessSandbox."""
        return self.guard.call_skill(
            name=name,
            args=(rows,),
            kwargs=kwargs,
            contract_fn=contract_fn,
            day=day,
        )

    def attach_drift_fix(self, skill_name: str, fixed_code: str, expected_output: Any):
        """Attach an AI fallback fix for a quarantined skill so Sleep can self-heal it."""
        self.guard.attach_fallback_fix(skill_name, fixed_code, expected_output)

    def export_tool_schemas(self, fmt: str = "mcp") -> List[Dict[str, Any]]:
        """Export all active compiled skills as OpenAI, Anthropic, or MCP tool schemas."""
        schemas = []
        for sk in self.store.list_skills(status="active"):
            if sk.signature.startswith(f"{sk.name}(files"):
                input_schema = {
                    "type": "object",
                    "properties": {
                        "files": {"type": "object", "description": "Dict mapping relative file paths to source strings."},
                        "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
                    },
                    "required": ["files"],
                }
            else:
                input_schema = {
                    "type": "object",
                    "properties": {
                        "rows": {"type": "array", "description": "List of input row dicts (or a single dict)."},
                        "kwargs": {"type": "object", "description": f"Optional keyword parameters matching `{sk.signature}`."},
                    },
                    "required": ["rows"],
                }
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
