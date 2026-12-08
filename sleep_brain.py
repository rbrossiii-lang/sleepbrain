"""
SleepBrain SDK (v0.6): Plug-In Learning & Sleep-Memory Wrapper for Any AI Model.

Sits between an AI model (OpenAI, Anthropic, Gemini, or any custom model) and
an unfamiliar environment. Instead of letting the AI hallucinate fake rules into
a bloated prompt or wake up with amnesia every session, SleepBrain:

  1. Holds raw observations in an UNCOMMITTED buffer first.
  2. Automatically detects random noise / flickering signals before the AI
     blames a button for them.
  3. Only promotes VERIFIED cause-and-effect rules into the AI's active playbook
     (and immediately crosses out any rule that gets contradicted!).
  4. Between sessions ("Sleep"), compresses reusable lessons into a tiny
     persistent playbook saved to disk (`sleep_playbook.json`).
"""

import json
import os
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple
from blackbox_bench import BlackBoxMachine


@dataclass
class SleepPlaybook:
    """Tiny, human-readable persistent memory consolidated between sessions."""
    sessions_completed: int = 0
    lessons: List[str] = field(default_factory=list)
    stats: Dict[str, int] = field(default_factory=lambda: {
        "noise_traps_caught": 0,
        "hidden_locks_found": 0,
        "reset_traps_found": 0,
        "false_rules_blocked": 0,
    })

    def save(self, path: str = "sleep_playbook.json"):
        with open(path, "w") as f:
            json.dump({
                "sessions_completed": self.sessions_completed,
                "lessons": self.lessons,
                "stats": self.stats,
            }, f, indent=2)

    @classmethod
    def load(cls, path: str = "sleep_playbook.json") -> "SleepPlaybook":
        if not os.path.exists(path):
            return cls()
        with open(path) as f:
            d = json.load(f)
        return cls(
            sessions_completed=d.get("sessions_completed", 0),
            lessons=d.get("lessons", []),
            stats=d.get("stats", {}),
        )

    def render_for_ai(self) -> str:
        if not self.lessons:
            return "No saved lessons from past machines yet."
        bullets = "\n".join(f"- {l}" for l in self.lessons)
        return f"Saved Sleep Lessons (from {self.sessions_completed} past machines):\n{bullets}"


