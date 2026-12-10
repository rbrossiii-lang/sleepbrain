"""
SleepBrain v10.0: Real-World Multi-File Python Repo PR & Issue Benchmark.

Materializes genuine multi-file Python repositories (`pyproject.toml`, `src/<pkg>/...`,
`tests/test_*.py`) on disk and verifies every patch with REAL `pytest` subprocesses!

Tiers:
  - Tier 1 (Day 1, Repos 1..5)  : 5 single-bug training repos (Wake -> Sleep synthesis)
  - Tier 2 (Day 2, Repos 6..10) : 5 brand-new unseen transfer repos (2-3 bugs each, new names)
  - Tier 3 (Day 3, Repos 11..14): 4 unseen enterprise monorepo PRs (4-5 bugs across 4-5 files,
                                  including Repo 14 hybrid Sleep-skills + novel bug fix!)
"""

from dataclasses import dataclass
import os
import re
import subprocess
import sys
import tempfile
from typing import Any, Dict, List, Tuple


def _parse_pytest_counts(output: str, returncode: int) -> Tuple[int, int]:
    passed = 0
    failed = 0
    m_pass = re.search(r"(\d+)\s+passed", output)
    m_fail = re.search(r"(\d+)\s+failed", output)
    m_err = re.search(r"(\d+)\s+error", output)
    if m_pass:
        passed = int(m_pass.group(1))
    if m_fail:
        failed += int(m_fail.group(1))
    if m_err:
        failed += int(m_err.group(1))
    if returncode != 0 and failed == 0:
        failed = 1
    return passed, failed


def run_repo_pytest(files: Dict[str, str], timeout_s: int = 15) -> Dict[str, Any]:
    """
    Materialize `files` to a real temporary directory and run `python3 -m pytest`.
    Returns pass/fail status, exact test counts, and concise failure output.
    """
    with tempfile.TemporaryDirectory() as tmp:
        for rel_path, content in files.items():
            norm = os.path.normpath(rel_path)
            if norm.startswith("..") or os.path.isabs(norm):
                return {
                    "passed": False,
                    "returncode": -1,
                    "passed_count": 0,
                    "failed_count": 1,
                    "summary": f"Unsafe path rejected: {rel_path}",
                    "output": "",
                }
            full = os.path.join(tmp, norm)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as fp:
                fp.write(content)

        env = dict(os.environ)
        src_dir = os.path.join(tmp, "src")
        env["PYTHONPATH"] = src_dir if os.path.isdir(src_dir) else tmp

        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {
                "passed": False,
                "returncode": -1,
                "passed_count": 0,
                "failed_count": 1,
                "summary": f"pytest timed out after {timeout_s}s",
                "output": "",
            }

        output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        passed_cnt, failed_cnt = _parse_pytest_counts(output, proc.returncode)
        lines = [ln for ln in output.splitlines() if ln.strip()]
        short_summary = "\n".join(lines[-14:]) if len(lines) > 14 else output
        return {
            "passed": proc.returncode == 0 and passed_cnt > 0 and failed_cnt == 0,
            "returncode": proc.returncode,
            "passed_count": passed_cnt,
            "failed_count": failed_cnt,
            "summary": short_summary,
            "output": output,
        }


def run_multi_repo_pytest(repo_files_list: List[Dict[str, str]], timeout_s: int = 20) -> Dict[str, Any]:
    """
    Batch-verify multiple disjoint repositories in a single real `pytest` subprocess.
    Falls back cleanly if any non-pyproject file path overlaps across repos.
    """
    if not repo_files_list:
        return {"passed": True, "returncode": 0, "passed_count": 0, "failed_count": 0, "summary": "empty", "output": ""}
    merged: Dict[str, str] = {}
    for files in repo_files_list:
        for rel_path, content in files.items():
            if rel_path == "pyproject.toml":
                merged.setdefault(rel_path, content)
                continue
            if rel_path in merged:
                # Overlapping paths: verify individually
                for rf in repo_files_list:
                    res = run_repo_pytest(rf, timeout_s=timeout_s)
                    if not res["passed"]:
                        return res
                return {"passed": True, "returncode": 0, "passed_count": len(repo_files_list), "failed_count": 0, "summary": "ok", "output": ""}
            merged[rel_path] = content
    return run_repo_pytest(merged, timeout_s=timeout_s)


