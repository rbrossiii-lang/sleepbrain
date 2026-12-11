"""
SleepBrain v1.0 (Day 1): Zero-Template Generalizer & Counterfactual Regression Gate.

Replaces v9.5's hardcoded tag-branching synthesizer with a 100% domain-agnostic
3-stage Sleep compilation pipeline:
  1. `ASTLiteralExtractor`: walks any winning Wake `solve(rows)` AST to identify
     hardcoded dictionary keys (input keys vs. newly created output keys).
  2. Zero-Template Generalization: supports live LLM refactoring (`llm_fn`) with
     up to 2 repair retries AND a deterministic AST-based parameter lifter
     (`ast.NodeTransformer` + `ast.unparse`) that works on ANY Python transform
     without a single hardcoded domain tag.
  3. Counterfactual Regression Gate (`SubprocessSandbox`): verifies the generalized
     function passes BOTH all original Wake evidence AND auto-generated schema-
     perturbed tests (renamed dict keys) before admission into `SkillStore`.
"""

import ast
import copy
from dataclasses import dataclass
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.skill_store import EvidenceCase, SkillRecord, SkillStore


@dataclass
class ExtractedLiterals:
    input_keys: List[str]
    output_only_keys: List[str]
    all_keys: List[str]


class ASTLiteralExtractor:
    """Inspects a Python function AST to find hardcoded dictionary key literals."""

    @staticmethod
    def extract(code: str, sample_input_rows: List[Dict[str, Any]]) -> ExtractedLiterals:
        tree = ast.parse(code)
        sample_keys: Set[str] = set()
        for r in sample_input_rows:
            if isinstance(r, dict):
                sample_keys.update(r.keys())

        seen_order: List[str] = []
        seen_set: Set[str] = set()

        def record(s: str):
            if s and s not in seen_set:
                seen_set.add(s)
                seen_order.append(s)

        for node in ast.walk(tree):
            # Subscript access: r["price"] or nr["growth_pct"] = ...
            if isinstance(node, ast.Subscript):
                sl = node.slice
                if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                    record(sl.value)
            # Dict .get("key", ...) / .pop("key", ...)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("get", "pop", "setdefault") and node.args:
                    a0 = node.args[0]
                    if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                        record(a0.value)

        in_keys = [k for k in seen_order if k in sample_keys]
        out_only = [k for k in seen_order if k not in sample_keys]
        return ExtractedLiterals(input_keys=in_keys, output_only_keys=out_only, all_keys=seen_order)


class _KeyLifterTransformer(ast.NodeTransformer):
    """Rewrites hardcoded dict-key string literals in subscripts/.get() into parameter Names."""

    def __init__(self, literal_to_param: Dict[str, str]):
        self.literal_to_param = literal_to_param

    def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            pname = self.literal_to_param.get(node.slice.value)
            if pname:
                node.slice = ast.Name(id=pname, ctx=ast.Load())
        return node

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        if isinstance(node.func, ast.Attribute) and node.func.attr in ("get", "pop", "setdefault"):
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                pname = self.literal_to_param.get(node.args[0].value)
                if pname:
                    node.args[0] = ast.Name(id=pname, ctx=ast.Load())
        return node


def _slugify_skill_name(description: str) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", description.lower()) if len(w) > 1]
    stop = {"the", "and", "for", "with", "from", "into", "that", "this", "convert", "field", "in", "to", "of"}
    kept = [w for w in words if w not in stop][:4]
    if not kept:
        kept = words[:3] or ["transform"]
    name = "skill_" + "_".join(kept)
    if not name[0].isalpha():
        name = "skill_" + name
    return name


