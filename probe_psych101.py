"""
Extract real human noisy-number exploration & rule-switching patterns from Psych-101.

Uses `schulz2020finding/exp5.csv` (141 humans x 30 rounds x 10 trials = 42,300 choices)
where humans pick options 1..8 to discover noisy continuous rewards (0..50) across
resetting worlds — directly informing SleepBrain v3's continuous-number exploration!
"""

import re
import numpy as np
import pandas as pd


def main():
    df = pd.read_parquet("data/psych101_0001.parquet")
    sub = df[df["experiment"] == "schulz2020finding/exp5.csv"]
    print(f"Analyzing Psych-101 `schulz2020finding/exp5.csv`: {len(sub)} humans")

    # Parse (option, reward) pairs per round
    # Pattern: "You press <<1>> and receive 23 points."
    round_split = re.compile(r"You are playing round \d+:")
    trial_pat = re.compile(r"You press <<(\d+)>>.*?(\d+(?:\.\d+)?)\s+points")

    stay_after_high = []   # reward >= 35
    stay_after_mid = []    # 20 <= reward < 35
    stay_after_low = []    # reward < 20
    local_step_after_mid = []  # |next_opt - cur_opt| == 1 when switching
    local_step_after_low = []
    round_rewards_early = []   # rounds 1-5
    round_rewards_late = []    # rounds 26-30

    total_trials = 0
    for txt in sub["text"]:
        rounds = round_split.split(txt)[1:]
        for r_idx, rtxt in enumerate(rounds):
            pairs = [(int(a), float(b)) for a, b in trial_pat.findall(rtxt)]
            if len(pairs) < 2:
                continue
            total_trials += len(pairs)
            mean_r = np.mean([b for _, b in pairs])
            if r_idx < 5:
                round_rewards_early.append(mean_r)
            elif r_idx >= 25:
                round_rewards_late.append(mean_r)

            for (a1, r1), (a2, r2) in zip(pairs[:-1], pairs[1:]):
                stayed = 1 if a2 == a1 else 0
                dist = abs(a2 - a1)
                if r1 >= 35:
                    stay_after_high.append(stayed)
                elif r1 >= 20:
                    stay_after_mid.append(stayed)
                    if not stayed:
                        local_step_after_mid.append(1 if dist == 1 else 0)
                else:
                    stay_after_low.append(stayed)
                    if not stayed:
                        local_step_after_low.append(1 if dist == 1 else 0)

    print(f"Parsed {total_trials:,} real human number-exploration choices!\n")
    print("1. When do humans STICK vs. SWITCH after seeing a noisy number (0..50)?")
    print(f"   High reward (>=35) : STICK {100*np.mean(stay_after_high):5.1f}%  | SWITCH {100*(1-np.mean(stay_after_high)):5.1f}%")
    print(f"   Mid reward (20-34) : STICK {100*np.mean(stay_after_mid):5.1f}%  | SWITCH {100*(1-np.mean(stay_after_mid)):5.1f}%")
    print(f"   Low reward (<20)   : STICK {100*np.mean(stay_after_low):5.1f}%  | SWITCH {100*(1-np.mean(stay_after_low)):5.1f}%")

    print("\n2. When humans SWITCH, do they test a NEIGHBOR (+-1) or JUMP far away?")
    print(f"   After Mid reward (20-34) : Neighbor (+-1) {100*np.mean(local_step_after_mid):5.1f}%  (random chance ~25%)")
    print(f"   After Low reward (<20)   : Neighbor (+-1) {100*np.mean(local_step_after_low):5.1f}%  (random chance ~25%)")

    print("\n3. Cross-World Meta-Learning (Rounds 1-5 vs Rounds 26-30, even though rewards reset every round!):")
    print(f"   Early rounds (1-5)   mean score: {np.mean(round_rewards_early):.2f} pts")
    print(f"   Late rounds  (26-30) mean score: {np.mean(round_rewards_late):.2f} pts ({np.mean(round_rewards_late)-np.mean(round_rewards_early):+.2f} pts)")


if __name__ == "__main__":
    main()
