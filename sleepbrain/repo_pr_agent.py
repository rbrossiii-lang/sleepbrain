"""
SleepBrain v10.0: Live-LLM Autonomous Repo PR Agent.

Tests a REAL local open-source LLM (`Qwen2.5-1.5B-Instruct-Q4_K_M`, zero API keys)
fixing real multi-file broken Python repositories verified by REAL `pytest` subprocesses
under a strict 2-attempt CI budget across 3 conditions:
  - Raw AI        : writes `def fix_repo(files):` from scratch
  - English Notes : gets written English Day-1 lessons, still writes patches from scratch
  - SleepBrain v10: imports & composes Sleep-synthesized cross-repo AST skills!
"""

import json
import re
from typing import Any, Callable, Dict, List, Optional

from sleepbrain.repo_pr_benchmark import RepoPRTask
from sleepbrain.repo_synthesizer import (
    OpenRepoSkillLibrary,
    RepoSandboxRunner,
    RepoSkillRouter,
)


def extract_fix_repo_code(reply: str) -> str:
    """Extract `def fix_repo(files):` code block from an LLM reply."""
    matches = re.findall(r"```(?:python)?\s*\n(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    for block in matches:
        if "def fix_repo" in block:
            return block.strip()
    if matches:
        return matches[0].strip()
    idx = reply.find("def fix_repo(")
    if idx != -1:
        return reply[idx:].strip()
    return reply.strip()


class LocalRepoPRLLMAdapter:
    """Real local Qwen2.5-1.5B code-repair adapter for multi-file Python repos."""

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
                        "You are an expert Python engineer fixing failing pytest suites. "
                        "Return ONLY a single Python function `def fix_repo(files):` inside a "
                        "```python``` code block. `files` is a dict mapping relative file paths to "
                        "source strings; return the updated dict. NEVER edit tests/ or pyproject.toml. "
                        "If pre-loaded helper functions are listed, CALL THEM directly!"
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=240,
            temperature=0.05,
        )
        return out["choices"][0]["message"]["content"].strip()