@dataclass
class RepoPRTask:
    task_id: int
    tier: int
    repo_name: str
    issue_title: str
    issue_description: str
    files: Dict[str, str]

    def run_pytest(self, candidate_files: Dict[str, str], timeout_s: int = 15) -> Dict[str, Any]:
        return run_repo_pytest(candidate_files, timeout_s=timeout_s)

    def test_paths(self) -> List[str]:
        return sorted(p for p in self.files if p.startswith("tests/") or os.path.basename(p).startswith("test_"))

    def source_paths(self) -> List[str]:
        return sorted(p for p in self.files if p.endswith(".py") and p not in self.test_paths())


def _pyproject(name: str) -> str:
    return (
        "[build-system]\n"
        'requires = ["setuptools"]\n'
        'build-backend = "setuptools.build_meta"\n\n'
        "[project]\n"
        f'name = "{name}"\n'
        'version = "0.1.0"\n'
    )


def generate_repo_pr_curriculum() -> List[RepoPRTask]:
    """Generate 14 realistic broken multi-file Python repositories with failing pytest suites."""
    tasks: List[RepoPRTask] = [
        # =====================================================================
        # TIER 1 (Day 1): 5 Single-Bug Training Repos (Wake -> Sleep Synthesis)
        # =====================================================================
        RepoPRTask(
            task_id=1,
            tier=1,
            repo_name="mini_ledger",
            issue_title="PR #101: Fix ZeroDivisionError in ledger metrics",
            issue_description=(
                "average_invoice() and conversion_rate() crash with ZeroDivisionError / TypeError "
                "when denominator is 0 or None. Return 0.0 safely in those cases."
            ),
            files={
                "pyproject.toml": _pyproject("mini_ledger"),
                "src/mini_ledger/__init__.py": "",
                "src/mini_ledger/metrics.py": (
                    "def average_invoice(total, count):\n"
                    "    return round(total / count, 2)\n\n"
                    "def conversion_rate(wins, visits):\n"
                    "    return wins / visits\n"
                ),
                "tests/test_mini_ledger.py": (
                    "from mini_ledger.metrics import average_invoice, conversion_rate\n\n"
                    "def test_average_invoice_normal_and_zero():\n"
                    "    assert average_invoice(100.0, 4) == 25.0\n"
                    "    assert average_invoice(100.0, 0) == 0.0\n"
                    "    assert average_invoice(100.0, None) == 0.0\n\n"
                    "def test_conversion_rate_normal_and_zero():\n"
                    "    assert conversion_rate(3, 10) == 0.3\n"
                    "    assert conversion_rate(5, 0) == 0.0\n"
                ),
            },
        ),
        RepoPRTask(
            task_id=2,
            tier=1,
            repo_name="mini_cart",
            issue_title="PR #102: Fix shared mutable default arguments leaking state",
            issue_description=(
                "record_event() and attach_tag() share mutable default arguments across independent calls. "
                "Use None defaults and initialize fresh containers."
            ),
            files={
                "pyproject.toml": _pyproject("mini_cart"),
                "src/mini_cart/__init__.py": "",
                "src/mini_cart/history.py": (
                    "def record_event(event, trail=[]):\n"
                    "    trail.append(event)\n"
                    "    return trail\n"
                ),
                "src/mini_cart/tags.py": (
                    "def attach_tag(tag, bucket={}):\n"
                    "    bucket[tag] = True\n"
                    "    return bucket\n"
                ),
                "tests/test_mini_cart.py": (
                    "from mini_cart.history import record_event\n"
                    "from mini_cart.tags import attach_tag\n\n"
                    "def test_record_event_isolated():\n"
                    '    assert record_event("a") == ["a"]\n'
                    '    assert record_event("b") == ["b"]\n'
                    '    assert record_event("c", ["x"]) == ["x", "c"]\n\n'
                    "def test_attach_tag_isolated():\n"
                    '    assert attach_tag("vip") == {"vip": True}\n'
                    '    assert attach_tag("new") == {"new": True}\n'
                ),
            },
        ),
        RepoPRTask(
            task_id=3,
            tier=1,
            repo_name="mini_auth",
            issue_title="PR #103: Scrub hardcoded secret key and load from env",
            issue_description=(
                "Replace hardcoded API_KEY secret literal in src/mini_auth/client.py "
                "with os.environ.get('API_KEY', '')."
            ),
            files={
                "pyproject.toml": _pyproject("mini_auth"),
                "src/mini_auth/__init__.py": "",
                "src/mini_auth/client.py": (
                    'API_KEY = "sk_live_mini_991122"\n\n'
                    "def auth_header():\n"
                    '    return {"Authorization": f"Bearer {API_KEY}"}\n'
                ),
                "tests/test_mini_auth.py": (
                    "import importlib\n"
                    "from pathlib import Path\n"
                    "import mini_auth.client as client\n\n"
                    "def test_no_hardcoded_secret_literal():\n"
                    "    src = Path(client.__file__).read_text()\n"
                    '    assert "sk_live_" not in src\n\n'
                    "def test_loads_api_key_from_env(monkeypatch):\n"
                    '    monkeypatch.setenv("API_KEY", "env_secret_ok")\n'
                    "    importlib.reload(client)\n"
                    '    assert client.auth_header() == {"Authorization": "Bearer env_secret_ok"}\n'
                ),
            },
        ),
        RepoPRTask(
            task_id=4,
            tier=1,
            repo_name="mini_worker",
            issue_title="PR #104: Replace bare except: blocks with except Exception:",
            issue_description=(
                "safe_run() uses a bare except: block that swallows KeyboardInterrupt and breaks lint checks. "
                "Catch Exception instead."
            ),
            files={
                "pyproject.toml": _pyproject("mini_worker"),
                "src/mini_worker/__init__.py": "",
                "src/mini_worker/runner.py": (
                    "def safe_run(fn):\n"
                    "    try:\n"
                    "        return fn()\n"
                    "    except:\n"
                    '        return "fallback"\n'
                ),
                "tests/test_mini_worker.py": (
                    "import ast\n"
                    "from pathlib import Path\n"
                    "import pytest\n"
                    "import mini_worker.runner as runner\n\n"
                    "def test_safe_run_catches_value_error():\n"
                    '    assert runner.safe_run(lambda: int("bad")) == "fallback"\n\n'
                    "def test_safe_run_propagates_keyboard_interrupt():\n"
                    "    def abort():\n"
                    "        raise KeyboardInterrupt()\n"
                    "    with pytest.raises(KeyboardInterrupt):\n"
                    "        runner.safe_run(abort)\n\n"
                    "def test_no_bare_except_ast():\n"
                    "    tree = ast.parse(Path(runner.__file__).read_text())\n"
                    "    assert not any(isinstance(n, ast.ExceptHandler) and n.type is None for n in ast.walk(tree))\n"
                ),
            },
        ),
        RepoPRTask(
            task_id=5,
            tier=1,
            repo_name="mini_settings",
            issue_title="PR #105: Prevent shallow .copy() from mutating nested config defaults",
            issue_description=(
                "clone_defaults() and clone_profile() use shallow .copy(), allowing nested edits "
                "to corrupt the original template dicts. Use copy.deepcopy()."
            ),
            files={
                "pyproject.toml": _pyproject("mini_settings"),
                "src/mini_settings/__init__.py": "",
                "src/mini_settings/config.py": (
                    "def clone_defaults(defaults):\n"
                    "    cfg = defaults.copy()\n"
                    "    return cfg\n"
                ),
                "src/mini_settings/env.py": (
                    "def clone_profile(profile):\n"
                    "    return profile.copy()\n"
                ),
                "tests/test_mini_settings.py": (
                    "from mini_settings.config import clone_defaults\n"
                    "from mini_settings.env import clone_profile\n\n"
                    "def test_clone_defaults_deep_isolated():\n"
                    '    base = {"db": {"host": "localhost", "port": 5432}}\n'
                    "    cloned = clone_defaults(base)\n"
                    '    cloned["db"]["host"] = "prod.db"\n'
                    '    assert base["db"]["host"] == "localhost"\n\n'
                    "def test_clone_profile_deep_isolated():\n"
                    '    prof = {"flags": {"beta": False}}\n'
                    "    out = clone_profile(prof)\n"
                    '    out["flags"]["beta"] = True\n'
                    '    assert prof["flags"]["beta"] is False\n'
                ),
            },
        ),

        # =====================================================================
        # TIER 2 (Day 2): 5 Unseen Transfer Repos (New Names, 2-3 Bugs Each)
        # =====================================================================
        RepoPRTask(
            task_id=6,
            tier=2,
            repo_name="shop_analytics",
            issue_title="PR #201: Fix zero-div KPI crash and cohort mutable default leak",
            issue_description=(
                "shop_analytics crashes on zero orders/gross in kpi.py and leaks cohort lists across "
                "calls in cohort.py."
            ),
            files={
                "pyproject.toml": _pyproject("shop_analytics"),
                "src/shop_analytics/__init__.py": "",
                "src/shop_analytics/kpi.py": (
                    "def avg_basket(revenue, orders):\n"
                    "    return round(revenue / orders, 2)\n\n"
                    "def discount_share(discount, gross):\n"
                    "    return discount / gross\n"
                ),
                "src/shop_analytics/cohort.py": (
                    "def add_member(member_id, members=[]):\n"
                    "    members.append(member_id)\n"
                    "    return members\n"
                ),
                "tests/test_shop_analytics.py": (
                    "from shop_analytics.kpi import avg_basket, discount_share\n"
                    "from shop_analytics.cohort import add_member\n\n"
                    "def test_kpi_zero_safe():\n"
                    "    assert avg_basket(250.0, 5) == 50.0\n"
                    "    assert avg_basket(250.0, 0) == 0.0\n"
                    "    assert discount_share(10.0, None) == 0.0\n\n"
                    "def test_cohort_isolated():\n"
                    '    assert add_member("u1") == ["u1"]\n'
                    '    assert add_member("u2") == ["u2"]\n'
                ),
            },
        ),
        RepoPRTask(
            task_id=7,
            tier=2,
            repo_name="edge_gateway",
            issue_title="PR #202: Harden gateway token, bare except, and rate divider",
            issue_description=(
                "Fix 3 cross-module issues: hardcoded GATEWAY_TOKEN in secrets.py, bare except: in proxy.py, "
                "and ZeroDivisionError in rate.py."
            ),
            files={
                "pyproject.toml": _pyproject("edge_gateway"),
                "src/edge_gateway/__init__.py": "",
                "src/edge_gateway/secrets.py": (
                    'GATEWAY_TOKEN = "tok_live_edge_7788"\n\n'
                    "def get_token():\n"
                    "    return GATEWAY_TOKEN\n"
                ),
                "src/edge_gateway/proxy.py": (
                    "def forward(handler):\n"
                    "    try:\n"
                    "        return handler()\n"
                    "    except:\n"
                    "        return 502\n"
                ),
                "src/edge_gateway/rate.py": (
                    "def req_per_sec(hits, window_sec):\n"
                    "    return round(hits / window_sec, 2)\n"
                ),
                "tests/test_edge_gateway.py": (
                    "import importlib\n"
                    "from pathlib import Path\n"
                    "import pytest\n"
                    "import edge_gateway.secrets as sec\n"
                    "from edge_gateway.proxy import forward\n"
                    "from edge_gateway.rate import req_per_sec\n\n"
                    "def test_gateway_token_from_env(monkeypatch):\n"
                    '    assert "tok_live_" not in Path(sec.__file__).read_text()\n'
                    '    monkeypatch.setenv("GATEWAY_TOKEN", "edge_env_ok")\n'
                    "    importlib.reload(sec)\n"
                    '    assert sec.get_token() == "edge_env_ok"\n\n'
                    "def test_proxy_propagates_interrupt():\n"
                    "    assert forward(lambda: int('bad')) == 502\n"
                    "    def kill(): raise KeyboardInterrupt()\n"
                    "    with pytest.raises(KeyboardInterrupt):\n"
                    "        forward(kill)\n\n"
                    "def test_rate_zero_safe():\n"
                    "    assert req_per_sec(20, 4) == 5.0\n"
                    "    assert req_per_sec(20, 0) == 0.0\n"
                ),
            },
        ),
        RepoPRTask(
            task_id=8,
            tier=2,
            repo_name="telemetry_hub",
            issue_title="PR #203: Fix buffer state leak, bare except, and shallow alert presets",
            issue_description=(
                "Fix mutable default in buffer.py, bare except: in sampler.py, and shallow .copy() "
                "mutating nested thresholds in presets.py."
            ),
            files={
                "pyproject.toml": _pyproject("telemetry_hub"),
                "src/telemetry_hub/__init__.py": "",
                "src/telemetry_hub/buffer.py": (
                    "def push_metric(name, queue=[]):\n"
                    "    queue.append(name)\n"
                    "    return queue\n"
                ),
                "src/telemetry_hub/sampler.py": (
                    "def sample_value(fn):\n"
                    "    try:\n"
                    "        return fn()\n"
                    "    except:\n"
                    "        return None\n"
                ),
                "src/telemetry_hub/presets.py": (
                    "def copy_alert_rule(rule):\n"
                    "    return rule.copy()\n"
                ),
                "tests/test_telemetry_hub.py": (
                    "import pytest\n"
                    "from telemetry_hub.buffer import push_metric\n"
                    "from telemetry_hub.sampler import sample_value\n"
                    "from telemetry_hub.presets import copy_alert_rule\n\n"
                    "def test_buffer_no_leak():\n"
                    '    assert push_metric("cpu") == ["cpu"]\n'
                    '    assert push_metric("mem") == ["mem"]\n\n'
                    "def test_sampler_interrupt():\n"
                    "    assert sample_value(lambda: 1 / 0) is None\n"
                    "    def stop(): raise KeyboardInterrupt()\n"
                    "    with pytest.raises(KeyboardInterrupt):\n"
                    "        sample_value(stop)\n\n"
                    "def test_preset_deepcopy():\n"
                    '    src = {"thresholds": {"p99": 250}}\n'
                    "    dup = copy_alert_rule(src)\n"
                    '    dup["thresholds"]["p99"] = 999\n'
                    '    assert src["thresholds"]["p99"] == 250\n'
                ),
            },
        ),
        RepoPRTask(
            task_id=9,
            tier=2,
            repo_name="fin_reconciler",
            issue_title="PR #204: Fix ratio ZeroDivisionError, ledger cache leak, and Stripe secret",
            issue_description=(
                "Fix gross=0 crash in ratios.py, mutable entries=[] in ledger_cache.py, "
                "and hardcoded STRIPE_KEY in creds.py."
            ),
            files={
                "pyproject.toml": _pyproject("fin_reconciler"),
                "src/fin_reconciler/__init__.py": "",
                "src/fin_reconciler/ratios.py": (
                    "def net_margin(net, gross):\n"
                    "    return round(net / gross, 4)\n"
                ),
                "src/fin_reconciler/ledger_cache.py": (
                    "def append_entry(tx_id, entries=[]):\n"
                    "    entries.append(tx_id)\n"
                    "    return entries\n"
                ),
                "src/fin_reconciler/creds.py": (
                    'STRIPE_KEY = "sk_live_fin_3344"\n\n'
                    "def stripe_secret():\n"
                    "    return STRIPE_KEY\n"
                ),
                "tests/test_fin_reconciler.py": (
                    "import importlib\n"
                    "from pathlib import Path\n"
                    "import fin_reconciler.creds as creds\n"
                    "from fin_reconciler.ratios import net_margin\n"
                    "from fin_reconciler.ledger_cache import append_entry\n\n"
                    "def test_net_margin():\n"
                    "    assert net_margin(25.0, 100.0) == 0.25\n"
                    "    assert net_margin(25.0, 0) == 0.0\n"
                    "    assert net_margin(25.0, None) == 0.0\n\n"
                    "def test_ledger_cache():\n"
                    '    assert append_entry("t1") == ["t1"]\n'
                    '    assert append_entry("t2") == ["t2"]\n\n'
                    "def test_stripe_secret(monkeypatch):\n"
                    '    assert "sk_live_" not in Path(creds.__file__).read_text()\n'
                    '    monkeypatch.setenv("STRIPE_KEY", "sk_env_ok")\n'
                    "    importlib.reload(creds)\n"
                    '    assert creds.stripe_secret() == "sk_env_ok"\n'
                ),
            },
        ),
        RepoPRTask(
            task_id=10,
            tier=2,
            repo_name="ml_configurator",
            issue_title="PR #205: Fix hyperparam shallow copy, bare except, and accuracy divider",
            issue_description=(
                "Fix .copy() nested mutation in loader.py, bare except: in validator.py, "
                "and ZeroDivisionError in eval_math.py."
            ),
            files={
                "pyproject.toml": _pyproject("ml_configurator"),
                "src/ml_configurator/__init__.py": "",
                "src/ml_configurator/loader.py": (
                    "def fork_hparams(hparams):\n"
                    "    return hparams.copy()\n"
                ),
                "src/ml_configurator/validator.py": (
                    "def safe_parse(fn):\n"
                    "    try:\n"
                    "        return fn()\n"
                    "    except:\n"
                    "        return False\n"
                ),
                "src/ml_configurator/eval_math.py": (
                    "def accuracy(correct, total):\n"
                    "    return round(correct / total, 3)\n"
                ),
                "tests/test_ml_configurator.py": (
                    "import pytest\n"
                    "from ml_configurator.loader import fork_hparams\n"
                    "from ml_configurator.validator import safe_parse\n"
                    "from ml_configurator.eval_math import accuracy\n\n"
                    "def test_fork_hparams():\n"
                    '    base = {"opt": {"lr": 0.01}}\n'
                    "    sub = fork_hparams(base)\n"
                    '    sub["opt"]["lr"] = 0.5\n'
                    '    assert base["opt"]["lr"] == 0.01\n\n'
                    "def test_safe_parse_interrupt():\n"
                    "    assert safe_parse(lambda: int('x')) is False\n"
                    "    def stop(): raise KeyboardInterrupt()\n"
                    "    with pytest.raises(KeyboardInterrupt):\n"
                    "        safe_parse(stop)\n\n"
                    "def test_accuracy():\n"
                    "    assert accuracy(3, 4) == 0.75\n"
                    "    assert accuracy(3, 0) == 0.0\n"
                ),
            },
        ),

        # =====================================================================
        # TIER 3 (Day 3): 4 Enterprise Monorepo PRs (4-5 Bugs Across 4-5 Files)
        # =====================================================================
        RepoPRTask(
            task_id=11,
            tier=3,
            repo_name="ent_payments",
            issue_title="PR #301: Enterprise Payments Release Hardening (4 Modules)",
            issue_description=(
                "Fix all 4 production release blockers: hardcoded secret in auth.py, "
                "ZeroDivisionError in fees.py, mutable default in batch.py, and bare except: in dispatch.py."
            ),
            files={
                "pyproject.toml": _pyproject("ent_payments"),
                "src/ent_payments/__init__.py": "",
                "src/ent_payments/auth.py": (
                    'PAY_SECRET = "sk_live_ent_pay_8899"\n\n'
                    "def signing_secret():\n"
                    "    return PAY_SECRET\n"
                ),
                "src/ent_payments/fees.py": (
                    "def fee_ratio(fee, subtotal):\n"
                    "    return round(fee / subtotal, 4)\n"
                ),
                "src/ent_payments/batch.py": (
                    "def enqueue_tx(tx, txs=[]):\n"
                    "    txs.append(tx)\n"
                    "    return txs\n"
                ),
                "src/ent_payments/dispatch.py": (
                    "def send_webhook(fn):\n"
                    "    try:\n"
                    "        return fn()\n"
                    "    except:\n"
                    '        return "retry"\n'
                ),
                "tests/test_ent_payments.py": (
                    "import importlib\n"
                    "from pathlib import Path\n"
                    "import pytest\n"
                    "import ent_payments.auth as auth\n"
                    "from ent_payments.fees import fee_ratio\n"
                    "from ent_payments.batch import enqueue_tx\n"
                    "from ent_payments.dispatch import send_webhook\n\n"
                    "def test_auth_env(monkeypatch):\n"
                    '    assert "sk_live_" not in Path(auth.__file__).read_text()\n'
                    '    monkeypatch.setenv("PAY_SECRET", "pay_env_ok")\n'
                    "    importlib.reload(auth)\n"
                    '    assert auth.signing_secret() == "pay_env_ok"\n\n'
                    "def test_fees_zero_safe():\n"
                    "    assert fee_ratio(3.0, 100.0) == 0.03\n"
                    "    assert fee_ratio(3.0, 0) == 0.0\n\n"
                    "def test_batch_isolated():\n"
                    '    assert enqueue_tx("tx1") == ["tx1"]\n'
                    '    assert enqueue_tx("tx2") == ["tx2"]\n\n'
                    "def test_dispatch_interrupt():\n"
                    '    assert send_webhook(lambda: 1 / 0) == "retry"\n'
                    "    def stop(): raise KeyboardInterrupt()\n"
                    "    with pytest.raises(KeyboardInterrupt):\n"
                    "        send_webhook(stop)\n"
                ),
            },
        ),
        RepoPRTask(
            task_id=12,
            tier=3,
            repo_name="ent_scheduler",
            issue_title="PR #302: Enterprise Scheduler Stability Hardening (4 Modules)",
            issue_description=(
                "Fix all 4 bugs: shallow .copy() in profiles.py, bare except: in retry.py, "
                "mutable default jobs=[] in queues.py, and zero-div in sla.py."
            ),
            files={
                "pyproject.toml": _pyproject("ent_scheduler"),
                "src/ent_scheduler/__init__.py": "",
                "src/ent_scheduler/profiles.py": (
                    "def clone_worker_profile(cfg):\n"
                    "    return cfg.copy()\n"
                ),
                "src/ent_scheduler/retry.py": (
                    "def attempt_job(fn):\n"
                    "    try:\n"
                    "        return fn()\n"
                    "    except:\n"
                    "        return False\n"
                ),
                "src/ent_scheduler/queues.py": (
                    "def stage_job(job_id, jobs=[]):\n"
                    "    jobs.append(job_id)\n"
                    "    return jobs\n"
                ),
                "src/ent_scheduler/sla.py": (
                    "def sla_compliance(met, scheduled):\n"
                    "    return round(met / scheduled, 2)\n"
                ),
                "tests/test_ent_scheduler.py": (
                    "import pytest\n"
                    "from ent_scheduler.profiles import clone_worker_profile\n"
                    "from ent_scheduler.retry import attempt_job\n"
                    "from ent_scheduler.queues import stage_job\n"
                    "from ent_scheduler.sla import sla_compliance\n\n"
                    "def test_profile_deepcopy():\n"
                    '    base = {"limits": {"cpu": 2}}\n'
                    "    c = clone_worker_profile(base)\n"
                    '    c["limits"]["cpu"] = 8\n'
                    '    assert base["limits"]["cpu"] == 2\n\n'
                    "def test_retry_interrupt():\n"
                    "    assert attempt_job(lambda: int('bad')) is False\n"
                    "    def stop(): raise KeyboardInterrupt()\n"
                    "    with pytest.raises(KeyboardInterrupt):\n"
                    "        attempt_job(stop)\n\n"
                    "def test_queue_isolated():\n"
                    '    assert stage_job("j1") == ["j1"]\n'
                    '    assert stage_job("j2") == ["j2"]\n\n'
                    "def test_sla_zero_safe():\n"
                    "    assert sla_compliance(9, 10) == 0.9\n"
                    "    assert sla_compliance(9, 0) == 0.0\n"
                ),
            },
        ),
        RepoPRTask(
            task_id=13,
            tier=3,
            repo_name="ent_compliance",
            issue_title="PR #303: Full 5-Module Compliance Audit Hardening",
            issue_description=(
                "Fix all 5 issues across 5 modules: hardcoded token in vault.py, mutable default in "
                "audit_log.py, zero-div in risk_score.py, bare except: in scanner.py, and shallow copy in policy.py."
            ),
            files={
                "pyproject.toml": _pyproject("ent_compliance"),
                "src/ent_compliance/__init__.py": "",
                "src/ent_compliance/vault.py": (
                    'VAULT_TOKEN = "ghp_ent_vault_9900"\n\n'
                    "def read_vault_token():\n"
                    "    return VAULT_TOKEN\n"
                ),
                "src/ent_compliance/audit_log.py": (
                    "def log_finding(item, records=[]):\n"
                    "    records.append(item)\n"
                    "    return records\n"
                ),
                "src/ent_compliance/risk_score.py": (
                    "def finding_rate(flagged, audited):\n"
                    "    return round(flagged / audited, 3)\n"
                ),
                "src/ent_compliance/scanner.py": (
                    "def scan_target(fn):\n"
                    "    try:\n"
                    "        return fn()\n"
                    "    except:\n"
                    '        return "scan_error"\n'
                ),
                "src/ent_compliance/policy.py": (
                    "def derive_policy(base_policy):\n"
                    "    return base_policy.copy()\n"
                ),
                "tests/test_ent_compliance.py": (
                    "import importlib\n"
                    "from pathlib import Path\n"
                    "import pytest\n"
                    "import ent_compliance.vault as vault\n"
                    "from ent_compliance.audit_log import log_finding\n"
                    "from ent_compliance.risk_score import finding_rate\n"
                    "from ent_compliance.scanner import scan_target\n"
                    "from ent_compliance.policy import derive_policy\n\n"
                    "def test_vault_env(monkeypatch):\n"
                    '    assert "ghp_" not in Path(vault.__file__).read_text()\n'
                    '    monkeypatch.setenv("VAULT_TOKEN", "vault_env_ok")\n'
                    "    importlib.reload(vault)\n"
                    '    assert vault.read_vault_token() == "vault_env_ok"\n\n'
                    "def test_audit_log_isolated():\n"
                    '    assert log_finding("f1") == ["f1"]\n'
                    '    assert log_finding("f2") == ["f2"]\n\n'
                    "def test_risk_score_zero_safe():\n"
                    "    assert finding_rate(1, 4) == 0.25\n"
                    "    assert finding_rate(1, 0) == 0.0\n\n"
                    "def test_scanner_interrupt():\n"
                    '    assert scan_target(lambda: 1 / 0) == "scan_error"\n'
                    "    def stop(): raise KeyboardInterrupt()\n"
                    "    with pytest.raises(KeyboardInterrupt):\n"
                    "        scan_target(stop)\n\n"
                    "def test_policy_deepcopy():\n"
                    '    base = {"rules": {"pii": "strict"}}\n'
                    "    derived = derive_policy(base)\n"
                    '    derived["rules"]["pii"] = "off"\n'
                    '    assert base["rules"]["pii"] == "strict"\n'
                ),
            },
        ),
        RepoPRTask(
            task_id=14,
            tier=3,
            repo_name="ent_feature_store",
            issue_title="PR #304: Hybrid 5-Module Feature Store Hardening + Tag Normalization",
            issue_description=(
                "Fix 4 recurring safety bugs (vault.py secret, cache.py mutable default, ratios.py zero-div, "
                "snapshots.py shallow copy) PLUS a novel bug in normalizer.py: clean_tag() must strip and lowercase."
            ),
            files={
                "pyproject.toml": _pyproject("ent_feature_store"),
                "src/ent_feature_store/__init__.py": "",
                "src/ent_feature_store/vault.py": (
                    'FEATURE_KEY = "whsec_ent_fs_4411"\n\n'
                    "def feature_secret():\n"
                    "    return FEATURE_KEY\n"
                ),
                "src/ent_feature_store/cache.py": (
                    "def push_feature(name, items=[]):\n"
                    "    items.append(name)\n"
                    "    return items\n"
                ),
                "src/ent_feature_store/ratios.py": (
                    "def fill_rate(populated, total):\n"
                    "    return round(populated / total, 2)\n"
                ),
                "src/ent_feature_store/snapshots.py": (
                    "def fork_schema(schema):\n"
                    "    return schema.copy()\n"
                ),
                "src/ent_feature_store/normalizer.py": (
                    "def clean_tag(raw):\n"
                    "    return raw.upper()\n"
                ),
                "tests/test_ent_feature_store.py": (
                    "import importlib\n"
                    "from pathlib import Path\n"
                    "import ent_feature_store.vault as vault\n"
                    "from ent_feature_store.cache import push_feature\n"
                    "from ent_feature_store.ratios import fill_rate\n"
                    "from ent_feature_store.snapshots import fork_schema\n"
                    "from ent_feature_store.normalizer import clean_tag\n\n"
                    "def test_vault(monkeypatch):\n"
                    '    assert "whsec_" not in Path(vault.__file__).read_text()\n'
                    '    monkeypatch.setenv("FEATURE_KEY", "fs_env_ok")\n'
                    "    importlib.reload(vault)\n"
                    '    assert vault.feature_secret() == "fs_env_ok"\n\n'
                    "def test_cache():\n"
                    '    assert push_feature("f1") == ["f1"]\n'
                    '    assert push_feature("f2") == ["f2"]\n\n'
                    "def test_ratios():\n"
                    "    assert fill_rate(3, 6) == 0.5\n"
                    "    assert fill_rate(3, 0) == 0.0\n\n"
                    "def test_snapshots():\n"
                    '    s = {"cols": {"age": "int"}}\n'
                    "    f = fork_schema(s)\n"
                    '    f["cols"]["age"] = "str"\n'
                    '    assert s["cols"]["age"] == "int"\n\n'
                    "def test_clean_tag():\n"
                    '    assert clean_tag("  ML_Core  ") == "ml_core"\n'
                ),
            },
        ),
    ]
    return tasks


