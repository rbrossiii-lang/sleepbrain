"""
SleepBrain v8.1: Real Multi-File Software Repository Maintenance & Hardening Domain.

Graduates SleepBrain from data tables and server logs onto REAL multi-file Python
repositories! Each state is a real multi-file project snapshot (`[{"path": ..., "content": ...}]`)
that can be materialized straight to disk, compiled with `py_compile`, and verified with
real Python imports and unit tests.

9 atomic Software Engineering / Repo-Hardening operations:
  - STRIP_TRAILING_WS   : clean messy trailing whitespace across all repo files
  - FIX_BARE_EXCEPT     : replace unsafe `except:` blocks with `except Exception:`
  - SCRUB_SECRETS       : replace hardcoded API keys with `os.environ.get(...)`
  - PIN_REQUIREMENTS    : pin unpinned dependencies in `requirements.txt`
  - REPLACE_PRINT_LOGS  : replace raw `print("DEBUG: ...")` leaks with `logging.info(...)`
  - ADD_ZERO_DIV_GUARD  : patch unsafe division `a / b` with safe zero-division guard
  - ADD_HEALTH_ROUTE    : inject a `/healthz` readiness function into `app.py`
  - ADD_CI_WORKFLOW     : generate `.github/workflows/ci.yml` running `unittest`
  - ADD_RELEASE_VERSION : stamp `VERSION = "1.0.0"` in `app.py` once hardened
"""

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple
import os
import py_compile
import re

from sleepbrain.dreamer import PersistentToolLibrary, run_generic_pipeline


REPO_PRIMITIVES = (
    "STRIP_TRAILING_WS",
    "FIX_BARE_EXCEPT",
    "SCRUB_SECRETS",
    "PIN_REQUIREMENTS",
    "REPLACE_PRINT_LOGS",
    "ADD_ZERO_DIV_GUARD",
    "ADD_HEALTH_ROUTE",
    "ADD_CI_WORKFLOW",
    "ADD_RELEASE_VERSION",
)


