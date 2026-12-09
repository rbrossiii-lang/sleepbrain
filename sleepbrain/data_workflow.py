"""
SleepBrain v6: Real-World Compounding Data & Software Skill Compiler.

Moves off abstract grids onto real messy business data pipelines (invoices,
CRM contacts, e-commerce orders, revenue rollups).

Basic low-level data primitives (9 atomic operations):
  - TRIM_SPACES     : strip messy whitespace from all string fields
  - DEDUP_ROWS      : remove duplicate records by 'id'
  - FILTER_VALID    : drop rows with missing/invalid/negative amounts or empty keys
  - PARSE_CURRENCY  : convert messy strings ('$1,250.50', 'USD 40') -> float
  - NORMALIZE_EMAIL : lowercase and clean email strings
  - PARSE_DATE      : standardize dates ('12/08/26', 'Dec 8, 2026') -> 'YYYY-MM-DD'
  - COMPUTE_TAX     : compute total_with_tax = round(amount * 1.08, 2)
  - GROUP_SUM       : aggregate sum of numeric field by 'group'
  - SORT_DESC       : sort records descending by primary numeric value

During offline Sleep, SleepBrain v6:
  1. Mines recurring multi-step pipeline patterns across real jobs.
  2. Verifies every candidate skill in a sandbox on real past datasets (0 hallucinations).
  3. Stacks Depth-2 & Depth-3 composite skills on top of Depth-1 skills (true compounding!).
  4. Exports REAL, RUNNABLE PYTHON FUNCTIONS to `compiled_tools.py`!
"""

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import json
import re


DATA_PRIMITIVES = (
    "TRIM_SPACES",
    "DEDUP_ROWS",
    "FILTER_VALID",
    "PARSE_CURRENCY",
    "NORMALIZE_EMAIL",
    "PARSE_DATE",
    "COMPUTE_TAX",
    "GROUP_SUM",
    "SORT_DESC",
)


