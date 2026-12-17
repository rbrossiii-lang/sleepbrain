"""
SleepBrain v1.2.0: Zero-Template Generalizer & Counterfactual Regression Gate.

Replaces hardcoded tag-branching synthesizers with a 100% domain-agnostic
3-stage Sleep compilation pipeline:
  1. `ASTLiteralExtractor`: walks any winning Wake `solve(rows)` AST to identify
     hardcoded dictionary keys (input keys vs. newly created output keys).
  2. Zero-Template Generalization: supports live LLM refactoring (`llm_fn`) with
     strict AST signature & single-function purity enforcement, AND a deterministic
     AST parameter lifter (`ast.NodeTransformer` + `ast.unparse`) that works on
     ANY Python transform without a single hardcoded domain tag.
  3. Counterfactual Regression Gate (`SubprocessSandbox`): verifies the generalized
     function passes BOTH all original Wake evidence AND auto-generated schema-
     perturbed tests (renamed dict keys) before admission into `SkillStore`.
"""

import ast
import copy
from dataclasses import dataclass
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from sleepbrain.contracts import validate_contract
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.skill_store import (
    EvidenceCase,
    SkillRecord,
    SkillStore,
    validate_skill_name,
)


@dataclass
class ExtractedLiterals:
    input_keys: List[str]
    output_only_keys: List[str]
    all_keys: List[str]


class ASTLiteralExtractor:
    """Inspects a Python function AST to find hardcoded dictionary key literals."""

    @staticmethod
    def extract(code: str, sample_input_rows: Any) -> ExtractedLiterals:
        tree = ast.parse(code)
        rows_iter = (
            sample_input_rows
            if isinstance(sample_input_rows, list)
            else ([sample_input_rows] if isinstance(sample_input_rows, dict) else [])
        )
        sample_keys: Set[str] = set()
        for r in rows_iter:
            if isinstance(r, dict):
                sample_keys.update(r.keys())

        seen_order: List[str] = []
        seen_set: Set[str] = set()

        def record(s: str):
            if s and s not in seen_set:
                seen_set.add(s)
                seen_order.append(s)

        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript):
                sl = node.slice
                if isinstance(sl, ast.Constant) and isinstance(sl.value, str):
                    record(sl.value)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("get", "pop", "setdefault") and node.args:
                    a0 = node.args[0]
                    if isinstance(a0, ast.Constant) and isinstance(a0.value, str):
                        record(a0.value)
            elif isinstance(node, ast.Dict) and any(k is None for k in node.keys):
                for k in node.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str):
                        record(k.value)

        in_keys = [k for k in seen_order if k in sample_keys]
        out_only = [k for k in seen_order if k not in sample_keys]
        return ExtractedLiterals(input_keys=in_keys, output_only_keys=out_only, all_keys=seen_order)


class _KeyLifterTransformer(ast.NodeTransformer):
    """Rewrites hardcoded dict-key string literals in subscripts/.get()/dict literals into parameter Names."""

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

    def visit_Dict(self, node: ast.Dict) -> ast.AST:
        self.generic_visit(node)
        new_keys = []
        changed = False
        for k in node.keys:
            if isinstance(k, ast.Constant) and isinstance(k.value, str):
                pname = self.literal_to_param.get(k.value)
                if pname:
                    new_keys.append(ast.Name(id=pname, ctx=ast.Load()))
                    changed = True
                    continue
            new_keys.append(k)
        if changed:
            node.keys = new_keys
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
    return name[:60]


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


