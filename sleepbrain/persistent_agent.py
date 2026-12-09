"""
SleepBrain v7.1: Live-LLM Persistent Tool Agent.

Connects a real open-source LLM (e.g., local Qwen2.5-1.5B via llama-cpp-python)
directly to SleepBrain's Verify-First sandbox and auto-compiled Python tools.

Supports apples-to-apples comparison across:
  - Raw Primitives (LLM sees only atomic operations)
  - English Notes (LLM sees atomic operations + written English recipes)
  - SleepBrain v7 (LLM sees atomic operations + Sleep-compiled executable Python tools)
"""

from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import json
import re

from sleepbrain.dreamer import (
    DreamConsolidator,
    PersistentToolLibrary,
    TraceRecord,
    generic_fingerprint,
    run_generic_pipeline,
)


def summarize_table_diff(
    cur_rows: List[Dict[str, Any]],
    target_rows: List[Dict[str, Any]],
) -> str:
    """Create a short, LLM-friendly summary of what still differs between current and target state."""
    if cur_rows and "path" in cur_rows[0] and "content" in cur_rows[0]:
        cur_map = {r["path"]: r["content"] for r in cur_rows}
        tgt_map = {r["path"]: r["content"] for r in target_rows}
        missing_files = [p for p in tgt_map if p not in cur_map]
        changed_files = [p for p in tgt_map if p in cur_map and cur_map[p] != tgt_map[p]]
        missing_lines = []
        for p in changed_files:
            t_lines = [ln.strip() for ln in tgt_map[p].splitlines() if ln.strip()]
            c_lines = set(ln.strip() for ln in cur_map[p].splitlines())
            for ln in t_lines:
                if ln not in c_lines:
                    missing_lines.append(f"{p}: +{ln[:48]}")
                if len(missing_lines) >= 6:
                    break
        return (
            f"Repo files: current={sorted(cur_map.keys())}, target={sorted(tgt_map.keys())}\n"
            f"Missing files: {missing_files} | Files needing edits: {changed_files}\n"
            f"Target lines still needed: {missing_lines}"
        )

    cur_keys = sorted(cur_rows[0].keys()) if cur_rows else []
    tgt_keys = sorted(target_rows[0].keys()) if target_rows else []
    cur_sample = cur_rows[0] if cur_rows else {}
    tgt_sample = target_rows[0] if target_rows else {}
    return (
        f"Current: {len(cur_rows)} rows, cols={cur_keys}, sample={json.dumps(cur_sample)}\n"
        f"Target:  {len(target_rows)} rows, cols={tgt_keys}, sample={json.dumps(tgt_sample)}"
    )


def extract_tool_choice(reply: str, valid_tokens: List[str]) -> Optional[str]:
    """Parse the exact tool token chosen by an LLM reply (preferring longest/exact match)."""
    upper = reply.upper()
    # Sort longest first so TOOL_07 matches before TOOL_0 if ever applicable
    for tok in sorted(valid_tokens, key=len, reverse=True):
        if re.search(rf"\b{re.escape(tok.upper())}\b", upper):
            return tok
    return None


class LocalWorkflowLLMAdapter:
    """Fast, low-token local Qwen2.5 adapter tailored for workflow tool selection."""

    def __init__(self, model_path: str, n_ctx: int = 2048, n_threads: int = 2):
        from llama_cpp import Llama
        self.llm = Llama(
            model_path=model_path,
            n_ctx=n_ctx,
            n_threads=n_threads,
            verbose=False,
        )

    def __call__(self, prompt: str, valid_tokens: List[str]) -> Tuple[str, str]:
        out = self.llm.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a precise data-pipeline agent. "
                        "Pick the SINGLE best next tool from the list to transform Current into Target "
                        "in as few calls as possible. Prefer higher-level TOOL_XX shortcuts when they match! "
                        "Reply with ONLY the exact tool name and nothing else."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=16,
            temperature=0.0,
        )
        raw = out["choices"][0]["message"]["content"].strip()
        choice = extract_tool_choice(raw, valid_tokens)
        return (choice if choice is not None else valid_tokens[0]), raw


