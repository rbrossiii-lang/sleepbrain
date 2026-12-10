"""
SleepBrain v9: Open-Ended Python Engineering & Data-Repair Benchmark (18 Tasks).

Zero preset buttons! Every task gives messy real-world input data plus a
REAL executable Python unit-test function (`verify_fn`) that checks exact
behavioral correctness.

Tiers:
  - Tier 1 (Day 1, Tasks 1..6):  6 atomic unseen engineering/data-repair tasks
  - Tier 2 (Day 2, Tasks 7..12): 6 parameterized transfer tasks (brand-new field
                                  names & schemas — tests true generalization!)
  - Tier 3 (Day 3, Tasks 13..18): 6 multi-part enterprise tasks combining 3-4
                                  unseen skills at once (strict 2-attempt cap!)
"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple


@dataclass
class OpenTask:
    task_id: int
    tier: int
    name: str
    description: str
    skill_tags: Tuple[str, ...]
    params: Dict[str, Any]
    input_data: List[Dict[str, Any]]
    expected_data: List[Dict[str, Any]]

    def verify(self, candidate_output: Any) -> Tuple[bool, str]:
        if not isinstance(candidate_output, list):
            return False, f"Expected list, got {type(candidate_output).__name__}"
        if len(candidate_output) != len(self.expected_data):
            return False, f"Row count mismatch: got {len(candidate_output)}, expected {len(self.expected_data)}"
        for i, (got, exp) in enumerate(zip(candidate_output, self.expected_data)):
            if got != exp:
                return False, f"Row {i} mismatch: got {got!r}, expected {exp!r}"
        return True, "ok"


def generate_open_curriculum() -> List[OpenTask]:
    """Generate 18 open-ended Python coding tasks across 3 compounding tiers."""
    tasks: List[OpenTask] = [
        # =====================================================================
        # TIER 1 (Day 1): 6 Atomic Unseen Engineering Tasks
        # =====================================================================
        OpenTask(
            task_id=1,
            tier=1,
            name="Parse European Currency (price)",
            description="Convert European currency strings in field 'price' (e.g. '1.234,56 €') into float.",
            skill_tags=("euro_currency",),
            params={"euro_field": "price"},
            input_data=[
                {"id": 1, "price": "1.234,56 €"},
                {"id": 2, "price": "89,50 EUR"},
                {"id": 3, "price": "12.000,00 €"},
            ],
            expected_data=[
                {"id": 1, "price": 1234.56},
                {"id": 2, "price": 89.5},
                {"id": 3, "price": 12000.0},
            ],
        ),
        OpenTask(
            task_id=2,
            tier=1,
            name="Standardize US Phones (phone)",
            description="Normalize messy 10-digit US phone numbers in field 'phone' to '+1-XXX-XXX-XXXX'.",
            skill_tags=("us_phone",),
            params={"phone_field": "phone"},
            input_data=[
                {"user": "alice", "phone": "(415) 555-0199"},
                {"user": "bob", "phone": "212.555.0147"},
                {"user": "carol", "phone": "+1 650 555 0100"},
            ],
            expected_data=[
                {"user": "alice", "phone": "+1-415-555-0199"},
                {"user": "bob", "phone": "+1-212-555-0147"},
                {"user": "carol", "phone": "+1-650-555-0100"},
            ],
        ),
        OpenTask(
            task_id=3,
            tier=1,
            name="Redact Leaked SSNs & Cards (note)",
            description="Replace SSNs (XXX-XX-XXXX) with '[SSN]' and 16-digit cards (XXXX-XXXX-XXXX-XXXX) with '[CARD]' in 'note'.",
            skill_tags=("redact_pii",),
            params={"pii_field": "note"},
            input_data=[
                {"id": 1, "note": "User SSN 123-45-6789 verified"},
                {"id": 2, "note": "Paid with 4111-2222-3333-4444 ok"},
                {"id": 3, "note": "Clean support note"},
            ],
            expected_data=[
                {"id": 1, "note": "User SSN [SSN] verified"},
                {"id": 2, "note": "Paid with [CARD] ok"},
                {"id": 3, "note": "Clean support note"},
            ],
        ),
        OpenTask(
            task_id=4,
            tier=1,
            name="Safe Percentage Growth (rev/prev_rev)",
            description="Compute growth_pct = round((rev - prev_rev) / prev_rev * 100, 1); return 0.0 if prev_rev is 0 or None.",
            skill_tags=("safe_growth",),
            params={"cur_field": "rev", "prev_field": "prev_rev", "out_field": "growth_pct"},
            input_data=[
                {"acct": "A", "rev": 150.0, "prev_rev": 100.0},
                {"acct": "B", "rev": 80.0, "prev_rev": 0.0},
                {"acct": "C", "rev": 90.0, "prev_rev": 120.0},
            ],
            expected_data=[
                {"acct": "A", "rev": 150.0, "prev_rev": 100.0, "growth_pct": 50.0},
                {"acct": "B", "rev": 80.0, "prev_rev": 0.0, "growth_pct": 0.0},
                {"acct": "C", "rev": 90.0, "prev_rev": 120.0, "growth_pct": -25.0},
            ],
        ),
        OpenTask(
            task_id=5,
            tier=1,
            name="Flatten Nested JSON Dicts",
            description="Flatten nested dictionaries using dot-separated keys (e.g. {'meta': {'region': 'us'}} -> {'meta.region': 'us'}).",
            skill_tags=("flatten_dict",),
            params={"sep": "."},
            input_data=[
                {"id": 1, "meta": {"region": "us", "tier": "pro"}},
                {"id": 2, "meta": {"region": "eu", "tier": "free"}},
            ],
            expected_data=[
                {"id": 1, "meta.region": "us", "meta.tier": "pro"},
                {"id": 2, "meta.region": "eu", "meta.tier": "free"},
            ],
        ),
        OpenTask(
            task_id=6,
            tier=1,
            name="Repair Mixed Timestamps (created_at)",
            description="Standardize mixed dates ('2026/12/09', '09-12-2026', '2026-12-09T14:30:00Z') in 'created_at' to 'YYYY-MM-DD'.",
            skill_tags=("repair_date",),
            params={"date_field": "created_at"},
            input_data=[
                {"id": 1, "created_at": "2026/12/09"},
                {"id": 2, "created_at": "05-11-2026"},
                {"id": 3, "created_at": "2026-12-09T14:30:00Z"},
            ],
            expected_data=[
                {"id": 1, "created_at": "2026-12-09"},
                {"id": 2, "created_at": "2026-11-05"},
                {"id": 3, "created_at": "2026-12-09"},
            ],
        ),

        # =====================================================================
        # TIER 2 (Day 2): 6 Parameterized Transfer Tasks (Brand-New Schemas!)
        # =====================================================================
        OpenTask(
            task_id=7,
            tier=2,
            name="Transfer: Euro Invoices (invoice_total)",
            description="Parse European currency strings in brand-new field 'invoice_total' into float.",
            skill_tags=("euro_currency",),
            params={"euro_field": "invoice_total"},
            input_data=[
                {"inv": "EU-1", "invoice_total": "4.500,25 €"},
                {"inv": "EU-2", "invoice_total": "19,99 EUR"},
            ],
            expected_data=[
                {"inv": "EU-1", "invoice_total": 4500.25},
                {"inv": "EU-2", "invoice_total": 19.99},
            ],
        ),
        OpenTask(
            task_id=8,
            tier=2,
            name="Transfer: Support Callback Numbers (callback)",
            description="Normalize messy US phone numbers in brand-new field 'callback' to '+1-XXX-XXX-XXXX'.",
            skill_tags=("us_phone",),
            params={"phone_field": "callback"},
            input_data=[
                {"ticket": "T1", "callback": "310-555-0188"},
                {"ticket": "T2", "callback": "(646)555.0123"},
            ],
            expected_data=[
                {"ticket": "T1", "callback": "+1-310-555-0188"},
                {"ticket": "T2", "callback": "+1-646-555-0123"},
            ],
        ),
        OpenTask(
            task_id=9,
            tier=2,
            name="Transfer: Scrub Audit Logs (log_msg)",
            description="Redact leaked SSNs and 16-digit cards in brand-new field 'log_msg'.",
            skill_tags=("redact_pii",),
            params={"pii_field": "log_msg"},
            input_data=[
                {"ev": 1, "log_msg": "alert card 5500-1111-2222-3333 declined"},
                {"ev": 2, "log_msg": "ssn=987-65-4321 leaked"},
            ],
            expected_data=[
                {"ev": 1, "log_msg": "alert card [CARD] declined"},
                {"ev": 2, "log_msg": "ssn=[SSN] leaked"},
            ],
        ),
        OpenTask(
            task_id=10,
            tier=2,
            name="Transfer: Active Users Growth (dau/prev_dau)",
            description="Compute dau_delta_pct = round((dau - prev_dau) / prev_dau * 100, 1) safely.",
            skill_tags=("safe_growth",),
            params={"cur_field": "dau", "prev_field": "prev_dau", "out_field": "dau_delta_pct"},
            input_data=[
                {"app": "ios", "dau": 200, "prev_dau": 100},
                {"app": "web", "dau": 50, "prev_dau": 0},
            ],
            expected_data=[
                {"app": "ios", "dau": 200, "prev_dau": 100, "dau_delta_pct": 100.0},
                {"app": "web", "dau": 50, "prev_dau": 0, "dau_delta_pct": 0.0},
            ],
        ),
        OpenTask(
            task_id=11,
            tier=2,
            name="Transfer: Flatten Telemetry with Underscore",
            description="Flatten nested telemetry JSON using '_' separator instead of '.'.",
            skill_tags=("flatten_dict",),
            params={"sep": "_"},
            input_data=[
                {"host": "h1", "cpu": {"load": 0.8, "cores": 4}},
            ],
            expected_data=[
                {"host": "h1", "cpu_load": 0.8, "cpu_cores": 4},
            ],
        ),
        OpenTask(
            task_id=12,
            tier=2,
            name="Transfer: Repair Billing Dates (billed_on)",
            description="Standardize mixed timestamps in brand-new field 'billed_on' to 'YYYY-MM-DD'.",
            skill_tags=("repair_date",),
            params={"date_field": "billed_on"},
            input_data=[
                {"id": 1, "billed_on": "2026/08/15"},
                {"id": 2, "billed_on": "21-09-2026"},
            ],
            expected_data=[
                {"id": 1, "billed_on": "2026-08-15"},
                {"id": 2, "billed_on": "2026-09-21"},
            ],
        ),

        # =====================================================================
        # TIER 3 (Day 3): 6 Multi-Part Enterprise Tasks (3-4 Skills Composed!)
        # =====================================================================
        OpenTask(
            task_id=13,
            tier=3,
            name="Enterprise EU Billing Pipeline",
            description="Flatten nested JSON (sep='.'), parse Euro 'billing.amount', redact PII in 'billing.memo', and repair 'billing.date'.",
            skill_tags=("flatten_dict", "euro_currency", "redact_pii", "repair_date"),
            params={"sep": ".", "euro_field": "billing.amount", "pii_field": "billing.memo", "date_field": "billing.date"},
            input_data=[
                {
                    "id": "E1",
                    "billing": {
                        "amount": "2.450,00 €",
                        "memo": "Card 4242-4242-4242-4242 charged",
                        "date": "2026/12/01",
                    },
                },
                {
                    "id": "E2",
                    "billing": {
                        "amount": "120,50 EUR",
                        "memo": "SSN 111-22-3333 refund",
                        "date": "04-12-2026",
                    },
                },
            ],
            expected_data=[
                {
                    "id": "E1",
                    "billing.amount": 2450.0,
                    "billing.memo": "Card [CARD] charged",
                    "billing.date": "2026-12-01",
                },
                {
                    "id": "E2",
                    "billing.amount": 120.5,
                    "billing.memo": "SSN [SSN] refund",
                    "billing.date": "2026-12-04",
                },
            ],
        ),
        OpenTask(
            task_id=14,
            tier=3,
            name="Enterprise CRM Privacy & Phone Scrub",
            description="Flatten nested JSON (sep='_'), normalize 'contact_tel', redact PII in 'contact_bio', and repair 'contact_joined'.",
            skill_tags=("flatten_dict", "us_phone", "redact_pii", "repair_date"),
            params={"sep": "_", "phone_field": "contact_tel", "pii_field": "contact_bio", "date_field": "contact_joined"},
            input_data=[
                {
                    "cid": "C1",
                    "contact": {
                        "tel": "(408) 555-0177",
                        "bio": "SSN 333-44-5555 VIP",
                        "joined": "2026-10-12T08:00:00Z",
                    },
                },
            ],
            expected_data=[
                {
                    "cid": "C1",
                    "contact_tel": "+1-408-555-0177",
                    "contact_bio": "SSN [SSN] VIP",
                    "contact_joined": "2026-10-12",
                },
            ],
        ),
        OpenTask(
            task_id=15,
            tier=3,
            name="Enterprise EU Revenue Growth Report",
            description="Parse Euro 'q2_rev' and 'q1_rev' (via 2 calls), compute safe 'qoq_pct' growth, and repair 'report_date'.",
            skill_tags=("euro_currency", "euro_currency_2", "safe_growth", "repair_date"),
            params={
                "euro_field": "q2_rev",
                "euro_field_2": "q1_rev",
                "cur_field": "q2_rev",
                "prev_field": "q1_rev",
                "out_field": "qoq_pct",
                "date_field": "report_date",
            },
            input_data=[
                {"unit": "DE", "q2_rev": "3.000,00 €", "q1_rev": "2.000,00 €", "report_date": "15-12-2026"},
                {"unit": "FR", "q2_rev": "500,00 €", "q1_rev": "0,00 €", "report_date": "2026/12/15"},
            ],
            expected_data=[
                {"unit": "DE", "q2_rev": 3000.0, "q1_rev": 2000.0, "report_date": "2026-12-15", "qoq_pct": 50.0},
                {"unit": "FR", "q2_rev": 500.0, "q1_rev": 0.0, "report_date": "2026-12-15", "qoq_pct": 0.0},
            ],
        ),
        OpenTask(
            task_id=16,
            tier=3,
            name="Enterprise Support Escalation Bundle",
            description="Normalize 'caller', redact PII in 'transcript', and repair 'logged_at'.",
            skill_tags=("us_phone", "redact_pii", "repair_date"),
            params={"phone_field": "caller", "pii_field": "transcript", "date_field": "logged_at"},
            input_data=[
                {
                    "id": "S1",
                    "caller": "800.555.0199",
                    "transcript": "My card is 4000-1234-5678-9010",
                    "logged_at": "2026/12/08",
                },
            ],
            expected_data=[
                {
                    "id": "S1",
                    "caller": "+1-800-555-0199",
                    "transcript": "My card is [CARD]",
                    "logged_at": "2026-12-08",
                },
            ],
        ),
        OpenTask(
            task_id=17,
            tier=3,
            name="Enterprise Nested KPI Growth Pipeline",
            description="Flatten nested JSON (sep='.'), parse Euro 'kpi.curr', compute safe 'delta_pct' vs 'kpi.prev', and repair 'kpi.ts'.",
            skill_tags=("flatten_dict", "euro_currency", "safe_growth", "repair_date"),
            params={
                "sep": ".",
                "euro_field": "kpi.curr",
                "cur_field": "kpi.curr",
                "prev_field": "kpi.prev",
                "out_field": "delta_pct",
                "date_field": "kpi.ts",
            },
            input_data=[
                {"org": "X", "kpi": {"curr": "1.500,00 €", "prev": 1000.0, "ts": "2026-12-09T09:00:00Z"}},
                {"org": "Y", "kpi": {"curr": "200,00 €", "prev": 0.0, "ts": "09-12-2026"}},
            ],
            expected_data=[
                {"org": "X", "kpi.curr": 1500.0, "kpi.prev": 1000.0, "kpi.ts": "2026-12-09", "delta_pct": 50.0},
                {"org": "Y", "kpi.curr": 200.0, "kpi.prev": 0.0, "kpi.ts": "2026-12-09", "delta_pct": 0.0},
            ],
        ),
        OpenTask(
            task_id=18,
            tier=3,
            name="Enterprise Full Compliance + Revenue Feed",
            description="Flatten JSON (sep='.'), parse Euro 'tx.eur', normalize 'tx.phone', redact PII in 'tx.comment', repair 'tx.when'.",
            skill_tags=("flatten_dict", "euro_currency", "us_phone", "redact_pii", "repair_date"),
            params={
                "sep": ".",
                "euro_field": "tx.eur",
                "phone_field": "tx.phone",
                "pii_field": "tx.comment",
                "date_field": "tx.when",
            },
            input_data=[
                {
                    "tx": {
                        "eur": "9.876,54 €",
                        "phone": "415 555 0111",
                        "comment": "SSN 222-33-4444 card 1111-2222-3333-4444",
                        "when": "2026/12/09",
                    }
                }
            ],
            expected_data=[
                {
                    "tx.eur": 9876.54,
                    "tx.phone": "+1-415-555-0111",
                    "tx.comment": "SSN [SSN] card [CARD]",
                    "tx.when": "2026-12-09",
                }
            ],
        ),
    ]
    return tasks
