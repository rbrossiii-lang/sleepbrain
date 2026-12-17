"""
SleepBrain v1.3.0: Zero-Template Composite Skill Chaining & Dependency Fusion.

Detects recurring multi-tool chains (`skill_A -> skill_B -> skill_C`) in
persisted `execution_chains`, fuses them into self-contained, AST-verified,
single-call Python composite tools during Sleep, validates them with
Counterfactual Schema-Perturbation + merged declarative contracts inside
`SubprocessSandbox`, and supports automatic re-fusion when any constituent
dependency self-heals from `v1` to `v2`.
"""

import ast
import builtins
import copy
import math
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from sleepbrain.contracts import MAX_CONTRACT_RULES, evaluate_contract, validate_contract
from sleepbrain.llm_synthesizer import _is_pure_single_function_module, _rename_row_keys
from sleepbrain.sandbox import HardenedASTGate, SubprocessSandbox
from sleepbrain.skill_store import (
    ChainTraceRecord,
    EvidenceCase,
    SkillRecord,
    SkillStore,
    validate_skill_name,
)

_SAFE_BUILTIN_NAMES: Set[str] = set(dir(builtins))


def _is_valid_const_default(val: Any) -> bool:
    if isinstance(val, float):
        return math.isfinite(val)
    return isinstance(val, (int, str, bool, type(None)))


def _imported_bound_names(stmt: ast.stmt) -> Dict[str, str]:
    """Return mapping `{local_bound_name: canonical_stmt_dump}` for an import statement."""
    out: Dict[str, str] = {}
    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            bname = alias.asname or alias.name.split(".")[0]
            out[bname] = f"import {alias.name}"
    elif isinstance(stmt, ast.ImportFrom):
        mod = stmt.module or ""
        for alias in stmt.names:
            bname = alias.asname or alias.name
            out[bname] = f"from {mod} import {alias.name}"
    return out


def _collect_bound_names_in_node(node: ast.AST) -> Set[str]:
    bound: Set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
            bound.add(sub.name)
            for a in sub.args.posonlyargs + sub.args.args + sub.args.kwonlyargs:
                bound.add(a.arg)
            if sub.args.vararg:
                bound.add(sub.args.vararg.arg)
            if sub.args.kwarg:
                bound.add(sub.args.kwarg.arg)
        elif isinstance(sub, ast.Lambda):
            for a in sub.args.posonlyargs + sub.args.args + sub.args.kwonlyargs:
                bound.add(a.arg)
            if sub.args.vararg:
                bound.add(sub.args.vararg.arg)
            if sub.args.kwarg:
                bound.add(sub.args.kwarg.arg)
        elif isinstance(sub, ast.Name) and isinstance(sub.ctx, (ast.Store, ast.Del)):
            bound.add(sub.id)
        elif isinstance(sub, ast.ExceptHandler) and sub.name:
            bound.add(sub.name)
        elif isinstance(sub, (ast.Import, ast.ImportFrom)):
            for alias in sub.names:
                bound.add(alias.asname or alias.name.split(".")[0])
    return bound


def _find_free_vars(fn_node: ast.FunctionDef, top_imported: Set[str]) -> Set[str]:
    """Find any loaded identifier inside `fn_node` not bound locally, imported, or builtin."""
    allowed = _collect_bound_names_in_node(fn_node) | top_imported | _SAFE_BUILTIN_NAMES
    free: Set[str] = set()
    for sub in ast.walk(fn_node):
        if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load):
            if sub.id not in allowed:
                free.add(sub.id)
    return free


class _SelfCallRenamer(ast.NodeTransformer):
    """Rename direct and indirect references (`fn_name`) inside an inlined step helper."""

    def __init__(self, old_name: str, new_name: str):
        self.old_name = old_name
        self.new_name = new_name

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if node.id == self.old_name and isinstance(node.ctx, ast.Load):
            node.id = self.new_name
        return node


def _extract_fn_defaults(fn_node: ast.FunctionDef) -> Dict[str, Any]:
    def _const_val(node: Optional[ast.AST]) -> Tuple[bool, Any]:
        if isinstance(node, ast.Constant):
            return True, node.value
        if (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and isinstance(node.operand.value, (int, float))
        ):
            return True, -node.operand.value
        return False, None

    out: Dict[str, Any] = {}
    pos = list(fn_node.args.posonlyargs) + list(fn_node.args.args)
    defs = list(fn_node.args.defaults)
    offset = len(pos) - len(defs)
    for a, d in zip(pos[offset:], defs):
        ok_c, val = _const_val(d)
        if ok_c:
            out[a.arg] = val
    for a, d in zip(fn_node.args.kwonlyargs, fn_node.args.kw_defaults):
        if d is not None:
            ok_c, val = _const_val(d)
            if ok_c:
                out[a.arg] = val
    return out


def _add_passthrough_probe(rows: Any, probe_key: str, probe_val: Any = "__cf_keep__") -> Any:
    if isinstance(rows, list):
        return [{**r, probe_key: probe_val} if isinstance(r, dict) else r for r in rows]
    if isinstance(rows, dict):
        return {**rows, probe_key: probe_val}
    return rows