# =============================================================================
# REAL DATA TRANSFORMATION PRIMITIVES
# =============================================================================
def _op_trim_spaces(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = {}
        for k, v in r.items():
            nr[k] = v.strip() if isinstance(v, str) else v
        out.append(nr)
    return out


def _op_dedup_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out = []
    for r in rows:
        key = r.get("id", json.dumps(r, sort_keys=True))
        if key not in seen:
            seen.add(key)
            out.append(dict(r))
    return out


def _op_parse_currency(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        if "amount" in nr and isinstance(nr["amount"], str):
            s = re.sub(r"[^0-9.\-]", "", nr["amount"])
            try:
                nr["amount"] = round(float(s), 2) if s not in ("", "-", ".") else None
            except ValueError:
                nr["amount"] = None
        out.append(nr)
    return out


def _op_filter_valid(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        if "amount" in r:
            amt = r["amount"]
            if amt is None or (isinstance(amt, (int, float)) and amt <= 0):
                continue
            if isinstance(amt, str) and amt.strip() == "":
                continue
        if "email" in r and (not r["email"] or "@" not in str(r["email"])):
            continue
        out.append(dict(r))
    return out


def _op_normalize_email(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        if "email" in nr and isinstance(nr["email"], str):
            nr["email"] = nr["email"].strip().lower().replace(" ", "")
        out.append(nr)
    return out


MONTH_MAP = {
    "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05", "jun": "06",
    "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
}


def _op_parse_date(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        if "date" in nr and isinstance(nr["date"], str):
            s = nr["date"].strip()
            m1 = re.match(r"^(\d{2})/(\d{2})/(\d{2})$", s)
            m2 = re.match(r"^([A-Za-z]{3})\s+(\d{1,2}),\s*(\d{4})$", s)
            if m1:
                mm, dd, yy = m1.groups()
                nr["date"] = f"20{yy}-{mm}-{dd}"
            elif m2:
                mon, dd, yyyy = m2.groups()
                nr["date"] = f"{yyyy}-{MONTH_MAP.get(mon.lower(), '01')}-{int(dd):02d}"
        out.append(nr)
    return out


def _op_compute_tax(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        if isinstance(nr.get("amount"), (int, float)):
            nr["total"] = round(nr["amount"] * 1.08, 2)
        out.append(nr)
    return out


def _op_group_sum(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    totals: Dict[str, float] = {}
    val_key = "total" if any("total" in r for r in rows) else "amount"
    for r in rows:
        g = str(r.get("group", "all"))
        v = r.get(val_key)
        if isinstance(v, (int, float)):
            totals[g] = round(totals.get(g, 0.0) + float(v), 2)
    return [{"group": k, val_key: v} for k, v in sorted(totals.items())]


def _op_sort_desc(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not rows:
        return []
    key = "total" if "total" in rows[0] else ("amount" if "amount" in rows[0] else "id")
    def skey(r):
        v = r.get(key)
        return (1, float(v)) if isinstance(v, (int, float)) else (0, str(v))
    return sorted([dict(r) for r in rows], key=skey, reverse=True)


PRIMITIVE_FUNCS: Dict[str, Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = {
    "TRIM_SPACES": _op_trim_spaces,
    "DEDUP_ROWS": _op_dedup_rows,
    "FILTER_VALID": _op_filter_valid,
    "PARSE_CURRENCY": _op_parse_currency,
    "NORMALIZE_EMAIL": _op_normalize_email,
    "PARSE_DATE": _op_parse_date,
    "COMPUTE_TAX": _op_compute_tax,
    "GROUP_SUM": _op_group_sum,
    "SORT_DESC": _op_sort_desc,
}


def run_pipeline(rows: List[Dict[str, Any]], ops: Tuple[str, ...]) -> List[Dict[str, Any]]:
    cur = deepcopy(rows)
    for op in ops:
        cur = PRIMITIVE_FUNCS[op](cur)
    return cur


def rows_fingerprint(rows: List[Dict[str, Any]]) -> str:
    return json.dumps(rows, sort_keys=True)


# =============================================================================
# 30 REAL-WORLD MESSY DATA JOBS (3 COMPOUNDING TIERS)
# =============================================================================
@dataclass
class DataJob:
    job_id: int
    tier: int
    name: str
    input_rows: List[Dict[str, Any]]
    target_rows: List[Dict[str, Any]]
    ground_truth_ops: Tuple[str, ...]


def generate_data_curriculum() -> List[DataJob]:
    """Generate 30 realistic messy spreadsheet / CRM / invoice / ETL jobs."""
    sample_invoices = [
        {"id": " 101 ", "group": " Cloud ", "amount": " $1,200.00 ", "date": "12/01/26", "email": " Alice@Acme.COM "},
        {"id": " 101 ", "group": " Cloud ", "amount": " $1,200.00 ", "date": "12/01/26", "email": " Alice@Acme.COM "},
        {"id": " 102 ", "group": " Retail ", "amount": " USD 450.50 ", "date": "Dec 2, 2026", "email": " bob@shop.io "},
        {"id": " 103 ", "group": " Cloud ", "amount": " -50.00 ", "date": "12/03/26", "email": " bad@acme.com "},
        {"id": " 104 ", "group": " Retail ", "amount": " $800.00 ", "date": "Dec 5, 2026", "email": "  carol@shop.io "},
        {"id": " 105 ", "group": " AI ", "amount": " $2,500.00 ", "date": "12/06/26", "email": " dave@labs.ai "},
        {"id": " 106 ", "group": " AI ", "amount": "   ", "date": "12/07/26", "email": " broken_email "},
    ]
    sample_crm = [
        {"id": " c1 ", "group": " Ent ", "amount": " $5,000 ", "date": "Jan 4, 2026", "email": " CEO@BigCo.COM "},
        {"id": " c2 ", "group": " SMB ", "amount": " $300 ", "date": "01/05/26", "email": " founder@small.io "},
        {"id": " c2 ", "group": " SMB ", "amount": " $300 ", "date": "01/05/26", "email": " founder@small.io "},
        {"id": " c3 ", "group": " Ent ", "amount": " $2,200.50 ", "date": "Jan 9, 2026", "email": " vp@bigco.com "},
        {"id": " c4 ", "group": " SMB ", "amount": " $0 ", "date": "01/10/26", "email": " no_at_sign "},
    ]

    # Compositional building blocks that SleepBrain v6 must discover on its own!
    CLEAN_BASE = ("TRIM_SPACES", "DEDUP_ROWS", "PARSE_CURRENCY", "FILTER_VALID")
    ROLLUP = ("COMPUTE_TAX", "GROUP_SUM", "SORT_DESC")
    CRM_ENRICH = ("NORMALIZE_EMAIL", "PARSE_DATE")

    specs = [
        # --- TIER 1 (Jobs 1..10): 2 to 4 primitive steps (solvable in 5 decisions!) ---
        (1, 1, "Clean Spaces & Dedup", sample_invoices, ("TRIM_SPACES", "DEDUP_ROWS")),
        (2, 1, "Clean Spaces & Emails", sample_crm, ("TRIM_SPACES", "NORMALIZE_EMAIL")),
        (3, 1, "Parse & Filter Currency", sample_invoices, ("TRIM_SPACES", "PARSE_CURRENCY", "FILTER_VALID")),
        (4, 1, "Standardize CRM Dates", sample_crm, ("TRIM_SPACES", "NORMALIZE_EMAIL", "PARSE_DATE")),
        (5, 1, "Full Invoice Base Clean", sample_invoices, CLEAN_BASE),
        (6, 1, "Full CRM Base Clean", sample_crm, CLEAN_BASE),
        (7, 1, "Clean & Rank Invoices", sample_invoices, ("TRIM_SPACES", "PARSE_CURRENCY", "FILTER_VALID", "SORT_DESC")),
        (8, 1, "Tax & Rank Clean Rows", run_pipeline(sample_invoices, CLEAN_BASE), ROLLUP),
        (9, 1, "Tax & Rank Clean CRM", run_pipeline(sample_crm, CLEAN_BASE), ROLLUP),
        (10, 1, "Dedup & Normalize CRM", sample_crm, ("TRIM_SPACES", "DEDUP_ROWS", "NORMALIZE_EMAIL", "PARSE_DATE")),

        # --- TIER 2 (Jobs 11..20): 6 to 7 primitive steps (EXCEEDS 5-decision budget!) ---
        (11, 2, "Invoice Clean + Tax + Sort", sample_invoices, CLEAN_BASE + ("COMPUTE_TAX", "SORT_DESC")),
        (12, 2, "CRM Clean + Tax + Sort", sample_crm, CLEAN_BASE + ("COMPUTE_TAX", "SORT_DESC")),
        (13, 2, "End-to-End Invoice Rollup", sample_invoices, CLEAN_BASE + ROLLUP),
        (14, 2, "End-to-End CRM Revenue Rollup", sample_crm, CLEAN_BASE + ROLLUP),
        (15, 2, "Clean + Enrich Invoices", sample_invoices, CLEAN_BASE + CRM_ENRICH),
        (16, 2, "Clean + Enrich CRM", sample_crm, CLEAN_BASE + CRM_ENRICH),
        (17, 2, "Clean + Enrich + Sort Invoices", sample_invoices, CLEAN_BASE + CRM_ENRICH + ("SORT_DESC",)),
        (18, 2, "Clean + Enrich + Tax CRM", sample_crm, CLEAN_BASE + CRM_ENRICH + ("COMPUTE_TAX",)),
        (19, 2, "Invoice Clean + Group + Sort", sample_invoices, CLEAN_BASE + ("GROUP_SUM", "SORT_DESC")),
        (20, 2, "CRM Clean + Group + Sort", sample_crm, CLEAN_BASE + ("GROUP_SUM", "SORT_DESC")),

        # --- TIER 3 (Jobs 21..30): 8 to 9 primitive steps (requires compounded Depth-2+ skills!) ---
        (21, 3, "Enterprise Invoice ETL + Rollup", sample_invoices, CLEAN_BASE + CRM_ENRICH + ROLLUP),
        (22, 3, "Enterprise CRM ETL + Rollup", sample_crm, CLEAN_BASE + CRM_ENRICH + ROLLUP),
        (23, 3, "Invoice Enrich -> Clean -> Rollup", sample_invoices, ("TRIM_SPACES",) + CRM_ENRICH + ("DEDUP_ROWS", "PARSE_CURRENCY", "FILTER_VALID") + ROLLUP),
        (24, 3, "CRM Enrich -> Clean -> Rollup", sample_crm, ("TRIM_SPACES",) + CRM_ENRICH + ("DEDUP_ROWS", "PARSE_CURRENCY", "FILTER_VALID") + ROLLUP),
        (25, 3, "Full Audit Invoice Pipeline", sample_invoices, CLEAN_BASE + CRM_ENRICH + ("COMPUTE_TAX", "SORT_DESC")),
        (26, 3, "Full Audit CRM Pipeline", sample_crm, CLEAN_BASE + CRM_ENRICH + ("COMPUTE_TAX", "SORT_DESC")),
        (27, 3, "Normalized Invoice Summary", sample_invoices, CLEAN_BASE + ("NORMALIZE_EMAIL",) + ROLLUP),
        (28, 3, "Dated CRM Revenue Report", sample_crm, CLEAN_BASE + ("PARSE_DATE",) + ROLLUP),
        (29, 3, "Clean + Enrich + Tax + Group Inv", sample_invoices, CLEAN_BASE + CRM_ENRICH + ("COMPUTE_TAX", "GROUP_SUM")),
        (30, 3, "Full Executive Revenue Pipeline", sample_invoices, CLEAN_BASE + CRM_ENRICH + ROLLUP),
    ]

    jobs: List[DataJob] = []
    for jid, tier, name, inp, ops in specs:
        target = run_pipeline(inp, ops)
        jobs.append(DataJob(jid, tier, name, inp, target, ops))
    return jobs


# =============================================================================
# EXECUTABLE PYTHON SKILL COMPILER & REAL CODE EXPORTER
# =============================================================================
@dataclass
class CompiledDataTool:
    name: str
    depth: int
    body: Tuple[str, ...]
    primitives: Tuple[str, ...]
    compression_gain: int
    verified_jobs: int


class DataToolLibrary:
    def __init__(self):
        self.tools: Dict[str, CompiledDataTool] = {}
        self.order: List[str] = []

    def add(self, tool: CompiledDataTool):
        if tool.name not in self.tools:
            self.order.append(tool.name)
        self.tools[tool.name] = tool

    def expand(self, tok: str) -> Tuple[str, ...]:
        if tok in DATA_PRIMITIVES:
            return (tok,)
        return self.tools[tok].primitives

    def all_tokens(self) -> List[str]:
        return list(DATA_PRIMITIVES) + list(self.order)

    def max_depth(self) -> int:
        return max((t.depth for t in self.tools.values()), default=0)

    def export_python_module(self, path: str = "compiled_tools.py"):
        """Export ALL self-discovered Sleep skills as real, runnable Python functions!"""
        lines = [
            '"""Auto-generated by SleepBrain v6 during offline Sleep Consolidation."""',
            "",
            "from typing import Any, Dict, List",
            "from sleepbrain.data_workflow import PRIMITIVE_FUNCS",
            "",
        ]
        for name in self.order:
            t = self.tools[name]
            lines.append(f"def {name.lower()}(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:")
            lines.append(f'    """Depth {t.depth} Sleep-compiled tool ({len(t.primitives)} steps, verified on {t.verified_jobs} jobs): {" -> ".join(t.body)}"""')
            lines.append("    cur = rows")
            for sub in t.body:
                if sub in DATA_PRIMITIVES:
                    lines.append(f'    cur = PRIMITIVE_FUNCS["{sub}"](cur)')
                else:
                    lines.append(f"    cur = {sub.lower()}(cur)")
            lines.append("    return cur")
            lines.append("")
        with open(path, "w") as f:
            f.write("\n".join(lines))


class DataSkillCompiler:
    """Offline Sleep Compiler that discovers, verifies, stacks, and exports real Python data tools."""

    def __init__(self, library: Optional[DataToolLibrary] = None):
        self.library = library if library is not None else DataToolLibrary()
        self.recorded_wins: List[Tuple[DataJob, Tuple[str, ...]]] = []

    def record_win(self, job: DataJob, prim_trace: Tuple[str, ...]):
        self.recorded_wins.append((job, prim_trace))

    def _rewrite(self, toks: Tuple[str, ...], pat: Tuple[str, ...], name: str) -> Tuple[str, ...]:
        out, i, n, m = [], 0, len(toks), len(pat)
        while i < n:
            if i + m <= n and toks[i : i + m] == pat:
                out.append(name)
                i += m
            else:
                out.append(toks[i])
                i += 1
        return tuple(out)

    def sleep_compile(self, max_new: int = 4, min_gain: int = 2) -> List[CompiledDataTool]:
        if not self.recorded_wins:
            return []

        working = []
        for job, prims in self.recorded_wins:
            toks = prims
            for tname in self.library.order:
                toks = self._rewrite(toks, self.library.tools[tname].body, tname)
            working.append((job, toks))

        compiled = []
        for _ in range(max_new):
            best_pat, best_gain = None, 0
            for sub_len in range(2, 6):
                counts: Counter = Counter()
                for _, toks in working:
                    for i in range(len(toks) - sub_len + 1):
                        counts[toks[i : i + sub_len]] += 1
                for pat, raw_c in counts.items():
                    if raw_c < 2:
                        continue
                    occ = 0
                    for _, toks in working:
                        i = 0
                        while i <= len(toks) - sub_len:
                            if toks[i : i + sub_len] == pat:
                                occ += 1
                                i += sub_len
                            else:
                                i += 1
                    if occ < 2:
                        continue
                    gain = occ * (sub_len - 1) - sub_len
                    if gain > best_gain or (gain == best_gain and best_pat is not None and len(pat) > len(best_pat)):
                        best_gain, best_pat = gain, pat

            if best_pat is None or best_gain < min_gain:
                break

            flat = []
            max_d = 0
            for tok in best_pat:
                if tok in self.library.tools:
                    max_d = max(max_d, self.library.tools[tok].depth)
                flat.extend(self.library.expand(tok))
            flat_t = tuple(flat)
            if any(t.primitives == flat_t for t in self.library.tools.values()):
                break

            tname = f"TOOL_{len(self.library.tools) + 1:02d}"
            # Sandbox replay verification across every affected real data job!
            verified = 0
            ok = True
            next_working = []
            for job, toks in working:
                rew = self._rewrite(toks, best_pat, tname)
                if rew != toks:
                    full = []
                    for tk in rew:
                        full.extend(flat_t if tk == tname else self.library.expand(tk))
                    if rows_fingerprint(run_pipeline(job.input_rows, tuple(full))) != rows_fingerprint(job.target_rows):
                        ok = False
                        break
                    verified += 1
                next_working.append((job, rew))

            if not ok or verified == 0:
                break

            tool = CompiledDataTool(
                name=tname,
                depth=max_d + 1,
                body=best_pat,
                primitives=flat_t,
                compression_gain=best_gain,
                verified_jobs=verified,
            )
            self.library.add(tool)
            compiled.append(tool)
            working = next_working

        return compiled


class DataWorkflowSolver:
    """Strict decision-budget solver (max 5 decisions per job!) over current tool vocabulary."""

    def __init__(self, library: Optional[DataToolLibrary] = None, max_decisions: int = 5, beam_width: int = 36):
        self.library = library if library is not None else DataToolLibrary()
        self.max_decisions = max_decisions
        self.beam_width = beam_width

    def solve(self, job: DataJob) -> dict:
        target_fp = rows_fingerprint(job.target_rows)
        target_keys = set(job.target_rows[0].keys()) if job.target_rows else set()
        target_len = len(job.target_rows)

        tokens = self.library.all_tokens()
        expanded = {t: self.library.expand(t) for t in tokens}

        def score_rows(rows: List[Dict[str, Any]]) -> Tuple[int, int]:
            if not rows:
                return (-100, 0)
            keys = set(rows[0].keys())
            key_overlap = len(keys & target_keys) - len(keys - target_keys)
            # Check how many cell values match target
            t_vals = {str(v) for r in job.target_rows for v in r.values()}
            r_vals = {str(v) for r in rows for v in r.values()}
            val_hits = len(t_vals & r_vals)
            len_pen = -abs(len(rows) - target_len)
            return (val_hits * 3 + key_overlap * 5 + len_pen, val_hits)

        start_fp = rows_fingerprint(job.input_rows)
        if start_fp == target_fp:
            return {"job_id": job.job_id, "tier": job.tier, "name": job.name, "won": True, "decisions": 0, "primitive_steps": 0, "token_path": (), "primitive_trace": ()}

        beam = [(job.input_rows, ())]
        visited: Set[str] = {start_fp}

        for dec in range(1, self.max_decisions + 1):
            cands = []
            for cur_rows, path in beam:
                for tok in tokens:
                    nxt = run_pipeline(cur_rows, expanded[tok])
                    fp = rows_fingerprint(nxt)
                    if fp == target_fp:
                        full = []
                        for t in path + (tok,):
                            full.extend(expanded[t])
                        return {
                            "job_id": job.job_id,
                            "tier": job.tier,
                            "name": job.name,
                            "won": True,
                            "decisions": dec,
                            "primitive_steps": len(full),
                            "token_path": path + (tok,),
                            "primitive_trace": tuple(full),
                        }
                    if fp not in visited:
                        visited.add(fp)
                        cands.append((score_rows(nxt), nxt, path + (tok,)))
            if not cands:
                break
            cands.sort(key=lambda x: x[0], reverse=True)
            beam = [(r, p) for _, r, p in cands[: self.beam_width]]

        return {
            "job_id": job.job_id,
            "tier": job.tier,
            "name": job.name,
            "won": False,
            "decisions": self.max_decisions,
            "primitive_steps": self.max_decisions,
            "token_path": (),
            "primitive_trace": (),
        }
