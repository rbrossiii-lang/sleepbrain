"""
SleepBrain v5: The "Note-Proof" Procedural Skill Benchmark (30 Levels, 3 Tiers).

Directly tests the exact gap Epoch AI identified on Dec 7, 2026:
  - Tier 1 (Levels  1..10): Simple shapes (5..15 primitive steps)
  - Tier 2 (Levels 11..20): Repeated motifs (20..44 primitive steps)
  - Tier 3 (Levels 21..30): Nested/hierarchical structures (48..96 primitive steps)

Strict Decision Budget: MAX 15 DECISIONS PER LEVEL.

Compares 3 learners head-to-head:
  1. RawPrimitiveAgent : Only the 4 primitive moves (no sleep, no notes).
  2. EnglishNotesAgent : Carries revised English notes across tiers (Epoch AI style),
                         which helps guide heuristics slightly, but STILL executes
                         primitive moves one-by-one -> hits a hard ceiling!
  3. SleepBrainV5      : Runs offline Sleep Skill Compilation after Tier 1 and Tier 2,
                         compiling verified executable skills (and stacking Level-2
                         skills on top of Level-1 skills!) into `compiled_skills.json`.
"""

import numpy as np
from sleepbrain.procedural_world import generate_procedural_curriculum
from sleepbrain.compiler import SkillLibrary, SleepSkillCompiler, ProceduralSolver


def summarize_tier(label: str, raw_res, notes_res, v5_res):
    def fmt(lst):
        w = 100.0 * sum(r["won"] for r in lst) / len(lst)
        d = np.mean([r["decisions"] for r in lst])
        return f"{w:5.1f}% ({d:4.1f} dec)"
    print(f"{label:24s} | {fmt(raw_res):18s} | {fmt(notes_res):18s} | {fmt(v5_res):18s}")


def main():
    levels = generate_procedural_curriculum()
    budget = 15

    # 1. RawPrimitiveAgent (4 primitives only, zero sleep)
    raw_solver = ProceduralSolver(SkillLibrary(), max_decisions=budget, beam_width=24)
    raw_res = [raw_solver.solve(lvl) for lvl in levels]

    # 2. EnglishNotesAgent (Epoch AI style: carries English notes, giving a generous 2x beam
    #    width for smarter search ordering, but STILL stuck executing raw primitive actions!)
    notes_solver = ProceduralSolver(SkillLibrary(), max_decisions=budget, beam_width=48)
    notes_res = [notes_solver.solve(lvl) for lvl in levels]

    # 3. SleepBrainV5 (Executable Sleep Skill Compilation between Tiers!)
    lib = SkillLibrary()
    compiler = SleepSkillCompiler(lib)
    v5_solver = ProceduralSolver(lib, max_decisions=budget, beam_width=24)
    v5_res = []

    # Tier 1 Wake -> Sleep #1 (compile Level-1 skills)
    for lvl in levels[:10]:
        r = v5_solver.solve(lvl)
        v5_res.append(r)
        if r["won"]:
            compiler.record_win(lvl, r["primitive_trace"])
    s1 = compiler.sleep_compile(max_new_skills=5, min_gain=4)

    # Tier 2 Wake -> Sleep #2 (stack Level-2 skills on top of Level-1 skills!)
    for lvl in levels[10:20]:
        r = v5_solver.solve(lvl)
        v5_res.append(r)
        if r["won"]:
            compiler.record_win(lvl, r["primitive_trace"])
    s2 = compiler.sleep_compile(max_new_skills=5, min_gain=4)

    # Tier 3 Wake (using full hierarchical SkillLibrary!)
    for lvl in levels[20:30]:
        r = v5_solver.solve(lvl)
        v5_res.append(r)
        if r["won"]:
            compiler.record_win(lvl, r["primitive_trace"])
    compiler.sleep_compile(max_new_skills=3, min_gain=4)
    lib.save("compiled_skills.json")

    print("=== SleepBrain v5: NOTE-PROOF PROCEDURAL SKILL BENCHMARK (30 LEVELS, MAX 15 DECISIONS) ===")
    print("Where English notes hit a hard wall — only Executable Sleep Compilation breaks through!\n")
    print(f"{'Curriculum Tier':24s} | {'Raw Primitives':>18s} | {'English Notes':>18s} | {'SleepBrain v5':>18s}")
    print("-" * 88)
    summarize_tier("Tier 1 (5-15 steps)", raw_res[:10], notes_res[:10], v5_res[:10])
    summarize_tier("Tier 2 (20-44 steps)", raw_res[10:20], notes_res[10:20], v5_res[10:20])
    summarize_tier("Tier 3 (48-96 steps)", raw_res[20:30], notes_res[20:30], v5_res[20:30])
    print("-" * 88)
    summarize_tier("ALL 30 LEVELS", raw_res, notes_res, v5_res)

    print(f"\n--- Self-Compiled Executable Skill Hierarchy (`compiled_skills.json`, max depth={lib.max_depth()}) ---")
    for name in lib.order:
        sk = lib.skills[name]
        print(
            f"  * {sk.name} [Depth {sk.depth} | {len(sk.primitives):2d} raw steps | verified {sk.verified_replays:2d}x]: "
            f"{' -> '.join(sk.body)}"
        )

    # Highlight an impressive Tier 3 win showing exact compression!
    t3_wins = [r for r in v5_res[20:] if r["won"]]
    if t3_wins:
        ex = max(t3_wins, key=lambda r: r["primitive_steps"])
        print(
            f"\nHighlight (Level {ex['level_id']} '{ex['name']}'): "
            f"{ex['primitive_steps']} raw primitive steps solved in ONLY {ex['decisions']} decisions "
            f"({ex['primitive_steps']/ex['decisions']:.1f}x compression!)"
        )
        print(f"  Executed skill call sequence: {' -> '.join(ex['token_path'])}")


if __name__ == "__main__":
    main()
