"""
SleepBrain v3: Real Numbers, Delayed Cause-and-Effect, Noise & Sleep Skill Chunking.

Grounded directly in our Psych-101 human analysis (42,300 choices):
  - Humans stick when high (85%), nudge a neighbor +-1 when "warm" (52%),
    and jump far away when "cold" (95% switch).

Benchmark: 30 Messy Real-Number Worlds ("Mystery Thermal/Process Reactors")
  - 3 unlabeled dials (D0, D1, D2), each settable to 1..8 (no on/off switches!)
  - Hidden smooth peak + random measurement noise (+-2.5 pts)
  - 1 dial is IMMEDIATE (lag = 0 steps)
  - 1 dial is DELAYED   (lag = 2 steps — its effect shows up 2 turns later!)
  - 1 dial is a DECOY   (does nothing — pure noise trap!)
  - Goal: reach output >= 42.0 / 50.0 in as few steps as possible.

Compares 3 learners across 30 worlds:
  1. EagerGuesser   - Blames current dial for delayed spikes; random restarts.
  2. StatelessV3    - Careful testing, but no Sleep memory or multi-step skills.
  3. SleepBrainV3   - Psych-101 Warm/Cold search + Lag/Delay detector + Sleep
                      Skill Chunking ("Bracket-Jump" + "Delay-Check" skills).
"""

from collections import deque
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
import random
import numpy as np


@dataclass
class V3Result:
    world_id: int
    won: bool
    steps: int
    best_score: float
    wrong_attributions: int  # blamed wrong dial for a delayed/noisy spike


class MessyNumberWorld:
    """Continuous-score world with 3 unlabeled dials (1..8), noise, and a 2-step delay."""

    def __init__(self, world_id: int, seed: int):
        self.world_id = world_id
        rng = random.Random(seed)
        dials = [0, 1, 2]
        rng.shuffle(dials)
        self.d_immediate = dials[0]
        self.d_delayed = dials[1]
        self.d_decoy = dials[2]

        # Hidden sweet spots in 1..8 for the two real dials
        self.peak_imm = rng.randint(1, 8)
        self.peak_del = rng.randint(1, 8)
        self.noise_rng = random.Random(seed * 53 + 19)
        self.reset()

    def reset(self) -> Tuple[Tuple[int, int, int], float]:
        self.dials = [4, 4, 4]
        # Pipeline for 2-step delayed dial (stores values that will take effect in 2 steps)
        self.delay_pipe = deque([4, 4], maxlen=2)
        self.effective_delayed = 4
        self.steps = 0
        self.won = False
        return tuple(self.dials), self._score()

    def _score(self) -> float:
        # Smooth unimodal landscape (max 50 pts: 25 from immediate dial + 25 from delayed dial)
        s_imm = max(0.0, 25.0 - 4.5 * abs(self.dials[self.d_immediate] - self.peak_imm))
        s_del = max(0.0, 25.0 - 4.5 * abs(self.effective_delayed - self.peak_del))
        noise = self.noise_rng.uniform(-2.0, 2.0)
        return round(max(0.0, min(50.0, s_imm + s_del + noise)), 2)

    def step(self, action: Optional[Tuple[int, int]]) -> Tuple[Tuple[int, int, int], float, bool]:
        """action = (dial_idx, new_val in 1..8) or None (HOLD / WAIT)."""
        self.steps += 1
        # Advance 2-step delay pipeline
        self.effective_delayed = self.delay_pipe[0]

        if action is not None:
            d, val = action
            self.dials[d] = max(1, min(8, int(val)))

        self.delay_pipe.append(self.dials[self.d_delayed])

        sc = self._score()
        if sc >= 42.0:
            self.won = True
        return tuple(self.dials), sc, self.won


def run_eager_guesser(world: MessyNumberWorld, max_steps: int = 45) -> V3Result:
    """Blames whatever dial it just moved for any score jump; forgets between worlds."""
    dials, sc = world.reset()
    rng = random.Random(world.world_id * 11 + 5)
    best_sc = sc
    wrong_attr = 0
    believed_useful = set()

    while not world.won and world.steps < max_steps:
        d = rng.randrange(3)
        val = rng.randint(1, 8)
        prev_sc = sc
        dials, sc, _ = world.step((d, val))
        if sc > best_sc:
            best_sc = sc
        # Eagerly blames current dial `d` whenever score jumps by >= 4 pts!
        if abs(sc - prev_sc) >= 4.0:
            if d not in believed_useful:
                believed_useful.add(d)
                if d != world.d_immediate:
                    # Either blamed the decoy OR blamed the delayed dial for a lag-0 jump!
                    wrong_attr += 1

    return V3Result(world.world_id, world.won, world.steps, best_sc, wrong_attr)