def _is_pure_single_function_module(code: str, fn_name: str, expected_arg_names: Optional[List[str]] = None) -> Tuple[bool, str]:
    """Ensure module contains ONLY safe imports/docstrings and a single pure top-level FunctionDef."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return False, f"SyntaxError: {e}"
    fn_defs: List[ast.FunctionDef] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            continue
        if isinstance(stmt, ast.FunctionDef):
            fn_defs.append(stmt)
            continue
        return False, f"Forbidden top-level statement `{type(stmt).__name__}` in skill code"
    if len(fn_defs) != 1 or fn_defs[0].name != fn_name:
        return False, f"Skill module must define exactly one top-level function `{fn_name}`"
    fn = fn_defs[0]
    if fn.decorator_list:
        return False, "Decorators are forbidden on compiled skill functions"
    if fn.args.vararg is not None or fn.args.kwarg is not None:
        return False, "*args/**kwargs are forbidden on compiled skill functions"
    for dnode in list(fn.args.defaults) + [d for d in fn.args.kw_defaults if d is not None]:
        try:
            ast.literal_eval(dnode)
        except Exception:
            if not (
                isinstance(dnode, ast.UnaryOp)
                and isinstance(dnode.op, ast.USub)
                and isinstance(dnode.operand, ast.Constant)
                and isinstance(dnode.operand.value, (int, float))
            ):
                return False, "Non-literal default expressions are forbidden on compiled skill functions"
    if expected_arg_names is not None:
        actual_args = [a.arg for a in list(fn.args.posonlyargs) + list(fn.args.args) + list(fn.args.kwonlyargs)]
        if actual_args != expected_arg_names:
            return False, f"Function signature args {actual_args} != expected {expected_arg_names}"
    return True, "ok"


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
    ) -> Tuple[str, str, Dict[str, str], List[str]]:
        """
        Deterministically lift hardcoded dict-key literals into keyword parameters
        using Python's `ast` module + `ast.unparse`, adding single-dict polymorphism.
        """
        ok_gate, reason_gate = HardenedASTGate.check(solve_code)
        if not ok_gate:
            raise ValueError(f"AST gate blocked Wake code: {reason_gate}")

        ok_pure, reason_pure = _is_pure_single_function_module(solve_code, "solve")
        if not ok_pure:
            raise ValueError(reason_pure)

        raw_tree = ast.parse(solve_code)
        target_fn: Optional[ast.FunctionDef] = None
        for node in raw_tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == "solve":
                target_fn = node
                break
        if target_fn is None or not target_fn.args.args:
            raise ValueError("Wake code must define `def solve(rows):`")

        tree = ast.Module(body=[target_fn], type_ignores=[])
        existing_arg_names = {a.arg for a in target_fn.args.args}
        rows_arg_name = target_fn.args.args[0].arg

        def _alloc_param(base: str) -> str:
            cand = base
            n = 1
            while cand in existing_arg_names:
                cand = f"{base}_{n}"
                n += 1
            existing_arg_names.add(cand)
            return cand

        literal_to_param: Dict[str, str] = {}
        param_defaults: List[Tuple[str, str]] = []

        for idx, k in enumerate(extracted.input_keys):
            base = f"field_{idx}" if len(extracted.input_keys) > 1 else "field"
            pname = _alloc_param(base)
            literal_to_param[k] = pname
            param_defaults.append((pname, k))

        for idx, k in enumerate(extracted.output_only_keys):
            base = f"out_field_{idx}" if len(extracted.output_only_keys) > 1 else "out_field"
            pname = _alloc_param(base)
            literal_to_param[k] = pname
            param_defaults.append((pname, k))

        target_fn = _KeyLifterTransformer(literal_to_param).visit(target_fn)
        target_fn.name = fn_name

        for pname, default_val in param_defaults:
            target_fn.args.args.append(ast.arg(arg=pname))
            target_fn.args.defaults.append(ast.Constant(value=default_val))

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
        # Preserve any original parameters before lifted ones in signature text
        orig_count = len(target_fn.args.args) - len(param_defaults)
        orig_defs_offset = orig_count - (len(target_fn.args.defaults) - len(param_defaults))
        sig_items: List[str] = []
        for idx, a in enumerate(target_fn.args.args[:orig_count]):
            if idx >= orig_defs_offset:
                d_node = target_fn.args.defaults[idx - orig_defs_offset]
                sig_items.append(f"{a.arg}={ast.unparse(d_node)}")
            else:
                sig_items.append(a.arg)
        for p, d in param_defaults:
            sig_items.append(f'{p}="{d}"')
        signature = f"{fn_name}({', '.join(sig_items)})"
        expected_args = [a.arg for a in target_fn.args.args]
        return source, signature, literal_to_param, expected_args

    def _verify_with_counterfactuals(
        self,
        source_code: str,
        fn_name: str,
        evidence_cases: List[EvidenceCase],
        literal_to_param: Dict[str, str],
        expected_arg_names: Optional[List[str]] = None,
    ) -> Tuple[bool, str]:
        """
        Counterfactual Regression Gate inside SubprocessSandbox:
          1. Must pass HardenedASTGate & single-function AST purity check.
          2. Must pass 100% of original Wake evidence cases.
          3. Must pass auto-generated schema-perturbed counterfactual tests where
             lifted keys are renamed to brand-new unseen strings!
        """
        safe, reason = HardenedASTGate.check(source_code)
        if not safe:
            return False, f"AST gate failed: {reason}"

        pure, pure_msg = _is_pure_single_function_module(
            source_code, fn_name, expected_arg_names=expected_arg_names
        )
        if not pure:
            return False, f"AST purity check failed: {pure_msg}"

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

            if literal_to_param and ev.input_args and isinstance(ev.input_args[0], (list, dict)):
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
        sample_input: Any,
        golden_output: Any,
        skill_name: Optional[str] = None,
        day: int = 1,
        persist: bool = True,
        input_kwargs: Optional[Dict[str, Any]] = None,
        output_contract: Optional[List[Dict[str, Any]]] = None,
    ) -> Tuple[Optional[SkillRecord], str]:
        """
        Generalize a winning Wake `solve(rows)` function into a verified, reusable
        SkillRecord and optionally persist it into `SkillStore`.
        """
        fn_name = skill_name or _slugify_skill_name(task_description)
        try:
            validate_skill_name(fn_name)
        except ValueError as e:
            return None, str(e)

        ok_con, con_msg = validate_contract(output_contract)
        if not ok_con:
            return None, f"Invalid output_contract: {con_msg}"

        existing = self.store.get(fn_name)
        if persist and existing is not None and existing.status == "quarantined":
            return None, f"Skill `{fn_name}` is quarantined; attach drift fix via SelfHealingSleep"

        extracted = ASTLiteralExtractor.extract(wake_code, sample_input)
        evidence = [
            EvidenceCase(
                input_args=[copy.deepcopy(sample_input)],
                input_kwargs=copy.deepcopy(input_kwargs or {}),
                expected_output=copy.deepcopy(golden_output),
                source="wake",
            )
        ]

        try:
            ast_source, ast_sig, lit_map, expected_args = self._ast_lift_function(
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
                    f"Refactor this working Python function into a single pure function named `{fn_name}` "
                    f"with exact signature `{ast_sig}`.\n"
                    f"Task: {task_description}\n"
                    f"Original code:\n```python\n{wake_code}\n```\n"
                    f"{('Previous error: ' + last_err) if last_err else ''}\n"
                    f"Return ONLY valid Python code inside ```python```."
                )
                cand_code = _extract_code_block(self.llm_fn(prompt))
                ok, err = self._verify_with_counterfactuals(
                    cand_code, fn_name, evidence, lit_map, expected_arg_names=expected_args
                )
                if ok:
                    chosen_source = cand_code
                    break
                last_err = err

        # Stage 2B: Deterministic AST-lifted version (always counterfactual-verified!)
        if chosen_source is None:
            ok, err = self._verify_with_counterfactuals(
                ast_source, fn_name, evidence, lit_map, expected_arg_names=expected_args
            )
            if not ok:
                return None, f"Counterfactual verification failed: {err}"
            chosen_source = ast_source

        def _extract_defaults(src_code: str) -> Dict[str, Any]:
            try:
                t = ast.parse(src_code)
            except SyntaxError:
                return {}
            for nd in t.body:
                if isinstance(nd, ast.FunctionDef):
                    pos = list(nd.args.args)
                    defs = list(nd.args.defaults)
                    res: Dict[str, Any] = {}
                    if defs:
                        for a, d in zip(pos[-len(defs):], defs):
                            try:
                                res[a.arg] = ast.literal_eval(d)
                            except Exception:
                                pass
                    for ka, kd in zip(nd.args.kwonlyargs, nd.args.kw_defaults):
                        if kd is not None:
                            try:
                                res[ka.arg] = ast.literal_eval(kd)
                            except Exception:
                                pass
                    return res
            return {}

        chosen_defaults = _extract_defaults(chosen_source)
        normalized_evidence = [
            EvidenceCase(
                input_args=ev.input_args,
                input_kwargs={**chosen_defaults, **ev.input_kwargs},
                expected_output=ev.expected_output,
                source=ev.source,
            )
            for ev in evidence
        ]

        # If updating an existing active skill via record_trace + dream, verify zero regressions!
        merged_evidence = list(normalized_evidence)
        uses = wins = failures = tokens_saved = 0
        ms_saved = 0.0
        created_day = day
        final_contract = list(output_contract or [])
        if persist and existing is not None:
            old_defaults = _extract_defaults(existing.source_code)
            allowed_new_kw = set(chosen_defaults.keys())
            preserved_prior: List[EvidenceCase] = []
            for prior in existing.evidence:
                full_prior_kw = {**old_defaults, **prior.input_kwargs}
                replay_kw: Dict[str, Any] = {
                    k: v for k, v in full_prior_kw.items() if k in allowed_new_kw
                }
                if len(old_defaults) == 1 and len(allowed_new_kw) == 1:
                    old_k = next(iter(old_defaults.keys()))
                    new_k = next(iter(allowed_new_kw))
                    if old_k not in allowed_new_kw and new_k not in replay_kw and old_k in full_prior_kw:
                        replay_kw[new_k] = full_prior_kw[old_k]
                if existing.is_repo and prior.input_args and isinstance(prior.input_args[0], dict):
                    r_old = SubprocessSandbox.run_repo(
                        code=chosen_source,
                        fn_name=fn_name,
                        files=prior.input_args[0],
                        kwargs=replay_kw,
                        timeout_s=self.timeout_s,
                    )
                else:
                    r_old = SubprocessSandbox.run(
                        code=chosen_source,
                        fn_name=fn_name,
                        args=tuple(prior.input_args),
                        kwargs=replay_kw,
                        timeout_s=self.timeout_s,
                    )
                if not r_old.ok or r_old.value != prior.expected_output:
                    return None, f"Update to active `{fn_name}` regressed prior evidence"
                preserved_prior.append(
                    EvidenceCase(
                        input_args=prior.input_args,
                        input_kwargs=full_prior_kw,
                        expected_output=prior.expected_output,
                        source=prior.source,
                    )
                )
            merged_evidence = preserved_prior + normalized_evidence
            uses = existing.uses
            wins = existing.wins
            failures = existing.failures
            tokens_saved = existing.tokens_saved
            ms_saved = existing.ms_saved
            created_day = existing.created_day
            if not final_contract:
                final_contract = list(existing.output_contract)

        version = (existing.version + 1) if existing else 1
        rows_for_keys = (
            sample_input
            if isinstance(sample_input, list)
            else ([sample_input] if isinstance(sample_input, dict) else [])
        )
        schema_keys = sorted(
            {k for r in rows_for_keys if isinstance(r, dict) for k in r.keys()}
        )

        record = SkillRecord(
            name=fn_name,
            signature=chosen_sig,
            docstring=task_description,
            source_code=chosen_source,
            input_schema_keys=schema_keys,
            evidence=merged_evidence,
            output_contract=final_contract,
            version=version,
            status="active",
            uses=uses,
            wins=wins,
            failures=failures,
            tokens_saved=tokens_saved,
            ms_saved=ms_saved,
            created_day=created_day,
            last_used_day=day,
            is_repo=False,
            depth=existing.depth if existing else 1,
            dependencies=list(existing.dependencies) if existing else [],
            composite_steps=list(existing.composite_steps) if existing else [],
        )
        if persist:
            ok_prom, prom_msg = self.store.promote_skill_version(
                record,
                expected_old_version=existing.version if existing else None,
                forbid_if_quarantined=True,
            )
            if not ok_prom:
                return None, prom_msg
        return record, "admitted"

    def detect_recurring_chains(self, min_occurrences: int = 2) -> Dict[Tuple[str, ...], Any]:
        """Detect recurring multi-tool pipelines queued in `execution_chains`."""
        from sleepbrain.composite import CompositeSkillSynthesizer
        pending = self.store.list_chain_traces(status="pending")
        return CompositeSkillSynthesizer.detect_recurring_chains(pending, min_occurrences=min_occurrences)

    def synthesize_composite(
        self,
        traces: List[Any],
        day: int = 1,
        composite_name: Optional[str] = None,
        persist: bool = True,
    ) -> Tuple[Optional[SkillRecord], str]:
        """Fuse recurring verified multi-tool traces into a single composite Python tool."""
        from sleepbrain.composite import CompositeSkillSynthesizer
        return CompositeSkillSynthesizer(self.store, timeout_s=self.timeout_s).fuse_traces(
            traces,
            day=day,
            composite_name=composite_name,
            persist=persist,
        )