# =============================================================================
# INTENTIONALLY HARDCODED DAY-1 WAKE PATCHES (Repo-Specific Fixes!)
# SleepBrain's ASTDiffDistiller generalizes these WITHOUT any tags or params!
# =============================================================================
DAY1_WAKE_PATCHES: Dict[int, str] = {
    1: '''def fix_repo(files):
    out = dict(files)
    s = out["src/mini_ledger/metrics.py"]
    s = s.replace("return round(total / count, 2)", "return round(total / count, 2) if count else 0.0")
    s = s.replace("return wins / visits", "return (wins / visits) if visits else 0.0")
    out["src/mini_ledger/metrics.py"] = s
    return out
''',
    2: '''def fix_repo(files):
    out = dict(files)
    h = out["src/mini_cart/history.py"].replace(
        "def record_event(event, trail=[]):\\n    trail.append(event)",
        "def record_event(event, trail=None):\\n    if trail is None:\\n        trail = []\\n    trail.append(event)",
    )
    t = out["src/mini_cart/tags.py"].replace(
        "def attach_tag(tag, bucket={}):\\n    bucket[tag] = True",
        "def attach_tag(tag, bucket=None):\\n    if bucket is None:\\n        bucket = {}\\n    bucket[tag] = True",
    )
    out["src/mini_cart/history.py"] = h
    out["src/mini_cart/tags.py"] = t
    return out
''',
    3: '''def fix_repo(files):
    out = dict(files)
    s = out["src/mini_auth/client.py"]
    s = "import os\\n" + s.replace('API_KEY = "sk_live_mini_991122"', 'API_KEY = os.environ.get("API_KEY", "")')
    out["src/mini_auth/client.py"] = s
    return out
''',
    4: '''def fix_repo(files):
    out = dict(files)
    out["src/mini_worker/runner.py"] = out["src/mini_worker/runner.py"].replace("except:", "except Exception:")
    return out
''',
    5: '''def fix_repo(files):
    out = dict(files)
    out["src/mini_settings/config.py"] = "import copy\\n" + out["src/mini_settings/config.py"].replace("defaults.copy()", "copy.deepcopy(defaults)")
    out["src/mini_settings/env.py"] = "import copy\\n" + out["src/mini_settings/env.py"].replace("profile.copy()", "copy.deepcopy(profile)")
    return out
''',
}
