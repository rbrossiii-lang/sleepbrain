"""
VerifyFirstGate: Holds raw observations in an uncommitted buffer, catches fake
flickering noise & contradictions, and promotes ONLY verified cause-and-effect
rules (with automatic precondition discovery).
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Set, Tuple


@dataclass
class VerifiedRule:
    action: str
    changed_vars: Tuple[str, ...]
    new_vals: Tuple[Any, ...]
    fired_in: List[Dict[str, Any]] = field(default_factory=list)
    failed_in: List[Dict[str, Any]] = field(default_factory=list)

    def inferred_preconditions(self, real_vars: List[str]) -> Dict[str, Any]:
        """Automatically discover hidden locks (variables that MUST have a value for this rule to fire)."""
        if not self.fired_in or not self.failed_in:
            return {}
        pre: Dict[str, Any] = {}
        for v in real_vars:
            if v in self.changed_vars:
                continue
            fired_vals = {s[v] for s in self.fired_in}
            if len(fired_vals) == 1:
                val = next(iter(fired_vals))
                if any(s[v] != val for s in self.failed_in):
                    pre[v] = val
        return pre


class VerifyFirstGate:
    """Episode-level epistemic gate for discrete worlds."""

    def __init__(self, all_vars: List[str]):
        self.all_vars = sorted(all_vars)
        self.noisy_vars: Set[str] = set()
        self.transitions: List[Tuple[Dict[str, Any], str, Dict[str, Any]]] = []

    def real_vars(self) -> List[str]:
        return [v for v in self.all_vars if v not in self.noisy_vars]

    def project(self, state: Dict[str, Any]) -> Tuple[Any, ...]:
        return tuple(state[v] for v in self.real_vars())

    def record(self, prev_state: Dict[str, Any], action: str, next_state: Dict[str, Any]):
        if action == "WAIT":
            for v in self.all_vars:
                if next_state[v] != prev_state[v]:
                    self.noisy_vars.add(v)
            return

        self.transitions.append((prev_state, action, next_state))
        # Contradiction check: same action from same real state yielded different output -> noise!
        rv = self.real_vars()
        p_cur = tuple(prev_state[v] for v in rv)
        for p0, a0, n0 in self.transitions[:-1]:
            if a0 == action and tuple(p0[v] for v in rv) == p_cur:
                for v in rv:
                    if n0[v] != next_state[v]:
                        self.noisy_vars.add(v)

    def build_verified_rules(self) -> Dict[str, VerifiedRule]:
        rv = self.real_vars()
        rules: Dict[str, VerifiedRule] = {}
        for prev, act, nxt in self.transitions:
            changed = tuple(v for v in rv if nxt[v] != prev[v])
            if changed:
                if act not in rules:
                    rules[act] = VerifiedRule(
                        action=act,
                        changed_vars=changed,
                        new_vals=tuple(nxt[v] for v in changed),
                    )
                rules[act].fired_in.append(prev)
        for prev, act, nxt in self.transitions:
            changed = tuple(v for v in rv if nxt[v] != prev[v])
            if not changed and act in rules:
                rules[act].failed_in.append(prev)
        return rules
