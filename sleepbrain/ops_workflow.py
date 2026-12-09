"""
SleepBrain v7.3: Second Real-World Domain — Server Log & Incident Triage Pipeline.

Proves SleepBrain's Code-Compiling Sleep & DreamConsolidator generalize across
completely different real-world engineering workflows without changing a single
line of the core compiler.

9 atomic SRE / Incident-Triage operations:
  - STRIP_NOISE       : trim messy whitespace from all string fields
  - MASK_SECRETS      : redact leaked API keys / Bearer tokens ('sk_live_...', 'Bearer ...')
  - DROP_HEALTHCHECKS : remove routine '/healthz' and '/ping' heartbeat logs
  - PARSE_STATUS      : convert messy status strings ('HTTP 503', 'err:500') -> int code
  - FILTER_ERRORS     : keep only error logs (status >= 400)
  - NORMALIZE_SERVICE : standardize service names (' Auth-API ' -> 'auth-api')
  - TAG_SEVERITY      : assign severity='P1' (status>=500 or latency>=1000) else 'P2'
  - GROUP_INCIDENTS   : aggregate incident count and p1_count per service
  - RANK_CRITICAL     : sort descending by p1_count / count / status
"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import re

from sleepbrain.dreamer import (
    PersistentToolLibrary,
    generic_fingerprint,
    run_generic_pipeline,
)


OPS_PRIMITIVES = (
    "STRIP_NOISE",
    "MASK_SECRETS",
    "DROP_HEALTHCHECKS",
    "PARSE_STATUS",
    "FILTER_ERRORS",
    "NORMALIZE_SERVICE",
    "TAG_SEVERITY",
    "GROUP_INCIDENTS",
    "RANK_CRITICAL",
)


def _op_strip_noise(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {k: (v.strip() if isinstance(v, str) else v) for k, v in r.items()}
        for r in rows
    ]


def _op_mask_secrets(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        if "msg" in nr and isinstance(nr["msg"], str):
            s = re.sub(r"sk_(?:live|test)_[A-Za-z0-9]+", "[REDACTED]", nr["msg"])
            s = re.sub(r"Bearer\s+[A-Za-z0-9._\-]+", "Bearer [REDACTED]", s)
            nr["msg"] = s
        out.append(nr)
    return out


def _op_drop_healthchecks(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        path = str(r.get("path", "")).strip().lower()
        if path in ("/healthz", "/ping", "/ready"):
            continue
        out.append(dict(r))
    return out


def _op_parse_status(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        if "status" in nr and isinstance(nr["status"], str):
            m = re.search(r"(\d{3})", nr["status"])
            nr["status"] = int(m.group(1)) if m else 0
        out.append(nr)
    return out


def _op_filter_errors(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        st = r.get("status")
        if isinstance(st, int) and st >= 400:
            out.append(dict(r))
    return out


def _op_normalize_service(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        if "service" in nr and isinstance(nr["service"], str):
            nr["service"] = nr["service"].strip().lower().replace("_", "-").replace(" ", "-")
        out.append(nr)
    return out


def _op_tag_severity(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for r in rows:
        nr = dict(r)
        st = nr.get("status", 0)
        lat = nr.get("latency_ms", 0)
        is_p1 = (isinstance(st, int) and st >= 500) or (isinstance(lat, (int, float)) and lat >= 1000)
        nr["severity"] = "P1" if is_p1 else "P2"
        out.append(nr)
    return out


def _op_group_incidents(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    counts: Dict[str, Dict[str, int]] = {}
    for r in rows:
        svc = str(r.get("service", "unknown"))
        if svc not in counts:
            counts[svc] = {"count": 0, "p1_count": 0}
        counts[svc]["count"] += 1
        if r.get("severity") == "P1":
            counts[svc]["p1_count"] += 1
    return [
        {"service": svc, "count": d["count"], "p1_count": d["p1_count"]}
        for svc, d in sorted(counts.items())
    ]


def _op_rank_critical(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not rows:
        return []

    def skey(r: Dict[str, Any]):
        if "p1_count" in r:
            return (int(r["p1_count"]), int(r.get("count", 0)), str(r.get("service", "")))
        sev_rank = 2 if r.get("severity") == "P1" else (1 if r.get("severity") == "P2" else 0)
        st = r.get("status") if isinstance(r.get("status"), int) else 0
        lat = int(r.get("latency_ms", 0)) if isinstance(r.get("latency_ms"), (int, float)) else 0
        return (sev_rank, st, lat)

    return sorted([dict(r) for r in rows], key=skey, reverse=True)


OPS_PRIMITIVE_FUNCS: Dict[str, Callable[[List[Dict[str, Any]]], List[Dict[str, Any]]]] = {
    "STRIP_NOISE": _op_strip_noise,
    "MASK_SECRETS": _op_mask_secrets,
    "DROP_HEALTHCHECKS": _op_drop_healthchecks,
    "PARSE_STATUS": _op_parse_status,
    "FILTER_ERRORS": _op_filter_errors,
    "NORMALIZE_SERVICE": _op_normalize_service,
    "TAG_SEVERITY": _op_tag_severity,
    "GROUP_INCIDENTS": _op_group_incidents,
    "RANK_CRITICAL": _op_rank_critical,
}


def make_ops_library() -> PersistentToolLibrary:
    return PersistentToolLibrary(
        primitives=OPS_PRIMITIVES,
        primitive_funcs=OPS_PRIMITIVE_FUNCS,
        domain="ops_incident_triage",
        import_path="sleepbrain.ops_workflow",
        import_symbol="OPS_PRIMITIVE_FUNCS",
    )


@dataclass
class OpsJob:
    job_id: int
    tier: int
    name: str
    input_rows: List[Dict[str, Any]]
    target_rows: List[Dict[str, Any]]
    ground_truth_ops: Tuple[str, ...]


def generate_ops_curriculum() -> List[OpsJob]:
    """Generate 30 realistic messy server-log & incident-triage jobs across 3 compounding tiers."""
    prod_logs_a = [
        {"id": " l1 ", "service": " Auth_API ", "path": " /healthz ", "status": " HTTP 200 ", "latency_ms": 12, "msg": " ok "},
        {"id": " l2 ", "service": " Auth_API ", "path": " /login ", "status": " HTTP 503 ", "latency_ms": 1450, "msg": " timeout Bearer eyJhbGciOi123 "},
        {"id": " l3 ", "service": " Payments API ", "path": " /charge ", "status": " err:500 ", "latency_ms": 980, "msg": " stripe fail sk_live_998877aa "},
        {"id": " l4 ", "service": " Payments API ", "path": " /refund ", "status": " HTTP 404 ", "latency_ms": 90, "msg": " order missing "},
        {"id": " l5 ", "service": " Search_Svc ", "path": " /ping ", "status": " 200 ", "latency_ms": 5, "msg": " alive "},
        {"id": " l6 ", "service": " Search_Svc ", "path": " /query ", "status": " HTTP 429 ", "latency_ms": 340, "msg": " rate limit hit "},
        {"id": " l7 ", "service": " Payments API ", "path": " /charge ", "status": " HTTP 502 ", "latency_ms": 1820, "msg": " gateway down sk_live_112233bb "},
    ]
    prod_logs_b = [
        {"id": " b1 ", "service": " Checkout_Svc ", "path": " /ready ", "status": " 200 ", "latency_ms": 4, "msg": " ready "},
        {"id": " b2 ", "service": " Checkout_Svc ", "path": " /pay ", "status": " HTTP 500 ", "latency_ms": 1200, "msg": " crash sk_test_554433cc "},
        {"id": " b3 ", "service": " Billing_API ", "path": " /invoice ", "status": " HTTP 401 ", "latency_ms": 80, "msg": " bad token Bearer xyz987 "},
        {"id": " b4 ", "service": " Billing_API ", "path": " /invoice ", "status": " err:503 ", "latency_ms": 2100, "msg": " db pool exhausted "},
        {"id": " b5 ", "service": " Checkout_Svc ", "path": " /cart ", "status": " HTTP 200 ", "latency_ms": 45, "msg": " ok "},
    ]

    # Compositional SRE workflows that SleepBrain must discover on its own!
    SCRUB_LOGS = ("STRIP_NOISE", "MASK_SECRETS", "DROP_HEALTHCHECKS")
    EXTRACT_ERRS = ("PARSE_STATUS", "FILTER_ERRORS")
    TRIAGE_ROLLUP = ("TAG_SEVERITY", "GROUP_INCIDENTS", "RANK_CRITICAL")

    specs = [
        # --- TIER 1 (Jobs 1..10): 2 to 4 steps (solvable in 5 decisions) ---
        (1, 1, "Strip & Mask Prod A", prod_logs_a, ("STRIP_NOISE", "MASK_SECRETS")),
        (2, 1, "Strip & Mask Prod B", prod_logs_b, ("STRIP_NOISE", "MASK_SECRETS")),
        (3, 1, "Full Log Scrub Prod A", prod_logs_a, SCRUB_LOGS),
        (4, 1, "Full Log Scrub Prod B", prod_logs_b, SCRUB_LOGS),
        (5, 1, "Parse & Filter Errors A", prod_logs_a, ("STRIP_NOISE",) + EXTRACT_ERRS),
        (6, 1, "Parse & Filter Errors B", prod_logs_b, ("STRIP_NOISE",) + EXTRACT_ERRS),
        (7, 1, "Normalize & Parse Errors A", prod_logs_a, ("STRIP_NOISE", "NORMALIZE_SERVICE") + EXTRACT_ERRS),
        (8, 1, "Severity Triage Clean A", run_generic_pipeline(prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE",), OPS_PRIMITIVE_FUNCS), TRIAGE_ROLLUP),
        (9, 1, "Severity Triage Clean B", run_generic_pipeline(prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE",), OPS_PRIMITIVE_FUNCS), TRIAGE_ROLLUP),
        (10, 1, "Scrub & Normalize Services B", prod_logs_b, SCRUB_LOGS + ("NORMALIZE_SERVICE",)),

        # --- TIER 2 (Jobs 11..20): 6 to 7 steps (EXCEEDS 5-decision budget!) ---
        (11, 2, "Scrub + Extract Errors + Normalize A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE",)),
        (12, 2, "Scrub + Extract Errors + Normalize B", prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE",)),
        (13, 2, "Scrub + Extract + Tag Severity A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("TAG_SEVERITY",)),
        (14, 2, "Scrub + Extract + Tag Severity B", prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + ("TAG_SEVERITY",)),
        (15, 2, "Scrub + Extract + Rank Errors A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("TAG_SEVERITY", "RANK_CRITICAL")),
        (16, 2, "Scrub + Extract + Rank Errors B", prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + ("TAG_SEVERITY", "RANK_CRITICAL")),
        (17, 2, "Scrub + Normalize + Extract + Tag A", prod_logs_a, SCRUB_LOGS + ("NORMALIZE_SERVICE",) + EXTRACT_ERRS + ("TAG_SEVERITY",)),
        (18, 2, "Scrub + Normalize + Extract + Tag B", prod_logs_b, SCRUB_LOGS + ("NORMALIZE_SERVICE",) + EXTRACT_ERRS + ("TAG_SEVERITY",)),
        (19, 2, "Scrub + Extract + Group A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("GROUP_INCIDENTS",)),
        (20, 2, "Scrub + Extract + Group B", prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + ("GROUP_INCIDENTS",)),

        # --- TIER 3 (Jobs 21..30): 8 to 9 steps (requires compounded Depth-2+ skills!) ---
        (21, 3, "Full Incident Triage Pipeline A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE",) + TRIAGE_ROLLUP),
        (22, 3, "Full Incident Triage Pipeline B", prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE",) + TRIAGE_ROLLUP),
        (23, 3, "Normalize -> Scrub -> Triage A", prod_logs_a, SCRUB_LOGS + ("NORMALIZE_SERVICE",) + EXTRACT_ERRS + TRIAGE_ROLLUP),
        (24, 3, "Normalize -> Scrub -> Triage B", prod_logs_b, SCRUB_LOGS + ("NORMALIZE_SERVICE",) + EXTRACT_ERRS + TRIAGE_ROLLUP),
        (25, 3, "Executive Outage Report A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + TRIAGE_ROLLUP),
        (26, 3, "Executive Outage Report B", prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + TRIAGE_ROLLUP),
        (27, 3, "Redacted Service Triage A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE", "TAG_SEVERITY", "RANK_CRITICAL")),
        (28, 3, "Redacted Service Triage B", prod_logs_b, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE", "TAG_SEVERITY", "RANK_CRITICAL")),
        (29, 3, "Normalized Group Summary A", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE", "TAG_SEVERITY", "GROUP_INCIDENTS")),
        (30, 3, "Full SRE Command Center Pipeline", prod_logs_a, SCRUB_LOGS + EXTRACT_ERRS + ("NORMALIZE_SERVICE",) + TRIAGE_ROLLUP),
    ]

    jobs: List[OpsJob] = []
    for jid, tier, name, inp, ops in specs:
        target = run_generic_pipeline(inp, ops, OPS_PRIMITIVE_FUNCS)
        jobs.append(OpsJob(jid, tier, name, inp, target, ops))
    return jobs


class GenericWorkflowSolver:
    """Domain-agnostic strict-budget solver over any PersistentToolLibrary."""

    def __init__(self, library: PersistentToolLibrary, max_decisions: int = 5, beam_width: int = 36):
        self.library = library
        self.max_decisions = max_decisions
        self.beam_width = beam_width

    def solve(
        self,
        job_id: int,
        tier: int,
        name: str,
        input_rows: List[Dict[str, Any]],
        target_rows: List[Dict[str, Any]],
    ) -> dict:
        target_fp = generic_fingerprint(target_rows)
        target_keys = set(target_rows[0].keys()) if target_rows else set()
        target_len = len(target_rows)

        tokens = self.library.all_tokens()
        expanded = {t: self.library.expand(t) for t in tokens}

        def score_rows(rows: List[Dict[str, Any]]) -> Tuple[int, int]:
            if not rows:
                return (-100, 0)
            keys = set(rows[0].keys())
            key_overlap = len(keys & target_keys) - len(keys - target_keys)
            t_vals = {str(v) for r in target_rows for v in r.values()}
            r_vals = {str(v) for r in rows for v in r.values()}
            val_hits = len(t_vals & r_vals)
            len_pen = -abs(len(rows) - target_len)
            return (val_hits * 3 + key_overlap * 5 + len_pen, val_hits)

        start_fp = generic_fingerprint(input_rows)
        if start_fp == target_fp:
            return {
                "job_id": job_id,
                "tier": tier,
                "name": name,
                "won": True,
                "decisions": 0,
                "primitive_steps": 0,
                "token_path": (),
                "primitive_trace": (),
            }

        beam = [(input_rows, ())]
        visited: Set[str] = {start_fp}

        for dec in range(1, self.max_decisions + 1):
            cands = []
            for cur_rows, path in beam:
                for tok in tokens:
                    nxt = run_generic_pipeline(cur_rows, expanded[tok], self.library.primitive_funcs)
                    fp = generic_fingerprint(nxt)
                    if fp == target_fp:
                        full: List[str] = []
                        for t in path + (tok,):
                            full.extend(expanded[t])
                        return {
                            "job_id": job_id,
                            "tier": tier,
                            "name": name,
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
            "job_id": job_id,
            "tier": tier,
            "name": name,
            "won": False,
            "decisions": self.max_decisions,
            "primitive_steps": self.max_decisions,
            "token_path": (),
            "primitive_trace": (),
        }