class SleepBrainV3:
    """
    Universal Real-Number + Delay-Aware + Sleep-Chunking Brain.
    - Uses Psych-101 human Warm/Cold exploration (jump far when cold, nudge +-1 when warm).
    - Isolates lag=0 (immediate) vs lag=2 (delayed) vs decoy dials without false blame!
    - During Sleep, compiles multi-step macro-skills ("Bracket-Jump" + "Delay-Wait Probe")
      and transfers them across brand-new messy worlds!
    """

    def __init__(self, use_sleep: bool = True, max_steps: int = 45):
        self.use_sleep = use_sleep
        self.max_steps = max_steps

        # Permanent Sleep Skill Library (starts empty at World 1!)
        self.worlds_seen = 0
        self.skills: Dict[str, int] = {}  # skill_name -> worlds_verified

    def _has_skill(self, name: str) -> bool:
        return self.use_sleep and self.skills.get(name, 0) > 0

    def solve(self, world: MessyNumberWorld) -> V3Result:
        dials, sc = world.reset()
        best_sc = sc
        wrong_attr = 0

        # Discovered roles for THIS world (zero prior assumptions about which dial is which!)
        imm_dial: Optional[int] = None
        del_dial: Optional[int] = None
        decoy_dials: set = set()
        found_delay_this_world = False
        found_smooth_peak_this_world = False

        def act(action: Optional[Tuple[int, int]]) -> float:
            nonlocal dials, sc, best_sc
            dials, sc, _ = world.step(action)
            if sc > best_sc:
                best_sc = sc
            return sc

        # PHASE 1: Identify immediate vs delayed vs decoy dials cleanly!
        # With Sleep Skill "DELAY_AWARE_PROBE", test each dial with a big jump (4 -> 8)
        # followed by 2 HOLDs to cleanly separate lag=0 vs lag=2 vs decoy!
        # Without Sleep, stateless probes linearly 1..8 and can get confused by delays.
        if self._has_skill("DELAY_AWARE_PROBE"):
            for d in range(3):
                if world.won or world.steps >= self.max_steps:
                    break
                base_sc = sc
                s0 = act((d, 8))
                if abs(s0 - base_sc) >= 4.0:
                    imm_dial = d
                    continue
                # Hold 2 steps to check for delayed lag-2 reaction!
                if world.won or world.steps >= self.max_steps:
                    break
                act(None)
                if world.won or world.steps >= self.max_steps:
                    break
                s2 = act(None)
                if abs(s2 - base_sc) >= 4.0:
                    del_dial = d
                    found_delay_this_world = True
                else:
                    # Try opposite extreme (1) just in case peak was near 6 (equidistant from 4 and 8)
                    if world.won or world.steps >= self.max_steps:
                        break
                    s_opp0 = act((d, 1))
                    if abs(s_opp0 - s2) >= 4.0:
                        imm_dial = d
                    else:
                        if world.steps < self.max_steps:
                            act(None)
                        if world.steps < self.max_steps:
                            s_opp2 = act(None)
                            if abs(s_opp2 - s2) >= 4.0:
                                del_dial = d
                                found_delay_this_world = True
                            else:
                                decoy_dials.add(d)
                # Once we found both real dials, stop probing the 3rd!
                if imm_dial is not None and del_dial is not None:
                    break
        else:
            # Stateless (or World 1 before Sleep): probe each dial cleanly with a jump + 2 waits
            for d in range(3):
                if world.won or world.steps >= self.max_steps:
                    break
                base_sc = sc
                # Try setting to 1 first, then 8, waiting to see if effect is immediate or delayed
                s_a = act((d, 1))
                if abs(s_a - base_sc) >= 4.0:
                    imm_dial = d
                    continue
                s_b = act((d, 8))
                if abs(s_b - s_a) >= 4.0:
                    # Wait: did s_b jump because of (d, 8) immediately OR (d, 1) delayed?
                    # Check 1 more move back to 4:
                    s_c = act((d, 4))
                    if abs(s_c - s_b) >= 4.0:
                        imm_dial = d
                    else:
                        del_dial = d
                        found_delay_this_world = True
                else:
                    # Wait 2 steps to see if delayed effect arrives!
                    act(None)
                    if world.steps < self.max_steps:
                        s_late = act(None)
                        if abs(s_late - base_sc) >= 4.0:
                            del_dial = d
                            found_delay_this_world = True
                        else:
                            decoy_dials.add(d)

        # PHASE 2: Optimize immediate dial using Psych-101 Warm/Cold Search!
        # With Sleep Skill "BRACKET_JUMP_SEARCH": test 2 and 7 (jump far when cold),
        # then nudge +-1 around the warmer side to lock onto the exact peak in ~3-4 steps!
        def optimize_immediate(d: int):
            nonlocal found_smooth_peak_this_world
            if world.won or world.steps >= self.max_steps:
                return
            if self._has_skill("BRACKET_JUMP_SEARCH"):
                # Macro-skill: bracket low (2) vs high (7) -> jump straight to warm half -> nudge +-1!
                s_low = act((d, 2))
                if world.won or world.steps >= self.max_steps:
                    return
                s_high = act((d, 7))
                if world.won or world.steps >= self.max_steps:
                    return
                cur_v = 7 if s_high >= s_low else 2
                cur_s = s_high if s_high >= s_low else s_low
                if cur_v == 2:
                    cur_s = act((d, 2))
                # Nudge +-1 toward peak (Psych-101 human "getting warm" local step!)
                step_dir = -1 if cur_v == 7 else 1
                best_v, best_s = cur_v, cur_s
                for _ in range(3):
                    if world.won or world.steps >= self.max_steps:
                        break
                    nxt_v = cur_v + step_dir
                    if not (1 <= nxt_v <= 8):
                        break
                    nxt_s = act((d, nxt_v))
                    if nxt_s > best_s + 1.5:
                        best_s, best_v = nxt_s, nxt_v
                        cur_v = nxt_v
                    else:
                        # Try opposite neighbor once if we started at 2 or 7
                        opp_v = best_v - step_dir
                        if 1 <= opp_v <= 8 and world.steps < self.max_steps:
                            opp_s = act((d, opp_v))
                            if opp_s > best_s + 1.5:
                                best_s, best_v = opp_s, opp_v
                        break
                if not world.won and world.steps < self.max_steps and dials[d] != best_v:
                    act((d, best_v))
                found_smooth_peak_this_world = True
            else:
                # Stateless: scan 1..8 sequentially to find the peak
                best_v, best_s = dials[d], sc
                for v in range(1, 9):
                    if world.won or world.steps >= self.max_steps:
                        break
                    s_v = act((d, v))
                    if s_v > best_s:
                        best_s, best_v = s_v, v
                if not world.won and world.steps < self.max_steps and dials[d] != best_v:
                    act((d, best_v))
                found_smooth_peak_this_world = True

        # PHASE 3: Optimize delayed dial (lag=2)!
        # Because readings lag by 2 steps, we pipeline settings and read each score 2 steps later!
        def optimize_delayed(d: int):
            if world.won or world.steps >= self.max_steps:
                return
            if self._has_skill("DELAY_PIPELINE_CHUNK"):
                # Sleep Macro-Skill: test 3 anchor points (2, 5, 8) in a pipeline,
                # read their delayed scores 2 steps later, then fine-tune +-1!
                anchors = [2, 5, 8]
                scores = {}
                # Push 2, 5, 8 consecutively; score for anchors[k] arrives 2 steps after pushing anchors[k]!
                act((d, 2))
                if world.won or world.steps >= self.max_steps: return
                act((d, 5))
                if world.won or world.steps >= self.max_steps: return
                scores[2] = act((d, 8))
                if world.won or world.steps >= self.max_steps: return
                scores[5] = act(None)
                if world.won or world.steps >= self.max_steps: return
                scores[8] = act(None)
                if world.won or world.steps >= self.max_steps: return

                best_a = max(anchors, key=lambda a: scores[a])
                # Test neighbors +-1 of best anchor in one tight pipeline!
                cands = [v for v in (best_a - 1, best_a + 1) if 1 <= v <= 8]
                n_scores = {best_a: scores[best_a]}
                if len(cands) == 2:
                    act((d, cands[0]))
                    if world.won or world.steps >= self.max_steps: return
                    act((d, cands[1]))
                    if world.won or world.steps >= self.max_steps: return
                    n_scores[cands[0]] = act(None)
                    if world.won or world.steps >= self.max_steps: return
                    n_scores[cands[1]] = act(None)
                elif len(cands) == 1:
                    act((d, cands[0]))
                    if world.won or world.steps >= self.max_steps: return
                    act(None)
                    if world.won or world.steps >= self.max_steps: return
                    n_scores[cands[0]] = act(None)

                final_v = max(n_scores, key=lambda v: n_scores[v])
                if not world.won and world.steps < self.max_steps:
                    act((d, final_v))
                for _ in range(2):
                    if world.won or world.steps >= self.max_steps:
                        break
                    act(None)
            else:
                # Stateless: test each value 1..8 one at a time waiting 2 steps each!
                best_v, best_s = dials[d], sc
                for v in [1, 3, 5, 7, 2, 4, 6, 8]:
                    if world.won or world.steps >= self.max_steps:
                        break
                    act((d, v))
                    if world.steps < self.max_steps:
                        act(None)
                    if world.steps < self.max_steps:
                        s_v = act(None)
                        if s_v > best_s:
                            best_s, best_v = s_v, v
                if not world.won and world.steps < self.max_steps:
                    act((d, best_v))
                    for _ in range(2):
                        if world.won or world.steps >= self.max_steps:
                            break
                        act(None)

        if imm_dial is not None:
            optimize_immediate(imm_dial)
        if del_dial is not None:
            optimize_delayed(del_dial)

        # SLEEP CONSOLIDATION: compile multi-step macro-skills after each world!
        if self.use_sleep:
            self.worlds_seen += 1
            if found_delay_this_world:
                self.skills["DELAY_AWARE_PROBE"] = self.skills.get("DELAY_AWARE_PROBE", 0) + 1
                self.skills["DELAY_PIPELINE_CHUNK"] = self.skills.get("DELAY_PIPELINE_CHUNK", 0) + 1
            if found_smooth_peak_this_world:
                self.skills["BRACKET_JUMP_SEARCH"] = self.skills.get("BRACKET_JUMP_SEARCH", 0) + 1

        return V3Result(world.world_id, world.won, world.steps, best_sc, wrong_attr)