def _remap_contract_for_step(
    rules: List[Dict[str, Any]],
    param_map: Dict[str, str],
    primary_orig_param: Optional[str],
    skill_name: str = "",
) -> List[Dict[str, Any]]:
    """
    Strictly bind a constituent skill's `$target` / `$param` rules onto composite
    parameter names, including rules whose default `"field"` implicitly resolves `"$target"`.
    Raises `ValueError` if any rule target/field cannot be mapped safely.
    """
    out: List[Dict[str, Any]] = []

    def _remap_ref(ref: str) -> str:
        if not ref.startswith("$"):
            return ref
        if ref == "$target":
            if primary_orig_param and primary_orig_param in param_map:
                return f"${param_map[primary_orig_param]}"
            raise ValueError(
                f"Cannot remap `$target` contract rule for `{skill_name}` (no string primary parameter)"
            )
        pname = ref[1:]
        if pname in param_map:
            return f"${param_map[pname]}"
        raise ValueError(f"Cannot remap contract reference `{ref}` for `{skill_name}`")

    for rule in rules:
        nr = copy.deepcopy(rule)
        rtype = str(nr.get("type", "")).strip().lower()
        if rtype in ("field_type", "regex", "forbid_regex", "number_range") and "field" not in nr:
            nr["field"] = "$target"
        if "field" in nr and isinstance(nr["field"], str):
            nr["field"] = _remap_ref(nr["field"])
        if "keys" in nr and isinstance(nr["keys"], list):
            new_keys: List[Any] = []
            for k in nr["keys"]:
                if isinstance(k, str):
                    new_keys.append(_remap_ref(k))
                else:
                    new_keys.append(k)
            nr["keys"] = new_keys
        out.append(nr)
    return out