class RepoPRAgent:
    """Runs an LLM repo-patching policy against RepoPRTasks with real `pytest` CI feedback."""

    def __init__(
        self,
        llm_fn: Callable[[str], str],
        library: Optional[OpenRepoSkillLibrary] = None,
        english_notes: str = "",
        max_attempts: int = 2,
        use_router: bool = True,
    ):
        self.llm_fn = llm_fn
        self.library = library
        self.english_notes = english_notes
        self.max_attempts = max_attempts
        self.use_router = use_router

    @staticmethod
    def _format_repo_sources(files: Dict[str, str], source_paths: List[str]) -> str:
        chunks = []
        for p in source_paths:
            if "__init__.py" in p and not files[p].strip():
                continue
            chunks.append(f"--- {p} ---\n{files[p].rstrip()}")
        return "\n\n".join(chunks)

    def _build_prompt(
        self,
        task: RepoPRTask,
        current_files: Dict[str, str],
        pytest_summary: str,
        last_error: str = "",
        routed_names: Optional[List[str]] = None,
    ) -> str:
        parts = [
            f"Repository: {task.repo_name}",
            f"Issue: {task.issue_title}",
            f"Details: {task.issue_description}",
            f"\nFailing pytest output:\n{pytest_summary}",
            f"\nSource files (`src/`):\n{self._format_repo_sources(current_files, task.source_paths())}",
        ]
        if self.english_notes:
            parts.append(f"\nEnglish Playbook Notes:\n{self.english_notes}")
        if self.library and self.library.order:
            if self.use_router:
                skills = RepoSkillRouter.route(
                    self.library,
                    task,
                    pytest_summary=pytest_summary,
                    files_override=current_files,
                )
            else:
                skills = [self.library.skills[n] for n in self.library.order]
        else:
            skills = []

        if skills:
            menu = "\n".join(f"- {s.signature}: {s.docstring}" for s in skills)
            template_lines = "\n".join(f"    files = {s.name}(files)" for s in skills)
            parts.append(
                "\nPre-loaded verified Python repo-repair skills "
                "(ALREADY DEFINED — DO NOT redefine them, JUST CALL THEM!):\n"
                + menu
                + "\nCall them directly (plus edit any specific `src/...` file if a novel test still fails):\n"
                + f"```python\ndef fix_repo(files):\n{template_lines}\n    return files\n```"
            )
        else:
            parts.append(
                "\nEdit only the needed `src/...` `.py` file strings using this exact pattern:\n"
                "```python\n"
                "def fix_repo(files):\n"
                "    out = dict(files)\n"
                '    # out["src/..."] = ...\n'
                "    return out\n"
                "```"
            )
        if last_error:
            nudge = ""
            if routed_names:
                nudge = f"\nIMPORTANT: Call the pre-loaded helpers {routed_names} directly first!"
            parts.append(f"\nPrevious attempt failed:\n{last_error}{nudge}\nFix all remaining issues now.")
        parts.append("\nReturn ONLY ```python``` with `def fix_repo(files):`:")
        return "\n".join(parts)

    def solve_task(self, task: RepoPRTask) -> Dict[str, Any]:
        init_res = task.run_pytest(task.files)
        extra = self.library.runtime_namespace() if self.library else None

        last_error = ""
        last_code = ""
        cur_pytest_summary = init_res["summary"]
        cur_files = dict(task.files)
        best_failed = init_res["failed_count"]
        cumulative_skills: List[str] = []

        for attempt in range(1, self.max_attempts + 1):
            routed = (
                RepoSkillRouter.route(
                    self.library,
                    task,
                    pytest_summary=cur_pytest_summary,
                    files_override=cur_files,
                )
                if (self.library and self.use_router)
                else []
            )
            routed_names = [s.name for s in routed]
            prompt = self._build_prompt(
                task,
                current_files=cur_files,
                pytest_summary=cur_pytest_summary,
                last_error=last_error,
                routed_names=routed_names if (attempt > 1 and routed_names) else None,
            )
            raw = self.llm_fn(prompt)
            code = extract_fix_repo_code(raw)
            last_code = code

            ok, patched_files, err = RepoSandboxRunner.run_fix_code(
                code,
                task,
                extra_globals=extra,
                files_override=cur_files,
            )
            if not ok or patched_files is None:
                last_error = err
                continue

            if self.library:
                for name in self.library.order:
                    if f"{name}(" in code and name not in cumulative_skills:
                        cumulative_skills.append(name)

            py_res = task.run_pytest(patched_files)
            if py_res["passed"]:
                if self.library:
                    for name in cumulative_skills:
                        self.library.skills[name].uses += 1
                return {
                    "task_id": task.task_id,
                    "tier": task.tier,
                    "repo_name": task.repo_name,
                    "won": True,
                    "attempts": attempt,
                    "code_lines": len([ln for ln in code.splitlines() if ln.strip()]),
                    "used_skills": cumulative_skills,
                    "initial_failed": init_res["failed_count"],
                    "tests_passed": py_res["passed_count"],
                    "tests_failed": 0,
                    "code": code,
                    "patched_files": patched_files,
                }

            # Commit verified partial progress incrementally for next CI attempt
            if py_res["failed_count"] < best_failed:
                best_failed = py_res["failed_count"]
                cur_files = patched_files
                last_error = (
                    f"Partial progress saved: failures reduced from {init_res['failed_count']} "
                    f"to {py_res['failed_count']}.\nRemaining pytest failure:\n{py_res['summary']}"
                )
            else:
                last_error = f"pytest still failed ({py_res['failed_count']} failed):\n{py_res['summary']}"
            cur_pytest_summary = py_res["summary"]

        return {
            "task_id": task.task_id,
            "tier": task.tier,
            "repo_name": task.repo_name,
            "won": False,
            "attempts": self.max_attempts,
            "code_lines": len([ln for ln in last_code.splitlines() if ln.strip()]),
            "used_skills": cumulative_skills,
            "initial_failed": init_res["failed_count"],
            "tests_passed": 0,
            "tests_failed": best_failed,
            "last_error": last_error,
            "code": last_code,
        }
