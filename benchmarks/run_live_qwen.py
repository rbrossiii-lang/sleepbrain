"""
Live Local AI Benchmark: Qwen2.5-1.5B-Instruct ALONE vs. Qwen2.5-1.5B + SleepBrain v4.
100% free, runs locally on CPU with zero API keys!
"""

import os
import time
from sleepbrain import ControlPanelWorld, SleepBrain, SleepPlaybook, LocalQwenAdapter


def run_raw_qwen(world: ControlPanelWorld, adapter: LocalQwenAdapter, max_steps: int = 16) -> dict:
    state = world.reset()
    actions = world.available_actions()
    hist = []
    while not world.won and world.steps < max_steps:
        recent = hist[-6:]
        hist_txt = "\n".join(f"  {p} --({a})--> {n}" for p, a, n in recent)
        prompt = (
            f"Mystery control panel. Goal: turn all real lights ON (1).\n"
            f"Current lights: {state}\n"
            f"Recent history:\n{hist_txt or '  (none)'}\n"
            f"Pick ONE button from {actions}."
        )
        act = adapter(prompt, {"untested": actions, "state": state})
        prev = state
        state, _ = world.step(act)
        hist.append((prev, act, state))
    return {"world_id": world.world_id, "won": world.won, "steps": world.steps}


def main():
    model_path = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    if not os.path.exists(model_path):
        raise FileNotFoundError(f"Model not found at {model_path}")

    t0 = time.time()
    print("Loading live local open-source AI: Qwen2.5-1.5B-Instruct (3x larger than 0.5B)...", flush=True)
    adapter = LocalQwenAdapter(model_path, n_ctx=1024, n_threads=2)

    seeds = [901, 918, 935]
    print("\nRunning 3 Mystery Control Panels: Raw Qwen2.5-1.5B vs. Qwen2.5-1.5B + SleepBrain v4...", flush=True)

    raw_res = []
    for i, sd in enumerate(seeds):
        r = run_raw_qwen(ControlPanelWorld(i, seed=sd), adapter, max_steps=16)
        raw_res.append(r)
        print(f"  [Raw Qwen2.5-1.5B]          World {i}: won={r['won']} steps={r['steps']}", flush=True)

    pb = SleepPlaybook()
    brain = SleepBrain(playbook=pb, use_sleep=True, max_steps=16)
    sb_res = []
    for i, sd in enumerate(seeds):
        r = brain.solve(ControlPanelWorld(i, seed=sd), llm_decider=adapter, max_steps=16)
        sb_res.append(r)
        print(f"  [Qwen2.5-1.5B + SleepBrain] World {i}: won={r.won} steps={r.steps} blocked_loops={r.blocked_loops}", flush=True)

    pb.save("sleep_playbook_qwen1.5b.json")

    raw_w = sum(r["won"] for r in raw_res)
    sb_w = sum(r.won for r in sb_res)
    raw_st = sum(r["steps"] for r in raw_res) / len(raw_res)
    sb_st = sum(r.steps for r in sb_res) / len(sb_res)
    blk = sum(r.blocked_loops for r in sb_res)

    print(f"\n=== LIVE QWEN2.5-1.5B RESULTS ({time.time()-t0:.1f}s) ===", flush=True)
    print(f"  Raw Qwen2.5-1.5B ALONE      | Win: {raw_w}/3 | AvgSteps: {raw_st:4.1f}", flush=True)
    print(f"  Qwen2.5-1.5B + SleepBrain v4| Win: {sb_w}/3 | AvgSteps: {sb_st:4.1f} | LoopsBlocked: {blk}", flush=True)
    print("\n" + pb.render_for_ai(), flush=True)


if __name__ == "__main__":
    main()