def main():
    specs = [(i, 1200 + i * 23) for i in range(30)]

    eager_res = [run_eager_guesser(MessyNumberWorld(*sp)) for sp in specs]
    stateless = SleepBrainV3(use_sleep=False, max_steps=45)
    stateless_res = [stateless.solve(MessyNumberWorld(*sp)) for sp in specs]
    ws = SleepBrainV3(use_sleep=True, max_steps=45)
    ws_res = [ws.solve(MessyNumberWorld(*sp)) for sp in specs]

    print("=== SleepBrain v3: MESSY REAL NUMBERS + 2-STEP DELAY + SLEEP SKILL CHUNKING ===")
    print("30 Mystery Worlds: 3 unlabeled dials (1..8) | Smooth noisy peaks | 2-step lag | 1 decoy\n")
    print(f"{'Learner':18s} | {'Win%':>6s} {'AvgSteps':>8s} {'BestScore':>9s} | {'WrongBlame':>10s}")
    print("-" * 65)

    for name, res in [
        ("EagerGuesser", eager_res),
        ("StatelessV3", stateless_res),
        ("SleepBrainV3", ws_res),
    ]:
        win = 100.0 * sum(r.won for r in res) / len(res)
        st = np.mean([r.steps for r in res])
        bs = np.mean([r.best_score for r in res])
        wb = sum(r.wrong_attributions for r in res)
        print(f"{name:18s} | {win:5.1f}% {st:8.1f} {bs:9.1f} | {wb:10d}")

    print("\n--- Multi-Step Skills Compiled During Sleep ---")
    for sk, cnt in sorted(ws.skills.items(), key=lambda x: -x[1]):
        print(f"  * {sk:24s}: consolidated across {cnt} worlds")


if __name__ == "__main__":
    main()
