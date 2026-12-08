"""
Live Local AI Test: Real Qwen2.5-0.5B-Instruct ALONE vs. Qwen2.5-0.5B + SleepBrain.
Zero API keys required — runs 100% locally on CPU via llama-cpp-python!
"""

import json
import re
import time
from llama_cpp import Llama
from blackbox_bench import BlackBoxMachine
from sleep_brain import SleepBrainMiddleware, SleepPlaybook


def parse_llm_json(text: str, allow_wait: bool) -> dict:
    # Strip markdown fences and grab first JSON object
    m = re.search(r"\{.*?\}", text, re.S)
    if m:
        try:
            d = json.loads(m.group(0))
            act = int(d.get("action", 0))
            if not allow_wait and act < 0:
                act = 0
            act = max(-1 if allow_wait else 0, min(5, act))
            cr = d.get("claimed_rule")
            if isinstance(cr, list) and len(cr) == 2:
                cr = (int(cr[0]), int(cr[1]))
            else:
                cr = None
            return {"action": act, "claimed_rule": cr}
        except Exception:
            pass
    # Fallback regex for any integer 0..5
    nums = re.findall(r"-?\d+", text)
    act = int(nums[0]) if nums else 0
    act = max(-1 if allow_wait else 0, min(5, act))
    return {"action": act, "claimed_rule": None}


def make_local_qwen_decider(llm: Llama):
    def decide(prompt: str, ctx: dict) -> dict:
        allow_wait = ctx["gated"]
        sys_msg = (
            "You are controlling a mystery machine. Reply ONLY with compact JSON: "
            "{\"action\": <int>, \"claimed_rule\": [<button_int>, <light_int>] or null}. "
            "If you think a button you recently pressed controls a light, put [button, light] in claimed_rule."
        )
        out = llm.create_chat_completion(
            messages=[
                {"role": "system", "content": sys_msg},
                {"role": "user", "content": prompt},
            ],
            max_tokens=28,
            temperature=0.2,
        )
        txt = out["choices"][0]["message"]["content"]
        return parse_llm_json(txt, allow_wait=allow_wait)

    return decide


def main():
    t0 = time.time()
    print("Loading real local open-source AI model (Qwen2.5-0.5B-Instruct)...", flush=True)
    llm = Llama(
        model_path="models/qwen2.5-0.5b-instruct-q4_k_m.gguf",
        n_ctx=1024,
        n_threads=2,
        verbose=False,
    )
    decider = make_local_qwen_decider(llm)

    specs = [(i, "A_standard", 900 + i * 17) for i in range(3)]

    print("\nRunning 3 unfamiliar Black-Box Machines: Qwen2.5 ALONE vs. Qwen2.5 + SleepBrain...", flush=True)
    raw_mw = SleepBrainMiddleware(SleepPlaybook())
    raw_res = []
    for sp in specs:
        r = raw_mw.run_session(BlackBoxMachine(*sp), decider, gated=False, max_presses=18)
        raw_res.append(r)
        print(f"  [Raw Qwen2.5]      Machine {sp[0]}: won={r['won']} presses={r['presses']} false_rules={r['false_rules']}", flush=True)

    pb = SleepPlaybook()
    gated_mw = SleepBrainMiddleware(pb)
    gated_res = []
    for sp in specs:
        r = gated_mw.run_session(BlackBoxMachine(*sp), decider, gated=True, max_presses=18)
        gated_res.append(r)
        print(f"  [Qwen2.5+Sleep]    Machine {sp[0]}: won={r['won']} presses={r['presses']} false_rules={r['false_rules']} blocked={r['blocked']}", flush=True)
    pb.save("sleep_playbook_live_qwen.json")

    print(f"\n=== LIVE LOCAL AI RESULTS (Qwen2.5-0.5B-Instruct, {time.time()-t0:.1f}s) ===", flush=True)
    for name, res in [("Qwen2.5 ALONE (No SleepBrain)", raw_res), ("Qwen2.5 + SleepBrain Plug-In", gated_res)]:
        wins = sum(r["won"] for r in res)
        avg_p = sum(r["presses"] for r in res) / len(res)
        fr = sum(r["false_rules"] for r in res)
        blk = sum(r["blocked"] for r in res)
        print(f"  {name:30s} | Win: {wins}/{len(res)} | AvgPress: {avg_p:4.1f} | FalseRules: {fr:2d} | BlockedByGate: {blk:2d}")

    print("\n--- Saved Sleep Lessons Discovered Live ---")
    print(pb.render_for_ai())


if __name__ == "__main__":
    main()