class PersistentToolAgent:
    """
    Executes real workflow jobs using an LLM policy + Verify-First sandbox guardrail.
    Automatically records every Wake trace into a DreamConsolidator so Sleep can
    compile, merge, and prune Python tools over time.
    """

    def __init__(
        self,
        library: PersistentToolLibrary,
        llm_fn: Callable[[str, List[str]], Tuple[str, str]],
        max_decisions: int = 5,
        english_notes: str = "",
        dreamer: Optional[DreamConsolidator] = None,
        verify_sandbox: bool = True,
    ):
        self.library = library
        self.llm_fn = llm_fn
        self.max_decisions = max_decisions
        self.english_notes = english_notes
        self.dreamer = dreamer
        self.verify_sandbox = verify_sandbox

    def _build_tool_menu(self, candidate_tokens: List[str]) -> str:
        lines = []
        # Put compiled tools FIRST so the LLM sees the powerful shortcuts right at the top!
        compiled = [t for t in candidate_tokens if t in self.library.tools]
        prims = [t for t in candidate_tokens if t in self.library.primitives]
        for t in sorted(compiled, key=lambda k: len(self.library.tools[k].primitives), reverse=True):
            tool = self.library.tools[t]
            lines.append(f"- {t}: runs [{ ' -> '.join(tool.primitives) }] ({len(tool.primitives)} steps in 1 call)")
        for p in prims:
            lines.append(f"- {p}: 1-step primitive")
        return "\n".join(lines)

    def _preview_candidates(
        self,
        cur_rows: List[Dict[str, Any]],
        target_rows: List[Dict[str, Any]],
        visited: Set[str],
    ) -> Tuple[List[str], Dict[str, List[Dict[str, Any]]]]:
        """
        v8.2 Schema-Safe & Regression-Safe Verify-First Sandbox:
          1. Filters out no-op and already-visited loop tools.
          2. Blocks destructive shortcuts that drop required target keys,
             invent unwanted keys not in target, or over-filter below target count.
          3. Regression check: avoids tools that break fields/files that ALREADY
             match the target when non-regressing alternatives exist.
        """
        cur_fp = generic_fingerprint(cur_rows)
        cur_keys = set(cur_rows[0].keys()) if cur_rows else set()
        tgt_keys = set(target_rows[0].keys()) if target_rows else set()
        tgt_len = len(target_rows)

        # Measure which column values already match target (when row counts align)
        already_matching_cols: Set[str] = set()
        if len(cur_rows) == tgt_len and cur_rows:
            for k in cur_keys & tgt_keys:
                if all(cur_rows[i].get(k) == target_rows[i].get(k) for i in range(tgt_len)):
                    already_matching_cols.add(k)

        all_toks = self.library.all_tokens()
        previews: Dict[str, List[Dict[str, Any]]] = {}
        useful: List[str] = []
        safe: List[str] = []
        non_regressing: List[str] = []

        for tok in all_toks:
            nxt = run_generic_pipeline(cur_rows, self.library.expand(tok), self.library.primitive_funcs)
            fp = generic_fingerprint(nxt)
            previews[tok] = nxt
            if not self.verify_sandbox or (fp != cur_fp and fp not in visited):
                useful.append(tok)
                if not self.verify_sandbox:
                    safe.append(tok)
                    non_regressing.append(tok)
                else:
                    nxt_keys = set(nxt[0].keys()) if nxt else set()
                    dropped_required = (cur_keys & tgt_keys) - nxt_keys
                    invented_unwanted = (nxt_keys - cur_keys) - tgt_keys
                    over_filtered = len(nxt) < tgt_len
                    if not dropped_required and not invented_unwanted and not over_filtered:
                        safe.append(tok)
                        broke_matching = False
                        if already_matching_cols and len(nxt) == tgt_len:
                            for k in already_matching_cols:
                                if any(nxt[i].get(k) != target_rows[i].get(k) for i in range(tgt_len)):
                                    broke_matching = True
                                    break
                        if not broke_matching:
                            non_regressing.append(tok)

        if non_regressing:
            return non_regressing, previews
        if safe:
            return safe, previews
        return (useful if useful else all_toks), previews

    def solve_job(
        self,
        job_id: int,
        job_name: str,
        input_rows: List[Dict[str, Any]],
        target_rows: List[Dict[str, Any]],
        day: int = 1,
    ) -> Dict[str, Any]:
        target_fp = generic_fingerprint(target_rows)
        cur_rows = input_rows
        visited: Set[str] = {generic_fingerprint(cur_rows)}
        chosen_tokens: List[str] = []
        prim_trace: List[str] = []
        raw_replies: List[str] = []
        blocked_noops = 0

        if generic_fingerprint(cur_rows) == target_fp:
            return {
                "job_id": job_id,
                "name": job_name,
                "won": True,
                "llm_calls": 0,
                "primitive_steps": 0,
                "token_path": (),
                "primitive_trace": (),
                "blocked_noops": 0,
                "raw_replies": [],
            }

        won = False
        for step in range(1, self.max_decisions + 1):
            useful_tokens, previews = self._preview_candidates(cur_rows, target_rows, visited)

            # Fast-path verification: if a single tool in the library hits the exact target
            # we STILL ask the LLM to pick, giving it clear visibility of the menu.
            menu = self._build_tool_menu(useful_tokens)
            notes_block = f"\nEnglish Playbook Notes:\n{self.english_notes}\n" if self.english_notes else ""
            prompt = (
                f"Job: {job_name} (Call {step}/{self.max_decisions})\n"
                f"{summarize_table_diff(cur_rows, target_rows)}\n"
                f"{notes_block}\n"
                f"Available tools (pick ONE exact name):\n{menu}\n"
                f"Best next tool:"
            )

            choice, raw = self.llm_fn(prompt, useful_tokens)
            raw_replies.append(raw)

            if choice not in previews:
                choice = useful_tokens[0]

            nxt_rows = previews[choice]
            nxt_fp = generic_fingerprint(nxt_rows)
            if nxt_fp == generic_fingerprint(cur_rows):
                blocked_noops += 1

            chosen_tokens.append(choice)
            prim_trace.extend(self.library.expand(choice))
            cur_rows = nxt_rows
            visited.add(nxt_fp)

            if nxt_fp == target_fp:
                won = True
                break

        res = {
            "job_id": job_id,
            "name": job_name,
            "won": won,
            "llm_calls": len(chosen_tokens),
            "primitive_steps": len(prim_trace),
            "token_path": tuple(chosen_tokens),
            "primitive_trace": tuple(prim_trace),
            "blocked_noops": blocked_noops,
            "raw_replies": raw_replies,
        }

        if self.dreamer is not None:
            self.dreamer.record_trace(
                TraceRecord(
                    day=day,
                    job_id=job_id,
                    job_name=job_name,
                    input_rows=input_rows,
                    target_rows=target_rows,
                    token_path=tuple(chosen_tokens),
                    primitive_trace=tuple(prim_trace),
                    won=won,
                )
            )

        return res