class CompositeSkillSynthesizer:
    """
    Zero-template offline Sleep compiler that fuses recurring multi-tool pipelines
    into single verified composite Python skills with dependency tracking and
    counterfactual regression verification.
    """

    def __init__(self, store: SkillStore, timeout_s: float = 3.0):
        self.store = store
        self.timeout_s = timeout_s

    @staticmethod
    def canonical_chain_key(steps: List[Dict[str, Any]]) -> Tuple[str, ...]:
        return tuple(str(st["skill_name"]) for st in steps)

    @classmethod
    def detect_recurring_chains(
        cls,
        traces: List[ChainTraceRecord],
        min_occurrences: int = 2,
    ) -> Dict[Tuple[str, ...], List[ChainTraceRecord]]:
        grouped: Dict[Tuple[str, ...], List[ChainTraceRecord]] = {}
        for tr in traces:
            if len(tr.steps) < 2:
                continue
            key = cls.canonical_chain_key(tr.steps)
            grouped.setdefault(key, []).append(tr)
        eff_min = max(1, int(min_occurrences))
        return {k: grp for k, grp in grouped.items() if len(grp) >= eff_min}

    @staticmethod
    def _default_composite_name(
        chain_key: Tuple[str, ...],
        existing_names: Set[str],
        explicit_name: Optional[str] = None,
    ) -> str:
        if explicit_name:
            validate_skill_name(explicit_name)
            return explicit_name
        chunks: List[str] = []
        for sname in chain_key:
            cleaned = re.sub(r"^(?:skill|mcp|comp)_", "", sname)
            toks = [t for t in cleaned.split("_") if t]
            chunks.append("_".join(toks[:2]) if toks else cleaned[:8])
        base = "comp_" + "_".join(chunks)
        base = re.sub(r"[^a-zA-Z0-9_]", "_", base)[:52].rstrip("_")
        if not base or not base[0].isalpha():
            base = "comp_pipeline"
        cand = base
        idx = 2
        while cand in existing_names:
            suffix = f"_{idx}"
            cand = base[: 60 - len(suffix)] + suffix
            idx += 1
        validate_skill_name(cand)
        return cand

    @staticmethod
    def _assemble_composite_source(
        comp_name: str,
        docstring: str,
        constituents: List[SkillRecord],
        step_param_maps: List[Dict[str, str]],
        exposed_params: List[Tuple[str, Any]],
        is_repo: bool,
    ) -> Tuple[str, str, List[str]]:
        """Build a pure single-top-level-function composite Python module via AST."""
        validate_skill_name(comp_name)
        exposed_names = {pname for pname, _ in exposed_params}
        if (
            comp_name in {"cur", "rows", "files", "sb_pipe_cur"}
            or comp_name in exposed_names
            or re.match(r"^(?:step_\d+_|s\d+_)", comp_name)
        ):
            raise ValueError(f"Composite name `{comp_name}` collides with reserved internal/parameter identifier")

        for pname, dval in exposed_params:
            if not _is_valid_const_default(dval):
                raise ValueError(f"Unsupported non-finite or non-constant default for `{pname}`: {dval!r}")

        extra_allowed = {"ast", "typing", "synthesized_repo_skills"} if is_repo else None
        future_imports: List[ast.stmt] = []
        regular_imports: List[ast.stmt] = []
        seen_imp_dumps: Set[str] = set()
        seen_imp_bindings: Dict[str, str] = {}
        top_imported_names: Set[str] = set()
        nested_step_fns: List[ast.FunctionDef] = []
        step_helper_names: List[str] = []

        for idx, sk in enumerate(constituents):
            ok_g, msg_g = HardenedASTGate.check(sk.source_code, extra_allowed_imports=extra_allowed)
            if not ok_g:
                raise ValueError(f"Unsafe dependency `{sk.name}`: {msg_g}")
            tree = ast.parse(sk.source_code)
            target_fn: Optional[ast.FunctionDef] = None
            step_imports: Set[str] = set()
            for stmt in tree.body:
                if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
                    dmp = ast.dump(stmt)
                    if dmp not in seen_imp_dumps:
                        seen_imp_dumps.add(dmp)
                        future_imports.append(copy.deepcopy(stmt))
                elif isinstance(stmt, (ast.Import, ast.ImportFrom)):
                    bindings = _imported_bound_names(stmt)
                    for bname, canonical in bindings.items():
                        prev = seen_imp_bindings.get(bname)
                        if prev is not None and prev != canonical:
                            raise ValueError(
                                f"Conflicting import alias `{bname}` across composite steps: `{prev}` vs `{canonical}`"
                            )
                        seen_imp_bindings[bname] = canonical
                        step_imports.add(bname)
                        top_imported_names.add(bname)
                    dmp = ast.dump(stmt)
                    if dmp not in seen_imp_dumps:
                        seen_imp_dumps.add(dmp)
                        regular_imports.append(copy.deepcopy(stmt))
                elif isinstance(stmt, ast.FunctionDef) and stmt.name == sk.name:
                    target_fn = copy.deepcopy(stmt)
                elif isinstance(stmt, ast.FunctionDef):
                    raise ValueError(f"Constituent `{sk.name}` contains unexpected helper function `{stmt.name}`")
                elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    pass
                else:
                    raise ValueError(f"Constituent `{sk.name}` contains unsupported top-level statement `{type(stmt).__name__}`")

            if target_fn is None or (not target_fn.args.args and not target_fn.args.posonlyargs):
                raise ValueError(f"Constituent skill `{sk.name}` missing top-level function")

            target_arg_names = {
                a.arg for a in target_fn.args.posonlyargs + target_fn.args.args + target_fn.args.kwonlyargs
            }
            if sk.name in target_arg_names:
                raise ValueError(f"Constituent `{sk.name}` parameter collides with function name")

            sandbox_preinjected = {
                "re", "math", "datetime", "copy", "json", "collections", "itertools", "statistics"
            }
            free_vars = _find_free_vars(target_fn, step_imports | {sk.name})
            auto_mods = free_vars & sandbox_preinjected
            if auto_mods:
                for mv in sorted(auto_mods):
                    prev = seen_imp_bindings.get(mv)
                    canonical = f"import {mv}"
                    if prev is not None and prev != canonical:
                        raise ValueError(
                            f"Conflicting import alias `{mv}` across composite steps: `{prev}` vs `{canonical}`"
                        )
                    seen_imp_bindings[mv] = canonical
                    step_imports.add(mv)
                    top_imported_names.add(mv)
                    imp_stmt = ast.Import(names=[ast.alias(name=mv, asname=None)])
                    dmp = ast.dump(imp_stmt)
                    if dmp not in seen_imp_dumps:
                        seen_imp_dumps.add(dmp)
                        regular_imports.append(imp_stmt)
                free_vars = free_vars - auto_mods
            if free_vars:
                raise ValueError(f"Constituent `{sk.name}` references unbound variable(s) {sorted(free_vars)}")

            helper_name = f"step_{idx}_{sk.name}"
            if len(helper_name) > 80:
                helper_name = f"step_{idx}_fn"
            if helper_name == comp_name or helper_name in exposed_names:
                helper_name = f"sb_step_{idx}_fn"
            target_fn.name = helper_name
            target_fn = _SelfCallRenamer(sk.name, helper_name).visit(target_fn)
            nested_step_fns.append(target_fn)
            step_helper_names.append(helper_name)

        payload_arg = "files" if is_repo else "rows"
        outer_args = [ast.arg(arg=payload_arg)] + [ast.arg(arg=pname) for pname, _ in exposed_params]
        outer_defaults: List[ast.expr] = []
        sig_parts = [payload_arg]
        for pname, dval in exposed_params:
            outer_defaults.append(ast.parse(repr(dval), mode="eval").body)
            sig_parts.append(f"{pname}={dval!r}")

        outer_body: List[ast.stmt] = [ast.Expr(value=ast.Constant(value=docstring))]
        if not is_repo:
            pass_tail = "".join(f", {pname}={pname}" for pname, _ in exposed_params)
            guard_node = ast.parse(
                f"if isinstance({payload_arg}, dict):\n"
                f"    return {comp_name}([{payload_arg}]{pass_tail})[0]"
            ).body[0]
            outer_body.append(guard_node)

        outer_body.extend(nested_step_fns)
        outer_body.append(
            ast.parse(f"sb_pipe_cur = dict({payload_arg}) if isinstance({payload_arg}, dict) else list({payload_arg})").body[0]
        )
        for helper_name, pmap in zip(step_helper_names, step_param_maps):
            kw_call = ", ".join(f"{orig_p}={comp_p}" for orig_p, comp_p in pmap.items())
            call_src = f"sb_pipe_cur = {helper_name}(sb_pipe_cur, {kw_call})" if kw_call else f"sb_pipe_cur = {helper_name}(sb_pipe_cur)"
            outer_body.append(ast.parse(call_src).body[0])
        outer_body.append(ast.parse("return sb_pipe_cur").body[0])

        outer_fn = ast.FunctionDef(
            name=comp_name,
            args=ast.arguments(
                posonlyargs=[],
                args=outer_args,
                vararg=None,
                kwonlyargs=[],
                kw_defaults=[],
                kwarg=None,
                defaults=outer_defaults,
            ),
            body=outer_body,
            decorator_list=[],
            returns=None,
            type_comment=None,
        )
        mod = ast.Module(body=future_imports + regular_imports + [outer_fn], type_ignores=[])
        ast.fix_missing_locations(mod)
        source_code = ast.unparse(mod)
        signature = f"{comp_name}({', '.join(sig_parts)})"
        expected_args = [payload_arg] + [pname for pname, _ in exposed_params]
        return source_code, signature, expected_args

    def _verify_composite(
        self,
        source_code: str,
        comp_name: str,
        expected_args: List[str],
        evidence_cases: List[EvidenceCase],
        exposed_params: List[Tuple[str, Any]],
        output_contract: List[Dict[str, Any]],
        is_repo: bool,
    ) -> Tuple[bool, str]:
        extra_allowed = {"ast", "typing", "synthesized_repo_skills"} if is_repo else None
        ok_gate, msg_gate = HardenedASTGate.check(source_code, extra_allowed_imports=extra_allowed)
        if not ok_gate:
            return False, f"AST gate failed: {msg_gate}"

        ok_pure, msg_pure = _is_pure_single_function_module(
            source_code, comp_name, expected_arg_names=expected_args
        )
        if not ok_pure:
            return False, f"AST purity failed: {msg_pure}"

        default_kw = dict(exposed_params)
        for idx, ev in enumerate(evidence_cases):
            if is_repo and ev.input_args and isinstance(ev.input_args[0], dict):
                res = SubprocessSandbox.run_repo(
                    code=source_code,
                    fn_name=comp_name,
                    files=ev.input_args[0],
                    kwargs=ev.input_kwargs,
                    timeout_s=self.timeout_s,
                )
            else:
                res = SubprocessSandbox.run(
                    code=source_code,
                    fn_name=comp_name,
                    args=tuple(ev.input_args),
                    kwargs=ev.input_kwargs,
                    timeout_s=self.timeout_s,
                )
            if not res.ok:
                return False, f"Composite evidence #{idx} failed: {res.error}"
            if res.value != ev.expected_output:
                return False, f"Composite evidence #{idx} mismatch"

            if output_contract:
                ok_c, msg_c = evaluate_contract(
                    output_contract,
                    res.value,
                    input_args=tuple(ev.input_args),
                    call_kwargs=ev.input_kwargs,
                    default_kwargs=default_kw,
                )
                if not ok_c:
                    return False, f"Composite contract failed on evidence #{idx}: {msg_c}"

        # Counterfactual Schema-Perturbation Check on primary evidence case (for row pipelines)
        if not is_repo and evidence_cases and evidence_cases[0].input_args and isinstance(evidence_cases[0].input_args[0], (list, dict)):
            ev0 = evidence_cases[0]
            s_in = ev0.input_args[0]
            rows_in = s_in if isinstance(s_in, list) else [s_in]
            rows_out = ev0.expected_output if isinstance(ev0.expected_output, list) else (
                [ev0.expected_output] if isinstance(ev0.expected_output, dict) else []
            )
            top_in_keys = {k for r in rows_in if isinstance(r, dict) for k in r.keys()}
            top_out_keys = {k for r in rows_out if isinstance(r, dict) for k in r.keys()}

            rename_map: Dict[str, str] = {}
            lit_idx = 0
            for pname, _ in exposed_params:
                val = ev0.input_kwargs.get(pname, default_kw.get(pname))
                if not isinstance(val, str) or not val or val in rename_map:
                    continue
                is_direct_top = val in top_in_keys
                is_flat_out = ("out_field" in pname) and (val in top_out_keys) and ("." not in val)
                if is_direct_top or is_flat_out:
                    cand = f"__cf_{lit_idx}_{val}__"
                    while cand in top_in_keys or cand in top_out_keys:
                        lit_idx += 1
                        cand = f"__cf_{lit_idx}_{val}__"
                    rename_map[val] = cand
                    lit_idx += 1

            cf_in = _rename_row_keys(copy.deepcopy(s_in), rename_map) if rename_map else copy.deepcopy(s_in)
            cf_exp = (
                _rename_row_keys(copy.deepcopy(ev0.expected_output), rename_map)
                if rename_map
                else copy.deepcopy(ev0.expected_output)
            )
            probe_key = "__cf_passthrough_probe__"
            if probe_key not in top_in_keys and probe_key not in top_out_keys:
                cf_in = _add_passthrough_probe(cf_in, probe_key)
                cf_exp = _add_passthrough_probe(cf_exp, probe_key)

            cf_kw: Dict[str, Any] = {}
            for pname, _ in exposed_params:
                val = ev0.input_kwargs.get(pname, default_kw.get(pname))
                if isinstance(val, str) and val in rename_map:
                    cf_kw[pname] = rename_map[val]
                else:
                    cf_kw[pname] = val

            cf_res = SubprocessSandbox.run(
                code=source_code,
                fn_name=comp_name,
                args=(cf_in,) + tuple(ev0.input_args[1:]),
                kwargs=cf_kw,
                timeout_s=self.timeout_s,
            )
            if not cf_res.ok:
                return False, f"Counterfactual composite check failed: {cf_res.error}"
            if cf_res.value != cf_exp:
                return False, "Counterfactual composite check mismatch (hardcoded key or dropped column!)"

        return True, "verified"

    def fuse_traces(
        self,
        traces: List[ChainTraceRecord],
        day: int = 1,
        composite_name: Optional[str] = None,
        persist: bool = True,
    ) -> Tuple[Optional[SkillRecord], str]:
        """Fuse a list of verified ChainTraceRecords sharing the same skill sequence."""
        if not traces:
            return None, "No chain traces provided"
        chain_key = self.canonical_chain_key(traces[0].steps)
        if len(chain_key) < 2:
            return None, "Chain must have at least 2 steps"

        constituents: List[SkillRecord] = []
        for sname in chain_key:
            sk = self.store.get(sname)
            if sk is None or sk.status != "active":
                return None, f"Constituent skill `{sname}` is missing or not active"
            constituents.append(sk)

        is_repo = all(sk.is_repo for sk in constituents)
        if not is_repo and any(sk.is_repo for sk in constituents):
            return None, "Cannot mix repo-mode and row-mode skills in one composite"

        explicit_name = composite_name or next((t.composite_name for t in traces if t.composite_name), None)
        existing_all = {s.name for s in self.store.list_skills(status=None)}
        existing_rec = self.store.get(explicit_name) if explicit_name else None
        if explicit_name and existing_rec is not None:
            comp_chain_now = (
                tuple(st.get("skill") for st in existing_rec.composite_steps if isinstance(st, dict))
                if existing_rec.composite_steps
                else ()
            )
            if existing_rec.depth < 2 or not existing_rec.composite_steps or comp_chain_now != chain_key:
                return None, f"Name `{explicit_name}` is already used by an existing non-matching skill"
        comp_name = (
            explicit_name
            if explicit_name
            else self._default_composite_name(chain_key, existing_all)
        )
        if comp_name in chain_key:
            return None, "Composite name cannot match any constituent skill"

        # Extract step signatures and assign collision-free composite parameter names
        used_params: Set[str] = {"files" if is_repo else "rows", "cur", "sb_pipe_cur"}

        def _alloc_param(base: str) -> str:
            clean = re.sub(r"[^a-zA-Z0-9_]", "_", base)
            if not clean or not clean[0].isalpha():
                clean = "p_" + clean
            cand = clean
            n = 2
            while cand in used_params or HardenedASTGate._is_forbidden_ident(cand):
                cand = f"{clean}_{n}"
                n += 1
            used_params.add(cand)
            return cand

        step_param_maps: List[Dict[str, str]] = []
        exposed_params: List[Tuple[str, Any]] = []
        composite_steps_meta: List[Dict[str, Any]] = []
        step_primary_orig: List[Optional[str]] = []

        for idx, sk in enumerate(constituents):
            tree = ast.parse(sk.source_code)
            fn_node = next(
                (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == sk.name),
                None,
            )
            if fn_node is None:
                return None, f"Missing function definition in `{sk.name}`"
            fn_defaults = _extract_fn_defaults(fn_node)
            pos_all = list(fn_node.args.posonlyargs) + list(fn_node.args.args)
            step_kw0 = (traces[0].steps[idx].get("kwargs") if isinstance(traces[0].steps[idx], dict) else None) or {}
            orig_param_names = [a.arg for a in pos_all[1:]] + [a.arg for a in fn_node.args.kwonlyargs]

            pmap: Dict[str, str] = {}
            step_defaults_saved: Dict[str, Any] = {}
            for orig_p in orig_param_names:
                comp_p = _alloc_param(f"s{idx}_{orig_p}")
                if orig_p in step_kw0:
                    dval = step_kw0[orig_p]
                elif orig_p in fn_defaults:
                    dval = fn_defaults[orig_p]
                else:
                    return None, f"Step `{sk.name}` missing default for parameter `{orig_p}`"
                if not _is_valid_const_default(dval):
                    return None, f"Step `{sk.name}` parameter `{orig_p}` has unsupported default `{dval!r}`"
                pmap[orig_p] = comp_p
                exposed_params.append((comp_p, dval))
                step_defaults_saved[orig_p] = dval

            step_param_maps.append(pmap)
            str_params = [p for p in orig_param_names if isinstance(step_defaults_saved.get(p), str)]
            primary_p = next(
                (p for p in ("out_field", "field", "field_0", "out_field_0") if p in pmap and isinstance(step_defaults_saved.get(p), str)),
                str_params[0] if str_params else None,
            )
            step_primary_orig.append(primary_p)
            composite_steps_meta.append(
                {
                    "skill": sk.name,
                    "version": sk.version,
                    "param_map": dict(pmap),
                    "default_kwargs": step_defaults_saved,
                }
            )

        rep_desc = traces[0].task_description.strip()
        docstring = f"Composite ({len(constituents)}-step: {' -> '.join(chain_key)}): {rep_desc}"
        try:
            source_code, signature, expected_args = self._assemble_composite_source(
                comp_name=comp_name,
                docstring=docstring,
                constituents=constituents,
                step_param_maps=step_param_maps,
                exposed_params=exposed_params,
                is_repo=is_repo,
            )
        except Exception as e:
            return None, f"Composite assembly failed: {e}"

        # Build merged declarative contracts from chain traces + constituents (strictly no silent drop/truncation)
        merged_contract: List[Dict[str, Any]] = []
        seen_rules: Set[str] = set()
        for tr in traces:
            for rule in tr.output_contract or []:
                rkey = repr(sorted(rule.items()))
                if rkey not in seen_rules:
                    if len(merged_contract) >= MAX_CONTRACT_RULES:
                        return None, f"Merged contract exceeds MAX_CONTRACT_RULES ({MAX_CONTRACT_RULES})"
                    seen_rules.add(rkey)
                    merged_contract.append(copy.deepcopy(rule))
        for sk, pmap, prim in zip(constituents, step_param_maps, step_primary_orig):
            try:
                remapped = _remap_contract_for_step(
                    sk.output_contract or [], pmap, prim, skill_name=sk.name
                )
            except ValueError as e:
                return None, f"Contract remapping failed: {e}"
            for rule in remapped:
                rkey = repr(sorted(rule.items()))
                if rkey not in seen_rules:
                    if len(merged_contract) >= MAX_CONTRACT_RULES:
                        return None, f"Merged contract exceeds MAX_CONTRACT_RULES ({MAX_CONTRACT_RULES})"
                    seen_rules.add(rkey)
                    merged_contract.append(rule)

        ok_con, msg_con = validate_contract(merged_contract)
        if not ok_con:
            return None, f"Invalid merged contract: {msg_con}"

        # Build EvidenceCases for every trace in the group
        evidence_cases: List[EvidenceCase] = []
        schema_keys_set: Set[str] = set()
        for tr in traces:
            ev_kw: Dict[str, Any] = dict(exposed_params)
            for idx, pmap in enumerate(step_param_maps):
                st_kw = tr.steps[idx].get("kwargs") or {}
                for orig_p, comp_p in pmap.items():
                    if orig_p in st_kw:
                        ev_kw[comp_p] = st_kw[orig_p]
            evidence_cases.append(
                EvidenceCase(
                    input_args=[copy.deepcopy(tr.sample_input)],
                    input_kwargs=ev_kw,
                    expected_output=copy.deepcopy(tr.golden_output),
                    source="chain_fusion",
                )
            )
            if isinstance(tr.sample_input, list):
                for r in tr.sample_input:
                    if isinstance(r, dict):
                        schema_keys_set.update(r.keys())
            elif isinstance(tr.sample_input, dict):
                schema_keys_set.update(tr.sample_input.keys())

        # If updating an existing active composite, include & verify all prior evidence
        uses = wins = failures = tokens_saved = 0
        ms_saved = 0.0
        created_day = day
        version = 1
        if existing_rec is not None:
            if existing_rec.status == "quarantined" and persist:
                return None, f"Composite `{comp_name}` is quarantined; heal via SelfHealingSleep"
            all_evidence = list(existing_rec.evidence) + evidence_cases
            uses = existing_rec.uses
            wins = existing_rec.wins
            failures = existing_rec.failures
            tokens_saved = existing_rec.tokens_saved
            ms_saved = existing_rec.ms_saved
            created_day = existing_rec.created_day
            version = existing_rec.version + 1
            schema_keys_set.update(existing_rec.input_schema_keys)
        else:
            all_evidence = evidence_cases

        ok_ver, msg_ver = self._verify_composite(
            source_code=source_code,
            comp_name=comp_name,
            expected_args=expected_args,
            evidence_cases=all_evidence,
            exposed_params=exposed_params,
            output_contract=merged_contract,
            is_repo=is_repo,
        )
        if not ok_ver:
            return None, msg_ver

        depth = max(sk.depth for sk in constituents) + 1
        deps_unique: List[str] = []
        for sname in chain_key:
            if sname not in deps_unique:
                deps_unique.append(sname)

        rec = SkillRecord(
            name=comp_name,
            signature=signature,
            docstring=docstring,
            source_code=source_code,
            input_schema_keys=sorted(schema_keys_set),
            evidence=all_evidence,
            output_contract=merged_contract,
            version=version,
            status="active",
            uses=uses,
            wins=wins,
            failures=failures,
            tokens_saved=tokens_saved,
            ms_saved=ms_saved,
            created_day=created_day,
            last_used_day=day,
            is_repo=is_repo,
            depth=depth,
            dependencies=deps_unique,
            composite_steps=composite_steps_meta,
        )
        if persist:
            exp_deps = {sk.name: sk.version for sk in constituents}
            ok_prom, prom_msg = self.store.promote_skill_version(
                rec,
                expected_old_version=existing_rec.version if existing_rec else None,
                forbid_if_quarantined=True,
                expected_active_deps=exp_deps,
            )
            if not ok_prom:
                return None, prom_msg
        return rec, "fused"

    def refuse_from_dependencies(
        self,
        existing: SkillRecord,
        day: int,
        extra_evidence: Optional[List[EvidenceCase]] = None,
    ) -> Tuple[Optional[SkillRecord], str]:
        """
        Re-fuse an existing composite skill from its current `active` constituent skills,
        preserving composite parameter names where possible so zero callers or prior
        evidence break.
        """
        if not existing.composite_steps:
            return None, f"Composite `{existing.name}` missing composite_steps metadata"
        if any(not isinstance(st_meta, dict) for st_meta in existing.composite_steps):
            return None, f"Composite `{existing.name}` has corrupted composite_steps metadata"

        constituents: List[SkillRecord] = []
        for st_meta in existing.composite_steps:
            sname = st_meta.get("skill", "")
            sk = self.store.get(sname)
            if sk is None or sk.status != "active":
                return None, f"Dependency `{sname}` is not active"
            constituents.append(sk)

        is_repo = all(sk.is_repo for sk in constituents)
        if not is_repo and any(sk.is_repo for sk in constituents):
            return None, "Cannot mix repo-mode and row-mode dependencies"

        used_params: Set[str] = {"files" if is_repo else "rows", "cur", "sb_pipe_cur"}
        step_param_maps: List[Dict[str, str]] = []
        exposed_params: List[Tuple[str, Any]] = []
        new_steps_meta: List[Dict[str, Any]] = []
        step_primary_orig: List[Optional[str]] = []
        legacy_kw_remap: Dict[str, str] = {}

        def _alloc_param(preferred: str) -> str:
            clean = re.sub(r"[^a-zA-Z0-9_]", "_", preferred)
            if not clean or not clean[0].isalpha():
                clean = "p_" + clean
            cand = clean
            n = 2
            while cand in used_params or HardenedASTGate._is_forbidden_ident(cand):
                cand = f"{clean}_{n}"
                n += 1
            used_params.add(cand)
            return cand

        for idx, (sk, old_meta) in enumerate(zip(constituents, existing.composite_steps)):
            tree = ast.parse(sk.source_code)
            fn_node = next(
                (n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == sk.name),
                None,
            )
            if fn_node is None:
                return None, f"Missing function definition in `{sk.name}`"
            fn_defaults = _extract_fn_defaults(fn_node)
            pos_all = list(fn_node.args.posonlyargs) + list(fn_node.args.args)
            orig_param_names = [a.arg for a in pos_all[1:]] + [a.arg for a in fn_node.args.kwonlyargs]
            old_pmap: Dict[str, str] = dict(old_meta.get("param_map") or {})
            old_defs: Dict[str, Any] = dict(old_meta.get("default_kwargs") or {})

            pmap: Dict[str, str] = {}
            step_defs_saved: Dict[str, Any] = {}
            unmapped_old_keys = [op for op in old_pmap.keys() if op not in orig_param_names]
            unmapped_new_params = [op for op in orig_param_names if op not in old_pmap]
            pos_fallback_map: Dict[str, str] = {}
            if len(unmapped_old_keys) == 1 and unmapped_new_params:
                str_new = [p for p in unmapped_new_params if isinstance(fn_defaults.get(p), str)]
                target_new_p = str_new[0] if str_new else unmapped_new_params[0]
                pos_fallback_map[target_new_p] = unmapped_old_keys[0]
            else:
                for np_name, op_name in zip(unmapped_new_params, unmapped_old_keys):
                    pos_fallback_map[np_name] = op_name

            for orig_p in orig_param_names:
                mapped_old_orig = orig_p if orig_p in old_pmap else pos_fallback_map.get(orig_p)
                if mapped_old_orig and mapped_old_orig in old_pmap:
                    pref_name = old_pmap[mapped_old_orig]
                else:
                    pref_name = f"s{idx}_{orig_p}"
                comp_p = _alloc_param(pref_name)
                if mapped_old_orig and mapped_old_orig in old_pmap:
                    legacy_kw_remap[old_pmap[mapped_old_orig]] = comp_p

                if orig_p in old_defs:
                    dval = old_defs[orig_p]
                elif mapped_old_orig and mapped_old_orig in old_defs:
                    dval = old_defs[mapped_old_orig]
                elif orig_p in fn_defaults:
                    dval = fn_defaults[orig_p]
                else:
                    return None, f"Healed dependency `{sk.name}` missing default for `{orig_p}`"
                if not _is_valid_const_default(dval):
                    return None, f"Healed dependency `{sk.name}` invalid default `{dval!r}` for `{orig_p}`"

                pmap[orig_p] = comp_p
                exposed_params.append((comp_p, dval))
                step_defs_saved[orig_p] = dval

            step_param_maps.append(pmap)
            str_params = [p for p in orig_param_names if isinstance(step_defs_saved.get(p), str)]
            primary_p = next(
                (p for p in ("out_field", "field", "field_0", "out_field_0") if p in pmap and isinstance(step_defs_saved.get(p), str)),
                str_params[0] if str_params else None,
            )
            step_primary_orig.append(primary_p)
            new_steps_meta.append(
                {
                    "skill": sk.name,
                    "version": sk.version,
                    "param_map": dict(pmap),
                    "default_kwargs": step_defs_saved,
                }
            )

        try:
            source_code, signature, expected_args = self._assemble_composite_source(
                comp_name=existing.name,
                docstring=existing.docstring,
                constituents=constituents,
                step_param_maps=step_param_maps,
                exposed_params=exposed_params,
                is_repo=is_repo,
            )
        except Exception as e:
            return None, f"Composite re-fusion assembly failed: {e}"

        merged_contract: List[Dict[str, Any]] = []
        seen_rules: Set[str] = set()
        for rule in existing.output_contract or []:
            nr = copy.deepcopy(rule)
            if isinstance(nr.get("field"), str) and nr["field"].startswith("$"):
                old_p = nr["field"][1:]
                if old_p in legacy_kw_remap:
                    nr["field"] = f"${legacy_kw_remap[old_p]}"
            if isinstance(nr.get("keys"), list):
                nr["keys"] = [
                    f"${legacy_kw_remap[k[1:]]}" if isinstance(k, str) and k.startswith("$") and k[1:] in legacy_kw_remap else k
                    for k in nr["keys"]
                ]
            rkey = repr(sorted(nr.items()))
            if rkey not in seen_rules:
                if len(merged_contract) >= MAX_CONTRACT_RULES:
                    return None, f"Merged contract exceeds MAX_CONTRACT_RULES ({MAX_CONTRACT_RULES})"
                seen_rules.add(rkey)
                merged_contract.append(nr)
        for sk, pmap, prim in zip(constituents, step_param_maps, step_primary_orig):
            try:
                remapped = _remap_contract_for_step(
                    sk.output_contract or [], pmap, prim, skill_name=sk.name
                )
            except ValueError as e:
                return None, f"Contract remapping failed: {e}"
            for rule in remapped:
                rkey = repr(sorted(rule.items()))
                if rkey not in seen_rules:
                    if len(merged_contract) >= MAX_CONTRACT_RULES:
                        return None, f"Merged contract exceeds MAX_CONTRACT_RULES ({MAX_CONTRACT_RULES})"
                    seen_rules.add(rkey)
                    merged_contract.append(rule)

        default_kw = dict(exposed_params)
        allowed_comp_kw = {p for p, _ in exposed_params}
        all_evidence: List[EvidenceCase] = []
        for ev in list(existing.evidence) + list(extra_evidence or []):
            remapped_ev_kw = {}
            for k, v in (ev.input_kwargs or {}).items():
                mapped_k = legacy_kw_remap.get(k, k)
                if mapped_k in allowed_comp_kw:
                    remapped_ev_kw[mapped_k] = v
            full_kw = {**default_kw, **remapped_ev_kw}
            all_evidence.append(
                EvidenceCase(
                    input_args=copy.deepcopy(ev.input_args),
                    input_kwargs=full_kw,
                    expected_output=copy.deepcopy(ev.expected_output),
                    source=ev.source,
                )
            )

        ok_ver, msg_ver = self._verify_composite(
            source_code=source_code,
            comp_name=existing.name,
            expected_args=expected_args,
            evidence_cases=all_evidence,
            exposed_params=exposed_params,
            output_contract=merged_contract,
            is_repo=is_repo,
        )
        if not ok_ver:
            return None, msg_ver

        depth = max(sk.depth for sk in constituents) + 1
        deps_unique: List[str] = []
        for sk in constituents:
            if sk.name not in deps_unique:
                deps_unique.append(sk.name)

        healed = SkillRecord(
            name=existing.name,
            signature=signature,
            docstring=existing.docstring,
            source_code=source_code,
            input_schema_keys=list(existing.input_schema_keys),
            evidence=all_evidence,
            output_contract=merged_contract,
            version=existing.version + 1,
            status="active",
            uses=existing.uses,
            wins=existing.wins,
            failures=existing.failures,
            tokens_saved=existing.tokens_saved,
            ms_saved=existing.ms_saved,
            created_day=existing.created_day,
            last_used_day=max(existing.last_used_day, day),
            is_repo=is_repo,
            depth=depth,
            dependencies=deps_unique,
            composite_steps=new_steps_meta,
        )
        return healed, "refused"
