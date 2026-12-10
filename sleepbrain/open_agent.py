"""
SleepBrain v9: Live-LLM Open-Ended Python Code Agent.

Tests a REAL local open-source LLM (`Qwen2.5-1.5B-Instruct-Q4_K_M`) writing
Python code from scratch under a strict 2-attempt budget across 3 conditions:
  - Raw AI        : writes raw Python from scratch on every task
  - English Notes : gets written English tips from Day 1, still writes raw Python
  - SleepBrain v9 : imports and composes its own Sleep-synthesized Python skills!
"""

import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from sleepbrain.open_benchmark import OpenTask
from sleepbrain.synthesizer import OpenSkillLibrary, SafeSandboxRunner, SkillRouter


def extract_python_code(reply: str) -> str:
    """Extract Python code block (or raw def solve block) from an LLM reply."""
    m = re.search(r"```(?:python)?\s*\n(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    idx = reply.find("def solve(")
    if idx != -1:
        return reply[idx:].strip()
    return reply.strip()


class LocalCodeLLMAdapter:
    """Real local Qwen2.5-1.5B code-generation adapter (zero cloud API keys)."""

    def __init__(self, model_path: str, n_ctx: int = 2048, n_threads: int = 2):
        from llama_cpp import Llama
        self.llm = Llama(
            model_path=model_path,
            n_ctx=n_ctx,
            n_threads=n_threads,
            verbose=False,
        )

    def __call__(self, prompt: str) -> str:
        out = self.llm.create_chat_completion(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a concise Python engineer. Return ONLY a single valid Python "
                        "function `def solve(rows):` inside a ```python``` block. "
                        "If pre-loaded helper functions are listed, CALL THEM directly instead of "
                        "rewriting the logic from scratch! Do not import os/sys/subprocess."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=200,
            temperature=0.05,
        )
        return out["choices"][0]["message"]["content"].strip()


class OpenCodeAgent:
    """Runs an LLM code-writing policy against OpenTasks inside SafeSandboxRunner."""

    def __init__(
        self,
        llm_fn: Callable[[str], str],
        library: Optional[OpenSkillLibrary] = None,
        english_notes: str = "",
        max_attempts: int = 2,
        use_router: bool = True,
    ):
        self.llm_fn = llm_fn
        self.library = library
        self.english_notes = english_notes
        self.max_attempts = max_attempts
        self.use_router = use_router

    def _build_prompt(self, task: OpenTask, last_error: str = "", routed_names: Optional[List[str]] = None) -> str:
        parts = [
            f"Task: {task.name}",
            f"Goal: {task.description}",
            f"Sample input:    {json.dumps(task.input_data[:2])}",
            f"Expected output: {json.dumps(task.expected_data[:2])}",
        ]
        if self.english_notes:
            parts.append(f"\nEnglish Notes:\n{self.english_notes}")
        if self.library and self.library.order:
            if self.use_router:
                skills = SkillRouter.route(self.library, task)
            else:
                skills = [self.library.skills[n] for n in self.library.order]
            menu = "\n".join(f"- {s.signature}: {s.docstring}" for s in skills)
            template_lines = "\n".join(f"    rows = {s.name}(rows, ...)" for s in skills)
            parts.append(
                "\nPre-loaded verified Python helper functions for THIS task "
                "(ALREADY DEFINED — DO NOT redefine them, JUST CALL THEM!):\n"
                + menu
                + "\nFill in the exact field/sep arguments using this exact short pattern:\n"
                + f"```python\ndef solve(rows):\n{template_lines}\n    return rows\n```"
            )
        if last_error:
            nudge = ""
            if routed_names:
                nudge = f"\nIMPORTANT: Call the pre-loaded helpers {routed_names} directly instead of writing regexes by hand!"
            parts.append(f"\nYour previous attempt failed with:\n{last_error}{nudge}\nFix it now.")
        parts.append("\nWrite `def solve(rows):` returning the transformed list of dicts:")
        return "\n".join(parts)

    def solve_task(self, task: OpenTask) -> Dict[str, Any]:
        extra = self.library.runtime_namespace() if self.library else None
        routed = SkillRouter.route(self.library, task) if (self.library and self.use_router) else []
        routed_names = [s.name for s in routed]
        last_error = ""
        last_code = ""

        for attempt in range(1, self.max_attempts + 1):
            prompt = self._build_prompt(
                task,
                last_error=last_error,
                routed_names=routed_names if (attempt > 1 and routed_names) else None,
            )
            raw = self.llm_fn(prompt)
            code = extract_python_code(raw)
            last_code = code

            ok, result, err = SafeSandboxRunner.run_solve_code(code, task.input_data, extra_globals=extra)
            if ok:
                passed, vmsg = task.verify(result)
                if passed:
                    # Credit any synthesized skills called in this winning solution
                    used_skills = []
                    if self.library:
                        for name in self.library.order:
                            if f"{name}(" in code:
                                self.library.skills[name].uses += 1
                                used_skills.append(name)
                    return {
                        "task_id": task.task_id,
                        "tier": task.tier,
                        "name": task.name,
                        "won": True,
                        "attempts": attempt,
                        "code_lines": len([ln for ln in code.splitlines() if ln.strip()]),
                        "used_skills": used_skills,
                        "code": code,
                    }
                last_error = vmsg
            else:
                last_error = err

        return {
            "task_id": task.task_id,
            "tier": task.tier,
            "name": task.name,
            "won": False,
            "attempts": self.max_attempts,
            "code_lines": len([ln for ln in last_code.splitlines() if ln.strip()]),
            "used_skills": [],
            "last_error": last_error,
            "code": last_code,
        }


# =============================================================================
# DAY-1 ONE-OFF WAKE SOLUTIONS (Hardcoded field names — NO preset buttons!)
# SleepBrain's OpenSkillSynthesizer generalizes these into parameterized tools!
# =============================================================================
DAY1_WAKE_SOLUTIONS: Dict[int, str] = {
    1: '''def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        s = re.sub(r"[^0-9.,]", "", str(nr["price"]))
        nr["price"] = round(float(s.replace(".", "").replace(",", ".")), 2)
        out.append(nr)
    return out
''',
    2: '''def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        digits = re.sub(r"\\D", "", str(nr["phone"]))
        if len(digits) == 11 and digits.startswith("1"):
            digits = digits[1:]
        nr["phone"] = f"+1-{digits[:3]}-{digits[3:6]}-{digits[6:]}"
        out.append(nr)
    return out
''',
    3: '''def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        s = str(nr["note"])
        s = re.sub(r"\\b\\d{3}-\\d{2}-\\d{4}\\b", "[SSN]", s)
        s = re.sub(r"\\b\\d{4}-\\d{4}-\\d{4}-\\d{4}\\b", "[CARD]", s)
        nr["note"] = s
        out.append(nr)
    return out
''',
    4: '''def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        cur = nr["rev"]
        prev = nr["prev_rev"]
        nr["growth_pct"] = round((cur - prev) / prev * 100.0, 1) if prev else 0.0
        out.append(nr)
    return out
''',
    5: '''def solve(rows):
    out = []
    for r in rows:
        flat = {}
        for k, v in r.items():
            if isinstance(v, dict):
                for sk, sv in v.items():
                    flat[f"{k}.{sk}"] = sv
            else:
                flat[k] = v
        out.append(flat)
    return out
''',
    6: '''def solve(rows):
    out = []
    for r in rows:
        nr = dict(r)
        s = str(nr["created_at"]).strip()
        if "T" in s:
            s = s.split("T")[0]
        s = s.replace("/", "-")
        m = re.match(r"^(\\d{2})-(\\d{2})-(\\d{4})$", s)
        if m:
            dd, mm, yyyy = m.groups()
            s = f"{yyyy}-{mm}-{dd}"
        nr["created_at"] = s
        out.append(nr)
    return out
''',
}
