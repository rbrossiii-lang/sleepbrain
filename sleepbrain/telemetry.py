"""
SleepBrain v1.0.0 (Day 4): Real Local Telemetry & Tracked Qwen Adapter.

Zero external dependencies beyond stdlib (and optional `llama_cpp` when running live).
Enforces Measured Local Metrics First:
  - Exact prompt_tokens & completion_tokens directly from `llama_cpp` `out["usage"]`
  - Exact wall-clock elapsed_ms via `time.perf_counter()`
  - Real `measured_local_cost_usd = 0.0`
  - Explicitly badged `modeled_cloud_api_table()` showing projected API equivalents
    with transparent $/1M token pricing assumptions.
"""

from dataclasses import asdict, dataclass, field
import time
from typing import Any, Dict, List, Optional, Tuple


CLOUD_PRICING_PER_1M_USD: Dict[str, Dict[str, float]] = {
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "claude-3.5-sonnet": {"input": 3.00, "output": 15.00},
}


class TrackedLocalQwenAdapter:
    """Fast, token-tracked local Qwen2.5-1.5B adapter (zero cloud API keys)."""

    def __init__(
        self,
        model_path: str = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        n_ctx: int = 1024,
        n_threads: int = 2,
        max_tokens: int = 160,
        temperature: float = 0.0,
    ):
        from llama_cpp import Llama
        self.model_path = model_path
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.llm = Llama(
            model_path=model_path,
            n_ctx=n_ctx,
            n_threads=n_threads,
            verbose=False,
        )

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        max_tokens: Optional[int] = None,
    ) -> Tuple[str, int, int, float]:
        """Return (text, prompt_tokens, completion_tokens, elapsed_ms)."""
        sys_msg = system_prompt or (
            "You are a concise Python engineer. Return ONLY a single valid Python "
            "function `def solve(rows):` inside a ```python``` block. "
            "Do not import os/sys/subprocess. Keep code short and clean."
        )
        t0 = time.perf_counter()
        out = self.llm.create_chat_completion(
            messages=[
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt},
            ],
            max_tokens=max_tokens or self.max_tokens,
            temperature=self.temperature,
            stop=["\n```\n", "\n\n# "],
        )
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        text = out["choices"][0]["message"]["content"].strip()
        usage = out.get("usage") or {}
        prompt_toks = int(usage.get("prompt_tokens", 0))
        comp_toks = int(usage.get("completion_tokens", 0))
        return text, prompt_toks, comp_toks, elapsed_ms


@dataclass
class CallRecord:
    epoch: str
    baseline: str
    task_id: str
    kind: str  # llm_wake | llm_sleep | skill_hit | drift_quarantine | drift_fallback | sleep_heal
    prompt_tokens: int = 0
    completion_tokens: int = 0
    elapsed_ms: float = 0.0
    passed: bool = False
    skill_name: Optional[str] = None