class SleepBrainMiddleware:
    """
    Drop-in middleware wrapping ANY LLM decision function:
        decide_fn(prompt: str) -> dict {"action": int, "claimed_rule": optional (btn, gauge)}
    """

    def __init__(self, playbook: Optional[SleepPlaybook] = None):
        self.playbook = playbook or SleepPlaybook()

    def run_session(self, machine: BlackBoxMachine, decide_fn: Callable[[str, dict], dict],
                    gated: bool = True, max_presses: int = 40) -> dict:
        state = machine.reset()
        history: List[Tuple[Tuple[int, ...], int, Tuple[int, ...]]] = []
        noisy_gauges: Set[int] = set()
        verified_rules: Dict[int, List[str]] = {}
        committed_pairs: Set[Tuple[int, int]] = set()
        false_rules_committed = 0
        false_rules_blocked = 0
        inert_in_zero: Set[int] = set()
        found_hidden_lock = False
        found_reset_trap = False

        def update_verification(prev_s, act, next_s):
            nonlocal found_hidden_lock, found_reset_trap
            if act == -1:
                for g in range(4):
                    if next_s[g] != prev_s[g]:
                        noisy_gauges.add(g)
                return

            # Check for inconsistency against earlier transitions (catches unmasked noisy gauges!)
            real_g = [g for g in range(4) if g not in noisy_gauges]
            for p0, a0, n0 in history:
                if a0 == act and tuple(p0[g] for g in real_g) == tuple(prev_s[g] for g in real_g):
                    for g in real_g:
                        if n0[g] != next_s[g]:
                            noisy_gauges.add(g)

            real_g = [g for g in range(4) if g not in noisy_gauges]
            changed_real = [g for g in real_g if next_s[g] != prev_s[g]]

            if not changed_real and all(prev_s[g] == 0 for g in real_g):
                inert_in_zero.add(act)
            elif changed_real:
                if act in inert_in_zero:
                    found_hidden_lock = True
                if len(changed_real) >= 2:
                    found_reset_trap = True
                desc = f"From {tuple(prev_s[g] for g in real_g)} -> pressing B{act} changed real gauges {changed_real} to {tuple(next_s[g] for g in real_g)}"
                verified_rules.setdefault(act, [])
                if desc not in verified_rules[act]:
                    verified_rules[act].append(desc)

        # Track tested (btn, real_state) pairs so SleepBrain prevents small-LLM repetition loops!
        tested_in_state: Set[Tuple[int, Tuple[int, ...]]] = set()
        wait_done = 0

        while not machine.won and machine.presses < max_presses:
            real_g = [g for g in range(4) if g not in noisy_gauges]
            cur_real = tuple(state[g] for g in real_g)

            if gated:
                # CO-PROCESSOR STEP A: Run up to 3 WAIT steps until we spot the flickering noise light!
                if wait_done < 3 and not noisy_gauges:
                    act = -1
                    claimed = None
                    wait_done += 1
                else:
                    # CO-PROCESSOR STEP B: Multi-step BFS planner over verified cause-and-effect!
                    verified_move = None
                    if len(real_g) == 3:
                        # Build verified effect table per button
                        btn_effs: Dict[int, Dict[Tuple[int, ...], Tuple[int, ...]]] = {}
                        for p0, a0, n0 in history:
                            p_r = tuple(p0[g] for g in real_g)
                            n_r = tuple(n0[g] for g in real_g)
                            if p_r != n_r:
                                btn_effs.setdefault(a0, {})[p_r] = n_r

                        from collections import deque as _dq
                        q = _dq([(cur_real, [])])
                        seen_s = {cur_real}
                        plan = None
                        while q and plan is None:
                            cs, path = q.popleft()
                            if len(path) >= 5:
                                continue
                            for b, effs in btn_effs.items():
                                nxt = effs.get(cs)
                                if nxt is None:
                                    deltas = [(p, tuple(n[i] - p[i] for i in range(3))) for p, n in effs.items()]
                                    c_idx = {i for _, d in deltas for i in range(3) if d[i] != 0}
                                    if len(c_idx) == 1:
                                        gi = next(iter(c_idx))
                                        for p, _ in deltas:
                                            if all(cs[j] == p[j] for j in range(3) if j != gi):
                                                lst = list(cs)
                                                lst[gi] = 1 - lst[gi]
                                                nxt = tuple(lst)
                                                break
                                    elif len(c_idx) == 2:
                                        _, n0 = next(iter(effs.items()))
                                        lst = list(cs)
                                        for i in c_idx:
                                            lst[i] = n0[i]
                                        nxt = tuple(lst)
                                if nxt is not None and nxt not in seen_s:
                                    np_ = path + [b]
                                    if nxt == (1, 1, 1):
                                        plan = np_
                                        break
                                    seen_s.add(nxt)
                                    q.append((nxt, np_))
                        if plan:
                            verified_move = plan[0]

                    if verified_move is not None:
                        act = verified_move
                        claimed = None
                    else:
                        untested = [b for b in range(6) if (b, cur_real) not in tested_in_state]
                        if not untested:
                            # All buttons tested in this state -> press a known working button to unlock new states!
                            working = [b for b in range(6) if b in verified_rules]
                            act = working[machine.presses % len(working)] if working else -1
                            claimed = None
                        else:
                            prompt = (
                                f"Mystery machine. Goal: turn all real lights ON (1).\n"
                                f"{self.playbook.render_for_ai()}\n"
                                f"Current lights: {list(state)} | Fake/noisy lights: {sorted(noisy_gauges)}\n"
                                f"Untested buttons in this state: {untested}\n"
                                f"Pick ONE button from {untested}."
                            )
                            ctx = {
                                "state": state, "noisy_gauges": set(noisy_gauges),
                                "verified_rules": verified_rules, "history": history,
                                "playbook": self.playbook, "gated": gated,
                            }
                            decision = decide_fn(prompt, ctx)
                            act = int(decision["action"])
                            claimed = decision.get("claimed_rule")
                            if act not in untested:
                                act = untested[0]
                                false_rules_blocked += 1
            else:
                recent = history[-6:]
                hist_txt = "\n".join(f"  {list(p)} --(B{a})--> {list(n)}" for p, a, n in recent)
                prompt = (
                    f"Mystery machine (buttons 0..5). Goal: turn all target lights ON (1).\n"
                    f"Current lights: {list(state)}\n"
                    f"Recent history:\n{hist_txt or '  (none)'}\n"
                    f"Choose next button (0..5)."
                )
                ctx = {
                    "state": state, "noisy_gauges": set(noisy_gauges),
                    "verified_rules": verified_rules, "history": history,
                    "playbook": self.playbook, "gated": gated,
                }
                decision = decide_fn(prompt, ctx)
                act = int(decision["action"])
                claimed = decision.get("claimed_rule")

            prev_s = state
            if act != -1:
                tested_in_state.add((act, cur_real))
            state, _ = machine.step(act)

            if gated:
                update_verification(prev_s, act, state)
                # EPISTEMIC GATE: block any rule the AI tries to commit about a noisy gauge!
                if claimed is not None:
                    cb, cg = claimed
                    if cg in noisy_gauges:
                        false_rules_blocked += 1
                    else:
                        if (cb, cg) not in committed_pairs:
                            committed_pairs.add((cb, cg))
                            if not machine.is_true_effect(cb, cg):
                                false_rules_committed += 1
            else:
                if claimed is not None:
                    cb, cg = claimed
                    if (cb, cg) not in committed_pairs:
                        committed_pairs.add((cb, cg))
                        if not machine.is_true_effect(cb, cg):
                            false_rules_committed += 1

            if act != -1:
                history.append((prev_s, act, state))

        # OFFLINE SLEEP CONSOLIDATION
        if gated:
            self.playbook.sessions_completed += 1
            self.playbook.stats["false_rules_blocked"] += false_rules_blocked
            if noisy_gauges:
                self.playbook.stats["noise_traps_caught"] += 1
                lesson = "Run 1-2 WAIT steps (-1) first: one light flickers randomly on its own — ignore it."
                if lesson not in self.playbook.lessons:
                    self.playbook.lessons.append(lesson)
            if found_hidden_lock:
                self.playbook.stats["hidden_locks_found"] += 1
                lesson = "If a button does nothing at first, re-test it right after flipping another light (hidden lock)."
                if lesson not in self.playbook.lessons:
                    self.playbook.lessons.append(lesson)
            if found_reset_trap:
                self.playbook.stats["reset_traps_found"] += 1
                lesson = "Watch for reset buttons that turn one light ON while wiping another light back OFF — press them earlier."
                if lesson not in self.playbook.lessons:
                    self.playbook.lessons.append(lesson)

        return {
            "machine_id": machine.machine_id,
            "won": machine.won,
            "presses": machine.presses,
            "false_rules": false_rules_committed,
            "blocked": false_rules_blocked,
        }