def _op_strip_trailing_ws(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        nf = dict(f)
        if isinstance(nf.get("content"), str):
            lines = [ln.rstrip() for ln in nf["content"].splitlines()]
            nf["content"] = "\n".join(lines).strip() + "\n"
        out.append(nf)
    return out


def _op_fix_bare_except(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        nf = dict(f)
        if nf.get("path", "").endswith(".py") and isinstance(nf.get("content"), str):
            nf["content"] = re.sub(r"except\s*:", "except Exception:", nf["content"])
        out.append(nf)
    return out


def _op_scrub_secrets(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        nf = dict(f)
        if nf.get("path", "").endswith(".py") and isinstance(nf.get("content"), str):
            c = nf["content"]
            if re.search(r'API_KEY\s*=\s*"sk_[^"]+"', c):
                if "import os" not in c:
                    c = "import os\n" + c
                c = re.sub(
                    r'API_KEY\s*=\s*"sk_[^"]+"',
                    'API_KEY = os.environ.get("API_KEY", "")',
                    c,
                )
            nf["content"] = c
        out.append(nf)
    return out


def _op_pin_requirements(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    pins = {
        "flask": "flask==3.0.3",
        "requests": "requests==2.32.3",
        "pydantic": "pydantic==2.9.2",
        "fastapi": "fastapi==0.115.0",
    }
    out = []
    for f in files:
        nf = dict(f)
        if nf.get("path") == "requirements.txt" and isinstance(nf.get("content"), str):
            new_lines = []
            for ln in nf["content"].splitlines():
                key = ln.strip().lower()
                new_lines.append(pins.get(key, ln.strip()))
            nf["content"] = "\n".join(new_lines) + "\n"
        out.append(nf)
    return out


def _op_replace_print_logs(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        nf = dict(f)
        if nf.get("path", "").endswith(".py") and isinstance(nf.get("content"), str):
            c = nf["content"]
            if "print(" in c:
                if "import logging" not in c:
                    c = "import logging\n" + c
                c = re.sub(r"print\(([^)]+)\)", r"logging.info(\1)", c)
            nf["content"] = c
        out.append(nf)
    return out


def _op_add_zero_div_guard(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        nf = dict(f)
        if nf.get("path", "").endswith(".py") and isinstance(nf.get("content"), str):
            c = nf["content"]
            c = c.replace(
                "return total / count",
                "return (total / count) if count else 0.0",
            )
            nf["content"] = c
        out.append(nf)
    return out


def _op_add_health_route(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        nf = dict(f)
        if nf.get("path") == "app.py" and isinstance(nf.get("content"), str):
            c = nf["content"]
            if "def healthz(" not in c:
                c = c.rstrip() + '\n\n\ndef healthz() -> dict:\n    return {"status": "ok"}\n'
            nf["content"] = c
        out.append(nf)
    return out


def _op_add_ci_workflow(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = [dict(f) for f in files]
    if not any(f.get("path") == ".github/workflows/ci.yml" for f in out):
        out.append(
            {
                "path": ".github/workflows/ci.yml",
                "content": (
                    "name: CI\n"
                    "on: [push]\n"
                    "jobs:\n"
                    "  test:\n"
                    "    runs-on: ubuntu-latest\n"
                    "    steps:\n"
                    "      - uses: actions/checkout@v4\n"
                    "      - run: python3 -m unittest discover -s tests\n"
                ),
            }
        )
    return sorted(out, key=lambda x: x["path"])


def _op_add_release_version(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for f in files:
        nf = dict(f)
        if nf.get("path") == "app.py" and isinstance(nf.get("content"), str):
            c = nf["content"]
            if 'VERSION = "1.0.0"' not in c:
                c = c.rstrip() + '\n\nVERSION = "1.0.0"\n'
            nf["content"] = c
        out.append(nf)
    return out


REPO_PRIMITIVE_FUNCS: Dict[str, Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = {
    "STRIP_TRAILING_WS": _op_strip_trailing_ws,
    "FIX_BARE_EXCEPT": _op_fix_bare_except,
    "SCRUB_SECRETS": _op_scrub_secrets,
    "PIN_REQUIREMENTS": _op_pin_requirements,
    "REPLACE_PRINT_LOGS": _op_replace_print_logs,
    "ADD_ZERO_DIV_GUARD": _op_add_zero_div_guard,
    "ADD_HEALTH_ROUTE": _op_add_health_route,
    "ADD_CI_WORKFLOW": _op_add_ci_workflow,
    "ADD_RELEASE_VERSION": _op_add_release_version,
}


def materialize_and_compile_repo(files: List[Dict[str, Any]], root_dir: str) -> bool:
    """Write every file in a repo snapshot to disk and verify all .py files compile cleanly."""
    for f in files:
        full_path = os.path.join(root_dir, f["path"])
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, "w") as fp:
            fp.write(f["content"])
        if full_path.endswith(".py"):
            py_compile.compile(full_path, doraise=True)
    return True


def make_repo_library() -> PersistentToolLibrary:
    return PersistentToolLibrary(
        primitives=REPO_PRIMITIVES,
        primitive_funcs=REPO_PRIMITIVE_FUNCS,
        domain="repo_maintenance",
        import_path="sleepbrain.repo_workflow",
        import_symbol="REPO_PRIMITIVE_FUNCS",
    )


@dataclass
class RepoJob:
    job_id: int
    tier: int
    name: str
    input_files: List[Dict[str, Any]]
    target_files: List[Dict[str, Any]]
    ground_truth_ops: Tuple[str, ...]


def generate_repo_curriculum() -> List[RepoJob]:
    """Generate 30 realistic multi-file Python repository maintenance & hardening tickets."""
    repo_billing = sorted(
        [
            {
                "path": "app.py",
                "content": (
                    'API_KEY = "sk_live_billing_998811"   \n'
                    "def avg_invoice(total, count):  \n"
                    "    try:\n"
                    '        print("DEBUG: computing avg")\n'
                    "        return total / count\n"
                    "    except:\n"
                    "        return 0.0\n"
                ),
            },
            {
                "path": "requirements.txt",
                "content": "flask  \nrequests\n",
            },
        ],
        key=lambda x: x["path"],
    )

    repo_analytics = sorted(
        [
            {
                "path": "app.py",
                "content": (
                    'API_KEY = "sk_live_analytics_445566"  \n'
                    "def mean_latency(total, count):\n"
                    "    try:  \n"
                    '        print("DEBUG: latency calc")\n'
                    "        return total / count\n"
                    "    except:\n"
                    "        return 0.0\n"
                ),
            },
            {
                "path": "requirements.txt",
                "content": "fastapi\npydantic  \n",
            },
        ],
        key=lambda x: x["path"],
    )

    # Compositional repo-hardening workflows SleepBrain must discover during Sleep!
    HYGIENE = ("STRIP_TRAILING_WS", "FIX_BARE_EXCEPT", "REPLACE_PRINT_LOGS")
    SECURITY = ("SCRUB_SECRETS", "PIN_REQUIREMENTS")
    RELEASE_OPS = ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE", "ADD_CI_WORKFLOW", "ADD_RELEASE_VERSION")

    specs = [
        # --- TIER 1 (Jobs 1..10): 2 to 4 steps (solvable in 5 decisions) ---
        (1, 1, "Clean & Fix Bare Except (Billing)", repo_billing, ("STRIP_TRAILING_WS", "FIX_BARE_EXCEPT")),
        (2, 1, "Clean & Fix Bare Except (Analytics)", repo_analytics, ("STRIP_TRAILING_WS", "FIX_BARE_EXCEPT")),
        (3, 1, "Full Code Hygiene (Billing)", repo_billing, HYGIENE),
        (4, 1, "Full Code Hygiene (Analytics)", repo_analytics, HYGIENE),
        (5, 1, "Security Scrub & Pin (Billing)", repo_billing, ("STRIP_TRAILING_WS",) + SECURITY),
        (6, 1, "Security Scrub & Pin (Analytics)", repo_analytics, ("STRIP_TRAILING_WS",) + SECURITY),
        (7, 1, "Guard & Health Route (Billing)", repo_billing, ("STRIP_TRAILING_WS", "ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE")),
        (8, 1, "Release Ops Clean (Billing)", run_generic_pipeline(repo_billing, HYGIENE + SECURITY, REPO_PRIMITIVE_FUNCS), RELEASE_OPS),
        (9, 1, "Release Ops Clean (Analytics)", run_generic_pipeline(repo_analytics, HYGIENE + SECURITY, REPO_PRIMITIVE_FUNCS), RELEASE_OPS),
        (10, 1, "Health + CI + Version (Analytics)", repo_analytics, ("STRIP_TRAILING_WS", "ADD_HEALTH_ROUTE", "ADD_CI_WORKFLOW", "ADD_RELEASE_VERSION")),

        # --- TIER 2 (Jobs 11..20): 6 to 7 steps (EXCEEDS 5-decision budget!) ---
        (11, 2, "Hygiene + Security + Guard (Billing)", repo_billing, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD",)),
        (12, 2, "Hygiene + Security + Guard (Analytics)", repo_analytics, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD",)),
        (13, 2, "Hygiene + Security + Health (Billing)", repo_billing, HYGIENE + SECURITY + ("ADD_HEALTH_ROUTE",)),
        (14, 2, "Hygiene + Security + Health (Analytics)", repo_analytics, HYGIENE + SECURITY + ("ADD_HEALTH_ROUTE",)),
        (15, 2, "Hygiene + Security + CI (Billing)", repo_billing, HYGIENE + SECURITY + ("ADD_CI_WORKFLOW",)),
        (16, 2, "Hygiene + Security + CI (Analytics)", repo_analytics, HYGIENE + SECURITY + ("ADD_CI_WORKFLOW",)),
        (17, 2, "Hygiene + Guard + Health + CI (Billing)", repo_billing, HYGIENE + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE", "ADD_CI_WORKFLOW")),
        (18, 2, "Hygiene + Guard + Health + CI (Analytics)", repo_analytics, HYGIENE + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE", "ADD_CI_WORKFLOW")),
        (19, 2, "Hygiene + Security + Guard + Health (Billing)", repo_billing, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE")),
        (20, 2, "Hygiene + Security + Guard + Health (Analytics)", repo_analytics, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE")),

        # --- TIER 3 (Jobs 21..30): 8 to 9 steps (requires compounded Depth-2+ skills!) ---
        (21, 3, "Full Prod Release Hardening (Billing)", repo_billing, HYGIENE + SECURITY + RELEASE_OPS),
        (22, 3, "Full Prod Release Hardening (Analytics)", repo_analytics, HYGIENE + SECURITY + RELEASE_OPS),
        (23, 3, "Security-First Prod Release (Billing)", repo_billing, ("STRIP_TRAILING_WS",) + SECURITY + ("FIX_BARE_EXCEPT", "REPLACE_PRINT_LOGS") + RELEASE_OPS),
        (24, 3, "Security-First Prod Release (Analytics)", repo_analytics, ("STRIP_TRAILING_WS",) + SECURITY + ("FIX_BARE_EXCEPT", "REPLACE_PRINT_LOGS") + RELEASE_OPS),
        (25, 3, "Pre-Release Audit without Tag (Billing)", repo_billing, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE", "ADD_CI_WORKFLOW")),
        (26, 3, "Pre-Release Audit without Tag (Analytics)", repo_analytics, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE", "ADD_CI_WORKFLOW")),
        (27, 3, "Hardened Release without CI (Billing)", repo_billing, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE", "ADD_RELEASE_VERSION")),
        (28, 3, "Hardened Release without CI (Analytics)", repo_analytics, HYGIENE + SECURITY + ("ADD_ZERO_DIV_GUARD", "ADD_HEALTH_ROUTE", "ADD_RELEASE_VERSION")),
        (29, 3, "CI + Tag Hardened Service (Billing)", repo_billing, HYGIENE + SECURITY + ("ADD_HEALTH_ROUTE", "ADD_CI_WORKFLOW", "ADD_RELEASE_VERSION")),
        (30, 3, "Full Enterprise Repo Release Pipeline", repo_billing, HYGIENE + SECURITY + RELEASE_OPS),
    ]

    jobs: List[RepoJob] = []
    for jid, tier, name, inp, ops in specs:
        target = run_generic_pipeline(inp, ops, REPO_PRIMITIVE_FUNCS)
        jobs.append(RepoJob(jid, tier, name, inp, target, ops))
    return jobs
