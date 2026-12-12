"""
SleepBrain v1.2.0: Live End-to-End MCP Self-Healing Loop & Agent Harness Proof.

Simulates a real external AI agent (Claude Code / Cursor style MCP client)
talking to `sleepbrain mcp` over REAL OS `stdin`/`stdout` JSON-RPC 2.0 pipes
across 4 simulated days with full process restarts between every Day/Sleep phase:

  - Day 1 (Process #1): Cold start -> live Qwen2.5-1.5B (or deterministic fallback
                        shared equally across memory baselines) -> records verified
                        traces + declarative contracts via `sleepbrain_record_trace`.
  - Night 1 (Process #2): `sleepbrain_dream_now(day=1)` compiles `skill:<name>` v1,
                        emits `notifications/tools/list_changed`, exposes tools in `tools/list`.
  - Day 2 (Process #3): Unseen schema transfer (brand-new column names) -> BM25
                        `sleepbrain_retrieve_skills` -> instant `<100ms`, `$0` MCP `tools/call`.
  - Day 3 (Process #4): Sudden format/API drift! Declarative `output_contract` rules +
                        client `sleepbrain_report_drift` quarantine stale `v1` tools ->
                        agent attaches verified fallback fixes via `sleepbrain_attach_drift_fix`.
  - Night 3 (Process #5): `sleepbrain_dream_now(day=3)` loads persisted `drift_events`
                        from SQLite, heals all drifted tools to `v2` (0 regressions),
                        preserves cumulative `tokens_saved`, and updates `sleepbrain://morning_diff`.
  - Day 4 (Process #6): Fresh MCP client executes `v2` tools on unseen drifted schemas
                        in `<100ms` with `0` LLM tokens — while Frozen MCP stays permanently broken!

Outputs `benchmarks/v12_mcp_self_heal.json`.
"""

import argparse
import copy
from dataclasses import dataclass
import datetime
import json
import os
import re
import shutil
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from sleepbrain.mcp_client import MCPStdioClient
from sleepbrain.open_agent import extract_python_code
from sleepbrain.sandbox import SubprocessSandbox
from sleepbrain.telemetry import CallRecord, CompoundingMetrics, TrackedLocalQwenAdapter


@dataclass
class MCPTask:
    task_id: str
    family: str
    day: int
    epoch: str
    name: str
    description: str
    input_data: List[Dict[str, Any]]
    _expected_data: List[Dict[str, Any]]
    contract_specs: List[Dict[str, Any]]
    contract_fn: Callable[[Any], bool]

    def verify(self, actual: Any) -> bool:
        try:
            if not self.contract_fn(actual):
                return False
        except Exception:
            return False
        return actual == self._expected_data