def _extract_code_block(reply: str) -> str:
    m = re.search(r"```(?:python)?\s*\n(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return reply.strip()


def _rename_row_keys(rows: Any, rename_map: Dict[str, str]) -> Any:
    if isinstance(rows, list):
        return [
            {rename_map.get(k, k): v for k, v in r.items()} if isinstance(r, dict) else r
            for r in rows
        ]
    if isinstance(rows, dict):
        return {rename_map.get(k, k): v for k, v in rows.items()}
    return rows


class LLMSkillSynthesizer:
    """
    Domain-agnostic offline Sleep skill generalizer with Counterfactual Regression Gating.
    Works on ANY winning Wake `solve(rows)` function — zero hardcoded domain tags!
    """

    def __init__(
        self,
        store: SkillStore,
        llm_fn: Optional[Callable[[str], str]] = None,
        timeout_s: float = 3.0,
    ):
        self.store = store
        self.llm_fn = llm_fn
        self.timeout_s = timeout_s

    @staticmethod
    def _ast_lift_function(
        solve_code: str,
        fn_name: str,
        docstring: str,
        extracted: ExtractedLiterals,
    ) -> Tuple[str, str, Dict[str, str]]:
        """
        Deterministically lift hardcoded dict-key literals into keyword parameters
        using Python's `ast` module + `ast.unparse`, adding single-dict polymorphism.
        """
        # Strip top-level imports (provided cleanly in sandbox & exported module)
        clean_lines = [
            ln for ln in solve_code.splitlines()
            if not ln.strip().startswith("import ") and not ln.strip().startswith("from ")
        ]
        tree = ast.parse("\n".join(clean_lines))

        target_fn: Optional[ast.FunctionDef] = None
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "solve":
                target_fn = node
                break
        if target_fn is None or not target_fn.args.args:
            raise ValueError("Wake code must define `def solve(rows):`")

        rows_arg_name = target_fn.args.args[0].arg
        literal_to_param: Dict[str, str] = {}
        param_defaults: List[Tuple[str, str]] = []

        for idx, k in enumerate(extracted.input_keys):
            pname = f"field_{idx}" if len(extracted.input_keys) > 1 else "field"
            literal_to_param[k] = pname
            param_defaults.append((pname, k))

        for idx, k in enumerate(extracted.output_only_keys):
            pname = f"out_field_{idx}" if len(extracted.output_only_keys) > 1 else "out_field"
            literal_to_param[k] = pname
            param_defaults.append((pname, k))

        # Rewrite subscript / .get() literals into parameter names
        target_fn = _KeyLifterTransformer(literal_to_param).visit(target_fn)
        target_fn.name = fn_name

        # Append lifted keyword parameters with original literals as defaults
        for pname, default_val in param_defaults:
            target_fn.args.args.append(ast.arg(arg=pname))
            target_fn.args.defaults.append(ast.Constant(value=default_val))

        # Inject docstring + single-dict polymorphic guard at the top of function body
        kw_pass = ", ".join(f"{p}={p}" for p, _ in param_defaults)
        call_tail = f", {kw_pass}" if kw_pass else ""
        guard_stmt = ast.parse(
            f"if isinstance({rows_arg_name}, dict):\n"
            f"    return {fn_name}([{rows_arg_name}]{call_tail})[0]"
        ).body[0]
        doc_stmt = ast.Expr(value=ast.Constant(value=docstring))
        target_fn.body = [doc_stmt, guard_stmt] + target_fn.body

        ast.fix_missing_locations(tree)
        source = ast.unparse(tree)
        sig_params = ", ".join([rows_arg_name] + [f'{p}="{d}"' for p, d in param_defaults])
        signature = f"{fn_name}({sig_params})"
        return source, signature, literal_to_param

    def _verify_with_counterfactuals(
        self,
        source_code: str,
        fn_name: str,
        evidence_cases: List[EvidenceCase],
        literal_to_param: Dict[str, str],
    ) -> Tuple[bool, str]:
        """
        Counterfactual Regression Gate inside SubprocessSandbox:
          1. Must pass 100% of original Wake evidence cases.
          2. Must pass auto-generated schema-perturbed counterfactual tests where
             lifted keys are renamed to brand-new unseen strings!
        """
        safe, reason = HardenedASTGate.check(source_code)
        if not safe:
            return False, f"AST gate failed: {reason}"

        for idx, ev in enumerate(evidence_cases):
            res = SubprocessSandbox.run(
                code=source_code,
                fn_name=fn_name,
                args=tuple(ev.input_args),
                kwargs=ev.input_kwargs,
                timeout_s=self.timeout_s,
            )
            if not res.ok:
                return False, f"Original evidence #{idx} failed: {res.error}"
            if res.value != ev.expected_output:
                return False, f"Original evidence #{idx} mismatch: got {res.value!r}"

            # Counterfactual schema perturbation test (proves true generalization!)
            if literal_to_param and ev.input_args and isinstance(ev.input_args[0], list):
                rename_map = {
                    orig_lit: f"__cf_{i}_{orig_lit}__"
                    for i, orig_lit in enumerate(literal_to_param.keys())
                }
                cf_input = _rename_row_keys(ev.input_args[0], rename_map)
                cf_expected = _rename_row_keys(ev.expected_output, rename_map)
                cf_kwargs = dict(ev.input_kwargs)
                for orig_lit, pname in literal_to_param.items():
                    cf_kwargs[pname] = rename_map[orig_lit]

                cf_res = SubprocessSandbox.run(
                    code=source_code,
                    fn_name=fn_name,
                    args=(cf_input,) + tuple(ev.input_args[1:]),
                    kwargs=cf_kwargs,
                    timeout_s=self.timeout_s,
                )
                if not cf_res.ok:
                    return False, f"Counterfactual test #{idx} failed: {cf_res.error}"
                if cf_res.value != cf_expected:
                    return False, f"Counterfactual test #{idx} mismatch (hardcoded key leaked!)"

        return True, "verified"

    def synthesize(
        self,
        task_description: str,
        wake_code: str,
        sample_input: List[Dict[str, Any]],
        golden_output: Any,
        skill_name: Optional[str] = None,
        day: int = 1,
        persist: bool = True,
    ) -> Tuple[Optional[SkillRecord], str]:
        """
        Generalize a winning Wake `solve(rows)` function into a verified, reusable
        SkillRecord and optionally persist it into `SkillStore`.
        """
        fn_name = skill_name or _slugify_skill_name(task_description)
        extracted = ASTLiteralExtractor.extract(wake_code, sample_input)
        evidence = [
            EvidenceCase(
                input_args=[copy.deepcopy(sample_input)],
                input_kwargs={},
                expected_output=copy.deepcopy(golden_output),
                source="wake",
            )
        ]

        # Build canonical AST-lifted parameter map first so we know the exact counterfactual keys
        try:
            ast_source, ast_sig, lit_map = self._ast_lift_function(
                wake_code, fn_name, task_description, extracted
            )
        except Exception as e:
            return None, f"AST lift failed: {e}"

        chosen_source = None
        chosen_sig = ast_sig

        # Optional Stage 2A: Let live LLM attempt a clean typed refactor (up to 2 tries)
        if self.llm_fn is not None:
            last_err = ""
            for _ in range(2):
                prompt = (
                    f"Refactor this working Python function into a reusable function named `{fn_name}` "
                    f"with exact signature `{ast_sig}`.\n"
                    f"Task: {task_description}\n"
                    f"Original code:\n```python\n{wake_code}\n```\n"
                    f"{('Previous error: ' + last_err) if last_err else ''}\n"
                    f"Return ONLY valid Python code inside ```python```."
                )
                cand_code = _extract_code_block(self.llm_fn(prompt))
                ok, err = self._verify_with_counterfactuals(cand_code, fn_name, evidence, lit_map)
                if ok:
                    chosen_source = cand_code
                    break
                last_err = err

        # Stage 2B: Deterministic AST-lifted version (always counterfactual-verified!)
        if chosen_source is None:
            ok, err = self._verify_with_counterfactuals(ast_source, fn_name, evidence, lit_map)
            if not ok:
                return None, f"Counterfactual verification failed: {err}"
            chosen_source = ast_source

        existing = self.store.get(fn_name)
        version = (existing.version + 1) if existing else 1
        schema_keys = sorted(
            {k for r in sample_input if isinstance(r, dict) for k in r.keys()}
        )

        record = SkillRecord(
            name=fn_name,
            signature=chosen_sig,
            docstring=task_description,
            source_code=chosen_source,
            input_schema_keys=schema_keys,
            evidence=evidence,
            version=version,
            status="active",
            created_day=day,
            last_used_day=day,
        )
        if persist:
            self.store.upsert(record)
        return record, "admitted"