@dataclass
class EpochSummary:
    epoch: str
    tasks_total: int
    tasks_passed: int
    pass_rate_pct: float
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    total_ms: float
    avg_ms_per_task: float
    skill_hits: int
    drift_quarantines: int
    drift_heals: int
    tasks: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class CompoundingMetrics:
    """Aggregates measured local telemetry across baselines and epochs."""

    def __init__(self):
        self.calls: List[CallRecord] = []
        self.task_results: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    def record_call(self, rec: CallRecord):
        self.calls.append(rec)

    def record_task(self, baseline: str, epoch: str, task_info: Dict[str, Any]):
        self.task_results.setdefault((baseline, epoch), []).append(task_info)

    def summarize_epoch(self, baseline: str, epoch: str) -> EpochSummary:
        tasks = self.task_results.get((baseline, epoch), [])
        rel_calls = [c for c in self.calls if c.baseline == baseline and c.epoch == epoch]
        llm_kinds = {"llm_wake", "llm_sleep", "drift_fallback"}
        llm_calls = sum(1 for c in rel_calls if c.kind in llm_kinds)
        prompt_t = sum(c.prompt_tokens for c in rel_calls)
        comp_t = sum(c.completion_tokens for c in rel_calls)
        total_ms = round(sum(c.elapsed_ms for c in rel_calls), 2)
        total_tasks = len(tasks)
        passed = sum(1 for t in tasks if t.get("passed"))
        return EpochSummary(
            epoch=epoch,
            tasks_total=total_tasks,
            tasks_passed=passed,
            pass_rate_pct=round(passed / total_tasks * 100.0, 1) if total_tasks else 0.0,
            llm_calls=llm_calls,
            prompt_tokens=prompt_t,
            completion_tokens=comp_t,
            total_tokens=prompt_t + comp_t,
            total_ms=total_ms,
            avg_ms_per_task=round(total_ms / total_tasks, 1) if total_tasks else 0.0,
            skill_hits=sum(1 for c in rel_calls if c.kind == "skill_hit"),
            drift_quarantines=sum(1 for c in rel_calls if c.kind == "drift_quarantine"),
            drift_heals=sum(1 for c in rel_calls if c.kind == "sleep_heal"),
            tasks=tasks,
        )

    def summarize_baseline(self, baseline: str, epoch_order: List[str]) -> Dict[str, Any]:
        epochs_map: Dict[str, Dict[str, Any]] = {}
        tot_tasks = tot_passed = tot_llm = tot_p = tot_c = tot_hits = tot_q = tot_h = 0
        tot_ms = 0.0
        for ep in epoch_order:
            es = self.summarize_epoch(baseline, ep)
            epochs_map[ep] = es.to_dict()
            tot_tasks += es.tasks_total
            tot_passed += es.tasks_passed
            tot_llm += es.llm_calls
            tot_p += es.prompt_tokens
            tot_c += es.completion_tokens
            tot_ms += es.total_ms
            tot_hits += es.skill_hits
            tot_q += es.drift_quarantines
            tot_h += es.drift_heals
        return {
            "epochs": epochs_map,
            "totals": {
                "tasks_total": tot_tasks,
                "tasks_passed": tot_passed,
                "pass_rate_pct": round(tot_passed / tot_tasks * 100.0, 1) if tot_tasks else 0.0,
                "llm_calls": tot_llm,
                "prompt_tokens": tot_p,
                "completion_tokens": tot_c,
                "total_tokens": tot_p + tot_c,
                "total_ms": round(tot_ms, 1),
                "avg_ms_per_task": round(tot_ms / tot_tasks, 1) if tot_tasks else 0.0,
                "skill_hits": tot_hits,
                "drift_quarantines": tot_q,
                "drift_heals": tot_h,
                "measured_local_cost_usd": 0.0,
            },
        }

    @staticmethod
    def compute_vs_raw(baseline_summary: Dict[str, Any], raw_summary: Dict[str, Any]) -> Dict[str, Any]:
        b_tot = baseline_summary["totals"]
        r_tot = raw_summary["totals"]
        tok_red = (
            round((1.0 - b_tot["total_tokens"] / r_tot["total_tokens"]) * 100.0, 1)
            if r_tot["total_tokens"] > 0
            else 0.0
        )
        call_red = (
            round((1.0 - b_tot["llm_calls"] / r_tot["llm_calls"]) * 100.0, 1)
            if r_tot["llm_calls"] > 0
            else 0.0
        )
        speedup = (
            round(r_tot["total_ms"] / b_tot["total_ms"], 2)
            if b_tot["total_ms"] > 0
            else 1.0
        )
        return {
            "pass_rate_delta_pp": round(b_tot["pass_rate_pct"] - r_tot["pass_rate_pct"], 1),
            "token_reduction_pct": tok_red,
            "llm_call_reduction_pct": call_red,
            "latency_speedup_x": speedup,
        }

    @staticmethod
    def modeled_cloud_api_table(baselines_summary: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """Explicitly labeled modeled cloud-API equivalent projection from measured local tokens."""
        models_out: Dict[str, Dict[str, Any]] = {}
        for model_name, rates in CLOUD_PRICING_PER_1M_USD.items():
            per_baseline = {}
            for bname, bsum in baselines_summary.items():
                tot = bsum["totals"]
                measured_usd = (
                    (tot["prompt_tokens"] / 1_000_000.0) * rates["input"]
                    + (tot["completion_tokens"] / 1_000_000.0) * rates["output"]
                )
                # Steady-state projection per 1,000 repeat tasks based on Epoch 2 / Day 2 avg tokens
                epochs_dict = bsum["epochs"]
                ep_keys = list(epochs_dict.keys())
                ep2 = epochs_dict.get("epoch2") or epochs_dict.get("day2") or (epochs_dict[ep_keys[1]] if len(ep_keys) > 1 else {})
                ep2_n = max(1, ep2.get("tasks_total", 1))
                ep2_in_per_task = ep2.get("prompt_tokens", 0) / ep2_n
                ep2_out_per_task = ep2.get("completion_tokens", 0) / ep2_n
                steady_1k_usd = (
                    (ep2_in_per_task * 1000.0 / 1_000_000.0) * rates["input"]
                    + (ep2_out_per_task * 1000.0 / 1_000_000.0) * rates["output"]
                )
                per_baseline[bname] = {
                    "run_equivalent_usd": round(measured_usd, 6),
                    "steady_state_1k_tasks_usd": round(steady_1k_usd, 4),
                }
            models_out[model_name] = per_baseline

        return {
            "disclaimer": (
                "MODELED PROJECTION ONLY — benchmark ran 100% locally on "
                "Qwen2.5-1.5B-Instruct-Q4_K_M ($0.00 actual spend). Projected USD "
                "applies public list rates to exact measured local prompt/completion tokens."
            ),
            "assumptions_per_1m_usd": CLOUD_PRICING_PER_1M_USD,
            "models": models_out,
        }