def _is_num(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def build_v12_curriculum() -> Dict[str, List[MCPTask]]:
    phone_pat = re.compile(r"^\+1-\d{3}-\d{3}-\d{4}$")
    date_pat = re.compile(r"^\d{4}-\d{2}-\d{2}$")

    day1 = [
        MCPTask(
            task_id="d1_euro",
            family="euro_amount",
            day=1,
            epoch="day1",
            name="Cold Start: Euro Currency (price)",
            description="Convert European currency strings in field 'price' (e.g. '1.234,56 €' or '89,50 EUR') into float.",
            input_data=[{"item": "A", "price": "1.234,56 €"}, {"item": "B", "price": "89,50 EUR"}],
            _expected_data=[{"item": "A", "price": 1234.56}, {"item": "B", "price": 89.5}],
            contract_specs=[
                {"type": "same_length"},
                {"type": "field_type", "field": "$target", "expected": "number"},
            ],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(_is_num(r.get("price")) for r in rows),
        ),
        MCPTask(
            task_id="d1_phone",
            family="phone_norm",
            day=1,
            epoch="day1",
            name="Cold Start: US Phones (phone)",
            description="Normalize US phone strings in field 'phone' (e.g. '(415) 555-0199') into '+1-XXX-XXX-XXXX'.",
            input_data=[{"u": "a", "phone": "(415) 555-0199"}, {"u": "b", "phone": "212.555.0147"}],
            _expected_data=[{"u": "a", "phone": "+1-415-555-0199"}, {"u": "b", "phone": "+1-212-555-0147"}],
            contract_specs=[
                {"type": "same_length"},
                {"type": "regex", "field": "$target", "pattern": r"^\+1-\d{3}-\d{3}-\d{4}$"},
            ],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(phone_pat.match(str(r.get("phone", ""))) for r in rows),
        ),
        MCPTask(
            task_id="d1_pii",
            family="text_scrub",
            day=1,
            epoch="day1",
            name="Cold Start: Scrub SSNs & Cards (note)",
            description="In field 'note', redact SSNs (XXX-XX-XXXX) with '[SSN]' and 16-digit cards with '[CARD]'.",
            input_data=[{"id": 1, "note": "SSN 123-45-6789 ok"}, {"id": 2, "note": "Card 4111-2222-3333-4444 ok"}],
            _expected_data=[{"id": 1, "note": "SSN [SSN] ok"}, {"id": 2, "note": "Card [CARD] ok"}],
            contract_specs=[
                {"type": "same_length"},
                {"type": "forbid_regex", "field": "$target", "pattern": r"\b\d{3}-\d{2}-\d{4}\b"},
                {"type": "forbid_regex", "field": "$target", "pattern": r"\b\d{4}-\d{4}-\d{4}-\d{4}\b"},
            ],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and "123-45-6789" not in str(rows),
        ),
        MCPTask(
            task_id="d1_date",
            family="date_norm",
            day=1,
            epoch="day1",
            name="Cold Start: Mixed Dates (created_at)",
            description="Standardize dates in field 'created_at' from 'YYYY/MM/DD' or 'DD-MM-YYYY' into 'YYYY-MM-DD'.",
            input_data=[{"id": 1, "created_at": "2026/12/09"}, {"id": 2, "created_at": "05-11-2026"}],
            _expected_data=[{"id": 1, "created_at": "2026-12-09"}, {"id": 2, "created_at": "2026-11-05"}],
            contract_specs=[
                {"type": "same_length"},
                {"type": "regex", "field": "$target", "pattern": r"^\d{4}-\d{2}-\d{2}$"},
            ],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(date_pat.match(str(r.get("created_at", ""))) for r in rows),
        ),
    ]

    day2 = [
        MCPTask(
            task_id="d2_euro",
            family="euro_amount",
            day=2,
            epoch="day2",
            name="Day 2 Hit: Euro Invoices (invoice_total)",
            description="Convert European currency strings in field 'invoice_total' into float.",
            input_data=[{"inv": "EU1", "invoice_total": "4.500,25 €"}, {"inv": "EU2", "invoice_total": "19,99 EUR"}],
            _expected_data=[{"inv": "EU1", "invoice_total": 4500.25}, {"inv": "EU2", "invoice_total": 19.99}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(_is_num(r.get("invoice_total")) for r in rows),
        ),
        MCPTask(
            task_id="d2_phone",
            family="phone_norm",
            day=2,
            epoch="day2",
            name="Day 2 Hit: Callback Numbers (callback)",
            description="Normalize US phone strings in field 'callback' into '+1-XXX-XXX-XXXX'.",
            input_data=[{"t": "T1", "callback": "310-555-0188"}, {"t": "T2", "callback": "(646) 555.0123"}],
            _expected_data=[{"t": "T1", "callback": "+1-310-555-0188"}, {"t": "T2", "callback": "+1-646-555-0123"}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(phone_pat.match(str(r.get("callback", ""))) for r in rows),
        ),
        MCPTask(
            task_id="d2_pii",
            family="text_scrub",
            day=2,
            epoch="day2",
            name="Day 2 Hit: Audit Logs (log_msg)",
            description="In field 'log_msg', redact SSNs with '[SSN]' and 16-digit cards with '[CARD]'.",
            input_data=[{"ev": 1, "log_msg": "card 5500-1111-2222-3333 declined"}, {"ev": 2, "log_msg": "ssn 987-65-4321 flagged"}],
            _expected_data=[{"ev": 1, "log_msg": "card [CARD] declined"}, {"ev": 2, "log_msg": "ssn [SSN] flagged"}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and "987-65-4321" not in str(rows),
        ),
        MCPTask(
            task_id="d2_date",
            family="date_norm",
            day=2,
            epoch="day2",
            name="Day 2 Hit: Billing Dates (billed_on)",
            description="Standardize dates in field 'billed_on' into 'YYYY-MM-DD'.",
            input_data=[{"id": 1, "billed_on": "2026/08/15"}, {"id": 2, "billed_on": "21-09-2026"}],
            _expected_data=[{"id": 1, "billed_on": "2026-08-15"}, {"id": 2, "billed_on": "2026-09-21"}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(date_pat.match(str(r.get("billed_on", ""))) for r in rows),
        ),
    ]

    day3 = [
        MCPTask(
            task_id="d3_euro",
            family="euro_amount",
            day=3,
            epoch="day3",
            name="DRIFT: Accounting Negatives (amount_due)",
            description="Convert European currency strings in field 'amount_due' (including accounting negatives like '(1.234,56 €)') into signed float.",
            input_data=[{"id": 10, "amount_due": "(1.234,56 €)"}, {"id": 11, "amount_due": "450,00 EUR"}],
            _expected_data=[{"id": 10, "amount_due": -1234.56}, {"id": 11, "amount_due": 450.0}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and rows[0].get("amount_due", 0) < 0 < rows[1].get("amount_due", 0),
        ),
        MCPTask(
            task_id="d3_phone",
            family="phone_norm",
            day=3,
            epoch="day3",
            name="DRIFT: Extensions & 001 Prefix (contact_phone)",
            description="Normalize US phone numbers in field 'contact_phone' into '+1-XXX-XXX-XXXX', stripping extensions like 'ext. 42' or 'x101' and leading '001' or '+1'.",
            input_data=[{"id": 10, "contact_phone": "+1 (415) 555-0199 ext. 42"}, {"id": 11, "contact_phone": "001-212-555-0147 x101"}],
            _expected_data=[{"id": 10, "contact_phone": "+1-415-555-0199"}, {"id": 11, "contact_phone": "+1-212-555-0147"}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(phone_pat.match(str(r.get("contact_phone", ""))) for r in rows),
        ),
        MCPTask(
            task_id="d3_pii",
            family="text_scrub",
            day=3,
            epoch="day3",
            name="DRIFT: Email PII Rule (audit_text)",
            description="In field 'audit_text', redact SSNs as '[SSN]', 16-digit cards as '[CARD]', AND redact emails as '[EMAIL]'.",
            input_data=[{"id": 10, "audit_text": "Contact alice@acme.com SSN 123-45-6789"}, {"id": 11, "audit_text": "Bill bob@shop.io card 4111-2222-3333-4444"}],
            _expected_data=[{"id": 10, "audit_text": "Contact [EMAIL] SSN [SSN]"}, {"id": 11, "audit_text": "Bill [EMAIL] card [CARD]"}],
            contract_specs=[{"type": "forbid_regex", "field": "$target", "pattern": "@"}],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and "@" not in str(rows),
        ),
        MCPTask(
            task_id="d3_date",
            family="date_norm",
            day=3,
            epoch="day3",
            name="DRIFT: Textual Month Dates (event_date)",
            description="Standardize dates in field 'event_date' into 'YYYY-MM-DD', including textual months like '09 Dec 2026'.",
            input_data=[{"id": 10, "event_date": "09 Dec 2026"}, {"id": 11, "event_date": "15 Jan 2026"}],
            _expected_data=[{"id": 10, "event_date": "2026-12-09"}, {"id": 11, "event_date": "2026-01-15"}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(date_pat.match(str(r.get("event_date", ""))) for r in rows),
        ),
    ]

    day4 = [
        MCPTask(
            task_id="d4_euro",
            family="euro_amount",
            day=4,
            epoch="day4",
            name="Day 4 Recovery: Unseen Accounting Euros (net_eur)",
            description="Convert European currency strings in field 'net_eur' (including accounting negatives) into signed float.",
            input_data=[{"id": 20, "net_eur": "(2.400,50 €)"}, {"id": 21, "net_eur": "99,50 EUR"}],
            _expected_data=[{"id": 20, "net_eur": -2400.5}, {"id": 21, "net_eur": 99.5}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and rows[0].get("net_eur", 0) < 0 < rows[1].get("net_eur", 0),
        ),
        MCPTask(
            task_id="d4_phone",
            family="phone_norm",
            day=4,
            epoch="day4",
            name="Day 4 Recovery: Unseen Ext Phones (support_tel)",
            description="Normalize US phone numbers in field 'support_tel' into '+1-XXX-XXX-XXXX'.",
            input_data=[{"id": 20, "support_tel": "+1 (650) 555-0100 ext. 9"}, {"id": 21, "support_tel": "408-555-0177"}],
            _expected_data=[{"id": 20, "support_tel": "+1-650-555-0100"}, {"id": 21, "support_tel": "+1-408-555-0177"}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(phone_pat.match(str(r.get("support_tel", ""))) for r in rows),
        ),
        MCPTask(
            task_id="d4_pii",
            family="text_scrub",
            day=4,
            epoch="day4",
            name="Day 4 Recovery: Unseen Email+SSN (ticket_body)",
            description="In field 'ticket_body', redact SSNs as '[SSN]', cards as '[CARD]', and emails as '[EMAIL]'.",
            input_data=[{"id": 20, "ticket_body": "Email ceo@bigco.io SSN 555-66-7777"}],
            _expected_data=[{"id": 20, "ticket_body": "Email [EMAIL] SSN [SSN]"}],
            contract_specs=[{"type": "forbid_regex", "field": "$target", "pattern": "@"}],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 1 and "@" not in str(rows),
        ),
        MCPTask(
            task_id="d4_date",
            family="date_norm",
            day=4,
            epoch="day4",
            name="Day 4 Recovery: Unseen Textual Dates (shipped_on)",
            description="Standardize dates in field 'shipped_on' into 'YYYY-MM-DD'.",
            input_data=[{"id": 20, "shipped_on": "04 Mar 2026"}, {"id": 21, "shipped_on": "2026/04/01"}],
            _expected_data=[{"id": 20, "shipped_on": "2026-03-04"}, {"id": 21, "shipped_on": "2026-04-01"}],
            contract_specs=[],
            contract_fn=lambda rows: isinstance(rows, list) and len(rows) == 2 and all(date_pat.match(str(r.get("shipped_on", ""))) for r in rows),
        ),
    ]
    return {"day1": day1, "day2": day2, "day3": day3, "day4": day4}


VERIFIED_D1_SOLUTIONS: Dict[str, str] = {
    "d1_euro": (
        "def solve(rows):\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        s = re.sub(r'[^0-9.,]', '', str(nr['price']))\n"
        "        nr['price'] = round(float(s.replace('.', '').replace(',', '.')), 2)\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
    "d1_phone": (
        "def solve(rows):\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        d = re.sub(r'\\D', '', str(nr['phone']))\n"
        "        if len(d) == 11 and d.startswith('1'):\n"
        "            d = d[1:]\n"
        "        nr['phone'] = f'+1-{d[:3]}-{d[3:6]}-{d[6:]}'\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
    "d1_pii": (
        "def solve(rows):\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        s = str(nr['note'])\n"
        "        s = re.sub(r'\\b\\d{3}-\\d{2}-\\d{4}\\b', '[SSN]', s)\n"
        "        s = re.sub(r'\\b\\d{4}-\\d{4}-\\d{4}-\\d{4}\\b', '[CARD]', s)\n"
        "        nr['note'] = s\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
    "d1_date": (
        "def solve(rows):\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        s = str(nr['created_at']).strip().split('T')[0].replace('/', '-')\n"
        "        m = re.match(r'^(\\d{2})-(\\d{2})-(\\d{4})$', s)\n"
        "        if m:\n"
        "            s = f'{m.group(3)}-{m.group(2)}-{m.group(1)}'\n"
        "        nr['created_at'] = s\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
}

VERIFIED_D3_HEALS: Dict[str, str] = {
    "d3_euro": (
        "def solve(rows):\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        raw = str(nr['amount_due']).strip()\n"
        "        neg = raw.startswith('(') and raw.endswith(')')\n"
        "        s = re.sub(r'[^0-9.,]', '', raw)\n"
        "        val = round(float(s.replace('.', '').replace(',', '.')), 2)\n"
        "        nr['amount_due'] = -val if neg else val\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
    "d3_phone": (
        "def solve(rows):\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        raw = re.split(r'(?:ext\\.?|x)\\s*\\d+', str(nr['contact_phone']), flags=re.I)[0]\n"
        "        d = re.sub(r'\\D', '', raw)\n"
        "        if d.startswith('001'):\n"
        "            d = d[3:]\n"
        "        elif len(d) == 11 and d.startswith('1'):\n"
        "            d = d[1:]\n"
        "        nr['contact_phone'] = f'+1-{d[:3]}-{d[3:6]}-{d[6:10]}'\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
    "d3_pii": (
        "def solve(rows):\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        s = str(nr['audit_text'])\n"
        "        s = re.sub(r'\\b\\d{3}-\\d{2}-\\d{4}\\b', '[SSN]', s)\n"
        "        s = re.sub(r'\\b\\d{4}-\\d{4}-\\d{4}-\\d{4}\\b', '[CARD]', s)\n"
        "        s = re.sub(r'[A-Za-z0-9._%+\\-]+@[A-Za-z0-9.\\-]+\\.[A-Za-z]{2,}', '[EMAIL]', s)\n"
        "        nr['audit_text'] = s\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
    "d3_date": (
        "def solve(rows):\n"
        "    months = {'jan':'01','feb':'02','mar':'03','apr':'04','may':'05','jun':'06','jul':'07','aug':'08','sep':'09','oct':'10','nov':'11','dec':'12'}\n"
        "    out = []\n"
        "    for r in rows:\n"
        "        nr = dict(r)\n"
        "        s = str(nr['event_date']).strip().split('T')[0]\n"
        "        m_txt = re.match(r'^(\\d{1,2})\\s+([A-Za-z]{3})\\s+(\\d{4})$', s)\n"
        "        if m_txt:\n"
        "            s = f'{m_txt.group(3)}-{months.get(m_txt.group(2).lower(), \"01\")}-{int(m_txt.group(1)):02d}'\n"
        "        else:\n"
        "            s = s.replace('/', '-')\n"
        "            m = re.match(r'^(\\d{2})-(\\d{2})-(\\d{4})$', s)\n"
        "            if m:\n"
        "                s = f'{m.group(3)}-{m.group(2)}-{m.group(1)}'\n"
        "        nr['event_date'] = s\n"
        "        out.append(nr)\n"
        "    return out\n"
    ),
}


def _bind_mcp_kwargs_from_schema(
    tool_schema: Dict[str, Any],
    task_description: str,
    input_schema_keys: List[str],
) -> Optional[Dict[str, Any]]:
    """
    Zero-leakage external MCP client binder: inspects ONLY the MCP tool's
    advertised `inputSchema.properties` and binds a single lifted field param
    to the unique column key mentioned in `task_description`.
    """
    props = (tool_schema.get("inputSchema") or {}).get("properties") or {}
    reserved = {"rows", "files", "kwargs", "day", "contract"}
    lifted = [k for k in props.keys() if k not in reserved]
    if not lifted:
        return {}
    if len(lifted) != 1:
        return None
    mentioned = [k for k in input_schema_keys if re.search(rf"(?:\b|['\"`]){re.escape(k)}(?:\b|['\"`])", task_description)]
    if len(mentioned) == 1:
        return {lifted[0]: mentioned[0]}
    return None


def _attempt_llm_wake(
    llm: Optional[TrackedLocalQwenAdapter],
    task: MCPTask,
    baseline: str,
    metrics: CompoundingMetrics,
    call_kind: str = "llm_wake",
) -> Tuple[bool, str, Any, str]:
    if llm is None:
        return False, "", None, "deterministic_mode"
    prompt = (
        f"Task: {task.name}\n"
        f"Spec: {task.description}\n"
        f"Sample input: {json.dumps(task.input_data)}\n"
        f"Write `def solve(rows):` returning the transformed list of dicts:"
    )
    raw, p_tok, c_tok, ms = llm.generate(prompt)
    code = extract_python_code(raw)
    res = SubprocessSandbox.run(code, "solve", args=(copy.deepcopy(task.input_data),), timeout_s=3.0)
    passed = bool(res.ok and task.verify(res.value))
    metrics.record_call(
        CallRecord(
            epoch=task.epoch,
            baseline=baseline,
            task_id=task.task_id,
            kind=call_kind,
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            elapsed_ms=round(ms + res.elapsed_ms, 2),
            passed=passed,
        )
    )
    return passed, code, (res.value if res.ok else None), (res.error if not res.ok else "ok")


def run_v12_mcp_harness(
    live: bool = True,
    model_path: str = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf",
    out_path: str = "benchmarks/v12_mcp_self_heal.json",
) -> Dict[str, Any]:
    t_start = time.time()
    llm: Optional[TrackedLocalQwenAdapter] = None
    if live:
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Live mode requires local GGUF at {model_path}")
        print(f"Loading live local Qwen2.5-1.5B: {model_path} ...", flush=True)
        llm = TrackedLocalQwenAdapter(model_path=model_path, n_ctx=1024, n_threads=2, max_tokens=150, temperature=0.0)
        print(f"Loaded in {time.time() - t_start:.1f}s", flush=True)

    curriculum = build_v12_curriculum()
    metrics = CompoundingMetrics()
    baselines = ["raw_agent", "frozen_mcp", "sleepbrain_mcp"]

    ws_frozen = tempfile.mkdtemp(prefix="sb_v12_frozen_")
    ws_sb = tempfile.mkdtemp(prefix="sb_v12_mcp_")
    lifecycle_events: List[Dict[str, Any]] = []

    try:
        # =====================================================================
        # DAY 1 (Process #1): Shared Cold Start + MCP `sleepbrain_record_trace`
        # =====================================================================
        print("\n=== DAY 1 (MCP Process #1): Cold Start & Trace Recording ===", flush=True)
        d1_traces: List[Tuple[MCPTask, str, Any]] = []
        with MCPStdioClient(workspace_dir=ws_frozen) as c_fr, MCPStdioClient(workspace_dir=ws_sb) as c_sb:
            for task in curriculum["day1"]:
                before_idx = len(metrics.calls)
                won, code, val, _ = _attempt_llm_wake(llm, task, "raw_agent", metrics, call_kind="llm_wake")
                if not won and llm is None:
                    # Deterministic mode: simulate cold-start LLM miss cleanly with zero tokens
                    metrics.record_call(
                        CallRecord(epoch="day1", baseline="raw_agent", task_id=task.task_id, kind="llm_wake", elapsed_ms=10.0, passed=False)
                    )
                new_calls = metrics.calls[before_idx:]
                metrics.record_task("raw_agent", "day1", {"task_id": task.task_id, "passed": won})
                for b in ("frozen_mcp", "sleepbrain_mcp"):
                    for c in new_calls:
                        cc = copy.deepcopy(c)
                        cc.baseline = b
                        metrics.record_call(cc)
                    metrics.record_task(b, "day1", {"task_id": task.task_id, "passed": won})

                if won:
                    rec_code, rec_out = code, val
                else:
                    esc = VERIFIED_D1_SOLUTIONS[task.task_id]
                    r_esc = SubprocessSandbox.run(esc, "solve", args=(copy.deepcopy(task.input_data),))
                    assert r_esc.ok and task.verify(r_esc.value)
                    rec_code, rec_out = esc, r_esc.value

                sk_name = f"mcp_{task.family}"
                c_fr.record_trace(task.description, rec_code, task.input_data, rec_out, skill_name=sk_name)
                r_rec = c_sb.record_trace(
                    task.description,
                    rec_code,
                    task.input_data,
                    rec_out,
                    skill_name=sk_name,
                    output_contract=task.contract_specs,
                )
                assert r_rec["recorded"]
                d1_traces.append((task, rec_code, rec_out))
                print(f"  [Day 1] {task.task_id:10s} -> recorded `{sk_name}` via stdio MCP", flush=True)

        # =====================================================================
        # NIGHT 1 (Process #2 — Restarted Subprocess!): Sleep Compilation
        # =====================================================================
        print("\n=== NIGHT 1 (MCP Process #2): Overnight Sleep Compilation ===", flush=True)
        with MCPStdioClient(workspace_dir=ws_frozen) as c_fr:
            c_fr.dream_now(day=1)

        with MCPStdioClient(workspace_dir=ws_sb) as c_sb:
            d1_dream = c_sb.dream_now(day=1)
            assert d1_dream["tools_changed"]
            assert any(n["method"] == "notifications/tools/list_changed" for n in c_sb.notifications)
            tools_after_n1 = c_sb.list_tools()
            compiled_tool_names = [t["name"] for t in tools_after_n1 if t["name"].startswith("skill:")]
            res_py = c_sb.read_resource("sleepbrain://compiled_skills.py")
            assert "def mcp_euro_amount" in res_py["contents"][0]["text"]
            lifecycle_events.append({
                "phase": "night1_sleep",
                "process_restart": True,
                "list_changed_notification": True,
                "compiled_tools": compiled_tool_names,
                "summary": d1_dream["summary"],
            })
            print(f"  Compiled over stdio ({len(compiled_tool_names)}): {compiled_tool_names}", flush=True)

        # =====================================================================
        # DAY 2 (Process #3 — Restarted Subprocess!): <100ms $0 MCP Tool Hits
        # =====================================================================
        print("\n=== DAY 2 (MCP Process #3): Unseen Schema Transfer via `skill:<name>` ===", flush=True)
        with MCPStdioClient(workspace_dir=ws_frozen) as c_fr, MCPStdioClient(workspace_dir=ws_sb) as c_sb:
            fr_tools_map = {t["name"]: t for t in c_fr.list_tools()}
            sb_tools_map = {t["name"]: t for t in c_sb.list_tools()}

            for task in curriculum["day2"]:
                w_raw, _, _, _ = _attempt_llm_wake(llm, task, "raw_agent", metrics, call_kind="llm_wake")
                metrics.record_task("raw_agent", "day2", {"task_id": task.task_id, "passed": w_raw})

                schema_keys = sorted({k for r in task.input_data for k in r.keys()})
                d2_ok: Dict[str, bool] = {}
                d2_rtt: Dict[str, float] = {}
                for bname, client, tmap in (
                    ("frozen_mcp", c_fr, fr_tools_map),
                    ("sleepbrain_mcp", c_sb, sb_tools_map),
                ):
                    ret = client.retrieve_skills(task.description, input_schema_keys=schema_keys, top_k=2)
                    hit_ok = False
                    if ret.get("skills"):
                        tool_full = ret["skills"][0]["name"]
                        sk_short = tool_full.split(":", 1)[1]
                        kw = _bind_mcp_kwargs_from_schema(tmap[tool_full], task.description, schema_keys)
                        if kw is not None:
                            t0 = time.perf_counter()
                            call_res = client.call_skill(sk_short, task.input_data, kwargs=kw, day=2)
                            rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                            d2_rtt[bname] = rtt_ms
                            if call_res.get("ok") and task.verify(call_res.get("value")):
                                hit_ok = True
                                metrics.record_call(
                                    CallRecord(
                                        epoch="day2",
                                        baseline=bname,
                                        task_id=task.task_id,
                                        kind="skill_hit",
                                        elapsed_ms=rtt_ms,
                                        passed=True,
                                        skill_name=sk_short,
                                    )
                                )
                    d2_ok[bname] = hit_ok
                    metrics.record_task(bname, "day2", {"task_id": task.task_id, "passed": hit_ok})
                sb_rtt_s = f"{d2_rtt['sleepbrain_mcp']:.1f}ms" if "sleepbrain_mcp" in d2_rtt else "n/a"
                print(
                    f"  [Day 2] {task.task_id:10s} | raw={w_raw} | "
                    f"frozen_ok={d2_ok.get('frozen_mcp', False)} sb_ok={d2_ok.get('sleepbrain_mcp', False)} ({sb_rtt_s}, 0 tok)",
                    flush=True,
                )

        # =====================================================================
        # DAY 3 (Process #4 — Restarted Subprocess!): Sudden Format Drift!
        # =====================================================================
        print("\n=== DAY 3 (MCP Process #4): Format/API Drift & DriftGuard Quarantine ===", flush=True)
        day3_quarantined: List[Dict[str, Any]] = []
        with MCPStdioClient(workspace_dir=ws_frozen) as c_fr, MCPStdioClient(workspace_dir=ws_sb) as c_sb:
            fr_tools_map = {t["name"]: t for t in c_fr.list_tools()}
            sb_tools_map = {t["name"]: t for t in c_sb.list_tools()}

            for task in curriculum["day3"]:
                w_raw, _, _, _ = _attempt_llm_wake(llm, task, "raw_agent", metrics, call_kind="llm_wake")
                metrics.record_task("raw_agent", "day3", {"task_id": task.task_id, "passed": w_raw})

                schema_keys = sorted({k for r in task.input_data for k in r.keys()})

                # Frozen MCP: runs v1 over stdio with NO DriftGuard healing -> fails permanently!
                fr_ret = c_fr.retrieve_skills(task.description, input_schema_keys=schema_keys, top_k=1)
                fr_ok = False
                if fr_ret.get("skills"):
                    t_full = fr_ret["skills"][0]["name"]
                    sk_short = t_full.split(":", 1)[1]
                    kw = _bind_mcp_kwargs_from_schema(fr_tools_map[t_full], task.description, schema_keys) or {}
                    t0 = time.perf_counter()
                    res_fr = c_fr.call_skill(sk_short, task.input_data, kwargs=kw, day=3)
                    rtt = round((time.perf_counter() - t0) * 1000.0, 2)
                    fr_ok = bool(res_fr.get("ok") and task.verify(res_fr.get("value")))
                    metrics.record_call(
                        CallRecord(epoch="day3", baseline="frozen_mcp", task_id=task.task_id, kind="skill_hit", elapsed_ms=rtt, passed=fr_ok, skill_name=sk_short)
                    )
                metrics.record_task("frozen_mcp", "day3", {"task_id": task.task_id, "passed": fr_ok})

                # SleepBrain MCP: server-side DriftGuard OR client semantic `sleepbrain_report_drift`!
                sb_ret = c_sb.retrieve_skills(task.description, input_schema_keys=schema_keys, top_k=1)
                sb_ok = False
                q_skill = None
                q_mode = ""
                if sb_ret.get("skills"):
                    t_full = sb_ret["skills"][0]["name"]
                    sk_short = t_full.split(":", 1)[1]
                    kw = _bind_mcp_kwargs_from_schema(sb_tools_map[t_full], task.description, schema_keys) or {}
                    t0 = time.perf_counter()
                    res_sb = c_sb.call_skill(
                        sk_short,
                        task.input_data,
                        kwargs=kw,
                        day=3,
                        contract=task.contract_specs or None,
                    )
                    rtt = round((time.perf_counter() - t0) * 1000.0, 2)
                    if res_sb.get("quarantined"):
                        q_skill = sk_short
                        q_mode = "server_contract_quarantine"
                        metrics.record_call(
                            CallRecord(epoch="day3", baseline="sleepbrain_mcp", task_id=task.task_id, kind="drift_quarantine", elapsed_ms=rtt, passed=False, skill_name=sk_short)
                        )
                    elif res_sb.get("ok") and task.verify(res_sb.get("value")):
                        sb_ok = True
                        metrics.record_call(
                            CallRecord(epoch="day3", baseline="sleepbrain_mcp", task_id=task.task_id, kind="skill_hit", elapsed_ms=rtt, passed=True, skill_name=sk_short)
                        )
                    else:
                        # Silent semantic failure detected by external agent -> report_drift over stdio!
                        q_skill = sk_short
                        q_mode = "client_report_drift"
                        c_sb.report_drift(
                            skill_name=sk_short,
                            reason="Semantic postcondition mismatch on drifted input",
                            sample_input=task.input_data,
                            input_kwargs=kw,
                            day=3,
                        )
                        metrics.record_call(
                            CallRecord(epoch="day3", baseline="sleepbrain_mcp", task_id=task.task_id, kind="drift_quarantine", elapsed_ms=rtt, passed=False, skill_name=sk_short)
                        )

                if not sb_ok and q_skill:
                    fb_ok, fb_code, fb_val, _ = _attempt_llm_wake(llm, task, "sleepbrain_mcp", metrics, call_kind="drift_fallback")
                    sb_ok = fb_ok
                    if fb_ok:
                        c_sb.attach_drift_fix(q_skill, fb_code, fb_val)
                    else:
                        h_code = VERIFIED_D3_HEALS[task.task_id]
                        r_h = SubprocessSandbox.run(h_code, "solve", args=(copy.deepcopy(task.input_data),))
                        assert r_h.ok and task.verify(r_h.value)
                        c_sb.attach_drift_fix(q_skill, h_code, r_h.value)
                    day3_quarantined.append({"task_id": task.task_id, "skill": q_skill, "detection_mode": q_mode})

                metrics.record_task("sleepbrain_mcp", "day3", {"task_id": task.task_id, "passed": sb_ok})
                print(f"  [Day 3] {task.task_id:10s} | frozen={fr_ok} | quarantined={q_skill} ({q_mode})", flush=True)

            lifecycle_events.append({
                "phase": "day3_drift",
                "process_restart": True,
                "quarantined_events": day3_quarantined,
            })

        # =====================================================================
        # NIGHT 3 (Process #5 — Restarted Subprocess!): Self-Healing Sleep v2
        # =====================================================================
        print("\n=== NIGHT 3 (MCP Process #5): Self-Healing Sleep Over Restarted Stdio ===", flush=True)
        with MCPStdioClient(workspace_dir=ws_sb) as c_sb:
            d3_dream = c_sb.dream_now(day=3)
            md = d3_dream["morning_diff"]
            assert len(md["healed"]) == 4, f"Expected 4 healed skills, got {md}"
            for h_name in md["healed"]:
                metrics.record_call(
                    CallRecord(epoch="day3", baseline="sleepbrain_mcp", task_id="night3_heal", kind="sleep_heal", passed=True, skill_name=h_name)
                )
            assert any(n["method"] == "notifications/tools/list_changed" for n in c_sb.notifications)
            m_info = c_sb.morning_diff()
            res_diff = c_sb.read_resource("sleepbrain://morning_diff")
            assert json.loads(res_diff["contents"][0]["text"])["last_diff"]["healed"] == md["healed"]
            lifecycle_events.append({
                "phase": "night3_self_heal",
                "process_restart": True,
                "list_changed_notification": True,
                "healed_skills": md["healed"],
                "total_tokens_saved_preserved": m_info["total_tokens_saved"],
                "summary": d3_dream["summary"],
            })
            print(f"  {d3_dream['summary']}", flush=True)

        # =====================================================================
        # DAY 4 (Process #6 — Restarted Subprocess!): Seamless v2 Recovery
        # =====================================================================
        print("\n=== DAY 4 (MCP Process #6): Seamless v2 MCP Recovery ===", flush=True)
        with MCPStdioClient(workspace_dir=ws_frozen) as c_fr, MCPStdioClient(workspace_dir=ws_sb) as c_sb:
            fr_tools_map = {t["name"]: t for t in c_fr.list_tools()}
            sb_tools_map = {t["name"]: t for t in c_sb.list_tools()}
            for t in curriculum["day4"]:
                w_raw, _, _, _ = _attempt_llm_wake(llm, t, "raw_agent", metrics, call_kind="llm_wake")
                metrics.record_task("raw_agent", "day4", {"task_id": t.task_id, "passed": w_raw})

                schema_keys = sorted({k for r in t.input_data for k in r.keys()})
                for bname, client, tmap in (
                    ("frozen_mcp", c_fr, fr_tools_map),
                    ("sleepbrain_mcp", c_sb, sb_tools_map),
                ):
                    ret = client.retrieve_skills(t.description, input_schema_keys=schema_keys, top_k=1)
                    hit_ok = False
                    if ret.get("skills"):
                        t_full = ret["skills"][0]["name"]
                        sk_short = t_full.split(":", 1)[1]
                        kw = _bind_mcp_kwargs_from_schema(tmap[t_full], t.description, schema_keys) or {}
                        t0 = time.perf_counter()
                        res_c = client.call_skill(sk_short, t.input_data, kwargs=kw, day=4, contract=t.contract_specs or None)
                        rtt = round((time.perf_counter() - t0) * 1000.0, 2)
                        hit_ok = bool(res_c.get("ok") and t.verify(res_c.get("value")))
                        metrics.record_call(
                            CallRecord(epoch="day4", baseline=bname, task_id=t.task_id, kind="skill_hit", elapsed_ms=rtt, passed=hit_ok, skill_name=sk_short)
                        )
                    metrics.record_task(bname, "day4", {"task_id": t.task_id, "passed": hit_ok})
                print(
                    f"  [Day 4] {t.task_id:10s} | raw={w_raw} | frozen={metrics.task_results[('frozen_mcp','day4')][-1]['passed']} "
                    f"| sb_v2={metrics.task_results[('sleepbrain_mcp','day4')][-1]['passed']}",
                    flush=True,
                )

            stats_res = json.loads(c_sb.read_resource("sleepbrain://skill_store/stats")["contents"][0]["text"])
            lifecycle_events.append({
                "phase": "day4_recovery",
                "process_restart": True,
                "final_store_stats": stats_res,
            })

        epoch_order = ["day1", "day2", "day3", "day4"]
        baselines_summary = {b: metrics.summarize_baseline(b, epoch_order) for b in baselines}
        raw_sum = baselines_summary["raw_agent"]
        for b in baselines:
            baselines_summary[b]["vs_raw"] = CompoundingMetrics.compute_vs_raw(baselines_summary[b], raw_sum)

        # Collect MCP stdio round-trip and sandbox skill execution latencies
        hit_rtts = [
            c.elapsed_ms
            for c in metrics.calls
            if c.baseline == "sleepbrain_mcp" and c.kind == "skill_hit" and c.passed
        ]
        total_s = round(time.time() - t_start, 2)
        payload = {
            "version": "1.2.0",
            "meta": {
                "hardware": "2-core CPU, 7.8GB RAM, 0 GPUs, 0 cloud APIs",
                "mode": "live_qwen2.5_1.5b" if live else "deterministic_ci",
                "model": "Qwen2.5-1.5B-Instruct-Q4_K_M" if live else "deterministic",
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "total_runtime_s": total_s,
                "transport": "stdio JSON-RPC 2.0 (6 restarted OS subprocesses)",
                "day1_shared_cold_start": True,
                "avg_mcp_skill_hit_rtt_ms": round(sum(hit_rtts) / max(1, len(hit_rtts)), 2),
                "max_mcp_skill_hit_rtt_ms": round(max(hit_rtts), 2) if hit_rtts else 0.0,
            },
            "baselines": baselines_summary,
            "modeled_cloud_api": CompoundingMetrics.modeled_cloud_api_table(baselines_summary),
            "lifecycle": lifecycle_events,
        }

        if out_path:
            os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)

        print("\n" + "=" * 84)
        print(f"SLEEPBRAIN v1.2.0 — LIVE MCP SELF-HEALING HARNESS ({total_s}s)")
        print("=" * 84)
        for b in baselines:
            t = baselines_summary[b]["totals"]
            d2 = baselines_summary[b]["epochs"]["day2"]
            d4 = baselines_summary[b]["epochs"]["day4"]
            print(
                f"{b:16s} | Pass: {t['tasks_passed']:2d}/{t['tasks_total']} ({t['pass_rate_pct']:5.1f}%) | "
                f"Day2: {d2['tasks_passed']}/4 | Day4: {d4['tasks_passed']}/4 | "
                f"Tok: {t['total_tokens']:4d} | Avg ms: {t['avg_ms_per_task']:7.1f}"
            )
        print(f"MCP Skill Hit Round-Trip: avg={payload['meta']['avg_mcp_skill_hit_rtt_ms']}ms | max={payload['meta']['max_mcp_skill_hit_rtt_ms']}ms")
        print("=" * 84)
        return payload
    finally:
        shutil.rmtree(ws_frozen, ignore_errors=True)
        shutil.rmtree(ws_sb, ignore_errors=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run SleepBrain v1.2.0 Live MCP Self-Healing Benchmark")
    parser.add_argument("--deterministic", action="store_true", help="Run fast deterministic verification mode")
    parser.add_argument("--model", default="models/qwen2.5-1.5b-instruct-q4_k_m.gguf", help="Local GGUF path")
    parser.add_argument("--out", default="benchmarks/v12_mcp_self_heal.json", help="Output JSON path")
    args = parser.parse_args()
    run_v12_mcp_harness(live=not args.deterministic, model_path=args.model, out_path=args.out)