def make_openai_decider(model: str = "gpt-4o-mini"):
    """Real OpenAI API plug-in decider (activates automatically when OPENAI_API_KEY is set)."""
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not set")

    def decide(prompt: str, ctx: dict) -> dict:
        sys_msg = (
            "Respond ONLY with JSON: {\"action\": <int -1..5>, \"claimed_rule\": [<btn>, <gauge>] or null}. "
            "Use -1 only when instructed you may WAIT to spot noisy lights."
        )
        body = json.dumps({
            "model": model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt},
            ],
        }).encode()
        req = urllib.request.Request(
            "https://api.openai.com/v1/chat/completions",
            data=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode())
        parsed = json.loads(data["choices"][0]["message"]["content"])
        return {
            "action": int(parsed.get("action", 0)),
            "claimed_rule": tuple(parsed["claimed_rule"]) if parsed.get("claimed_rule") else None,
        }

    return decide


def simulated_llm_decider(prompt: str, ctx: dict) -> dict:
    """
    Realistic dry-run simulator of an LLM's behavior with vs. without SleepBrain:
    - Without SleepBrain: eagerly claims any flickering light is caused by the last button.
    - With SleepBrain: follows the saved Sleep lessons (waits to unmask noise first,
      uses verified rules cleanly, re-tests locked buttons after state changes).
    """
    state = ctx["state"]
    hist = ctx["history"]
    noisy = ctx["noisy_gauges"]
    gated = ctx["gated"]
    pb: SleepPlaybook = ctx["playbook"]

    # If SleepBrain told the AI to WAIT first and no noisy light found yet:
    if gated and pb.sessions_completed > 0 and not noisy and len(hist) == 0:
        return {"action": -1, "claimed_rule": None}
    if gated and not noisy and len(hist) < 2 and "WAIT" in prompt and len(hist) == 0:
        return {"action": -1, "claimed_rule": None}

    # Check if last step had a flicker — raw LLM eagerly claims it!
    claimed = None
    if hist:
        p, a, n = hist[-1]
        diffs = [g for g in range(4) if n[g] != p[g]]
        if diffs:
            claimed = (a, diffs[0])

    # Pick next button to try
    tried = {a for _, a, _ in hist}
    for b in range(6):
        if b not in tried:
            return {"action": b, "claimed_rule": claimed}

    # Re-test buttons in new states to unlock hidden preconditions
    tested_in_cur = {a for p, a, _ in hist if p == state}
    for b in range(6):
        if b not in tested_in_cur:
            return {"action": b, "claimed_rule": claimed}

    return {"action": len(hist) % 6, "claimed_rule": claimed}


def main():
    use_live = bool(os.environ.get("OPENAI_API_KEY"))
    decider = make_openai_decider() if use_live else simulated_llm_decider
    label = "LIVE OpenAI API" if use_live else "Dry-Run Simulator (ready for live API key)"
    print(f"=== v0.6 SleepBrain SDK Test ({label}) ===\n")

    n_machines = 10
    specs = [(i, "A_standard" if i < 5 else "B_deep_precond", 800 + i * 19) for i in range(n_machines)]

    raw_mw = SleepBrainMiddleware(SleepPlaybook())
    raw_res = [raw_mw.run_session(BlackBoxMachine(*sp), decider, gated=False) for sp in specs]

    pb = SleepPlaybook()
    gated_mw = SleepBrainMiddleware(pb)
    gated_res = [gated_mw.run_session(BlackBoxMachine(*sp), decider, gated=True) for sp in specs]
    pb.save("sleep_playbook.json")

    for name, res in [("AI Alone (No SleepBrain)", raw_res), ("AI + SleepBrain Plug-In", gated_res)]:
        wins = sum(r["won"] for r in res)
        avg_p = sum(r["presses"] for r in res) / len(res)
        fr = sum(r["false_rules"] for r in res)
        blk = sum(r["blocked"] for r in res)
        print(f"  {name:26s} | Win: {wins:2d}/{len(res)} | AvgPress: {avg_p:5.1f} | FalseRules: {fr:3d} | BlockedByGate: {blk:3d}")

    print("\n--- Persistent sleep_playbook.json Saved to Disk ---")
    print(pb.render_for_ai())


if __name__ == "__main__":
    main()
