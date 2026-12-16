"""
SleepBrain v1.2.0: Declarative, Zero-Eval Output Contract Verifier.

Allows both the Python SDK and external MCP clients (`sleepbrain mcp`) to
attach deterministic, JSON-serializable postcondition invariants to compiled
skills without passing Python callables across process boundaries.

Supported rule kinds (zero eval/exec, bounded regex length):
  - {"type": "non_empty"}
  - {"type": "same_length"}
  - {"type": "has_keys", "keys": ["$target", ...]}
  - {"type": "field_type", "field": "$target", "expected": "number|int|float|str|bool|list|dict"}
  - {"type": "regex", "field": "$target", "pattern": "..."}
  - {"type": "forbid_regex", "field": "$target", "pattern": "..."}
  - {"type": "number_range", "field": "$target", "min": ..., "max": ...}
  - {"type": "preserve_other_keys"}
"""

import ast
import math
import re
from typing import Any, Dict, List, Optional, Set, Tuple


ALLOWED_CONTRACT_TYPES: Set[str] = {
    "non_empty",
    "same_length",
    "has_keys",
    "field_type",
    "regex",
    "forbid_regex",
    "number_range",
    "preserve_other_keys",
}

ALLOWED_FIELD_TYPES: Set[str] = {
    "number",
    "int",
    "float",
    "str",
    "bool",
    "list",
    "dict",
}

MAX_CONTRACT_RULES = 32
MAX_REGEX_LEN = 256


def extract_default_kwargs(source_code: str, fn_name: str) -> Dict[str, Any]:
    """Inspect a skill function AST for literal keyword defaults."""
    def _const_val(node: Optional[ast.AST]) -> Tuple[bool, Any]:
        if node is None:
            return False, None
        try:
            return True, ast.literal_eval(node)
        except Exception:
            return False, None

    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == fn_name:
            out: Dict[str, Any] = {}
            pos = list(node.args.posonlyargs) + list(node.args.args)
            defs = list(node.args.defaults)
            offset = len(pos) - len(defs)
            for arg, dflt in zip(pos[offset:], defs):
                ok_c, val = _const_val(dflt)
                if ok_c:
                    out[arg.arg] = val
            for arg, dflt in zip(node.args.kwonlyargs, node.args.kw_defaults):
                ok_c, val = _const_val(dflt)
                if ok_c:
                    out[arg.arg] = val
            return out
    return {}


def validate_contract(specs: Any) -> Tuple[bool, str]:
    """Validate declarative contract JSON before persisting or executing."""
    if specs is None:
        return True, "ok"
    if not isinstance(specs, list):
        return False, "output_contract must be a list of rule dicts"
    if len(specs) > MAX_CONTRACT_RULES:
        return False, f"output_contract exceeds max {MAX_CONTRACT_RULES} rules"

    for idx, rule in enumerate(specs):
        if not isinstance(rule, dict):
            return False, f"Contract rule #{idx} must be a dict"
        rtype = rule.get("type")
        if rtype not in ALLOWED_CONTRACT_TYPES:
            return False, f"Unsupported contract rule type at #{idx}: {rtype!r}"
        if rtype in ("field_type", "regex", "forbid_regex", "number_range") and "field" in rule:
            if not isinstance(rule["field"], str) or not rule["field"]:
                return False, f"Contract rule #{idx} `field` must be a non-empty string"
        if rtype in ("regex", "forbid_regex"):
            pat = rule.get("pattern")
            if not isinstance(pat, str) or not pat or len(pat) > MAX_REGEX_LEN:
                return False, f"Contract rule #{idx} regex pattern must be 1..{MAX_REGEX_LEN} chars"
            try:
                re.compile(pat)
                import re._constants as _re_constants
                import re._parser as _re_parser
                parsed_pat = _re_parser.parse(pat)
            except re.error as e:
                return False, f"Contract rule #{idx} invalid regex: {e}"
            repeat_ops = tuple(
                op for op in (
                    _re_constants.MAX_REPEAT,
                    _re_constants.MIN_REPEAT,
                    getattr(_re_constants, "POSSESSIVE_REPEAT", None),
                )
                if op is not None
            )
            unsafe_ops = (
                _re_constants.GROUPREF,
                _re_constants.GROUPREF_EXISTS,
                _re_constants.ASSERT,
                _re_constants.ASSERT_NOT,
            )

            def _walk_re(items, in_multi: bool) -> Optional[str]:
                for op, av in items:
                    if op in unsafe_ops:
                        return "backreferences and lookarounds are forbidden in contract regexes"
                    if op in repeat_ops:
                        _min_c, max_c, sub = av
                        if in_multi:
                            return "nested quantifiers are forbidden in contract regexes"
                        next_multi = (max_c == _re_constants.MAXREPEAT) or (max_c > 1)
                        err = _walk_re(sub, in_multi or next_multi)
                        if err:
                            return err
                    elif op == _re_constants.SUBPATTERN:
                        err = _walk_re(av[-1], in_multi)
                        if err:
                            return err
                    elif op == _re_constants.BRANCH:
                        if in_multi:
                            return "alternation inside multi-repeat quantifier is forbidden in contract regexes"
                        for br in av[1]:
                            err = _walk_re(br, in_multi)
                            if err:
                                return err
                return None

            re_err = _walk_re(parsed_pat, False)
            if re_err:
                return False, f"Contract rule #{idx} unsafe regex (ReDoS guard): {re_err}"
        elif rtype == "field_type":
            exp = rule.get("expected")
            if exp not in ALLOWED_FIELD_TYPES:
                return False, f"Contract rule #{idx} invalid expected type: {exp!r}"
        elif rtype == "has_keys":
            keys = rule.get("keys")
            if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k for k in keys):
                return False, f"Contract rule #{idx} `keys` must be a non-empty list of strings"
        elif rtype == "number_range":
            for bound_k in ("min", "max"):
                if bound_k in rule and rule[bound_k] is not None:
                    bval = rule[bound_k]
                    if isinstance(bval, bool) or not isinstance(bval, (int, float)) or not math.isfinite(float(bval)):
                        return False, f"Contract rule #{idx} `{bound_k}` must be a finite number"
    return True, "ok"


def _resolve_field_name(
    spec_field: Optional[str],
    call_kwargs: Dict[str, Any],
    default_kwargs: Dict[str, Any],
) -> Optional[str]:
    if not spec_field or spec_field == "$target":
        for cand_param in ("out_field", "field", "field_0", "out_field_0"):
            if cand_param in call_kwargs and isinstance(call_kwargs[cand_param], str):
                return call_kwargs[cand_param]
        for cand_param in ("out_field", "field", "field_0", "out_field_0"):
            if cand_param in default_kwargs and isinstance(default_kwargs[cand_param], str):
                return default_kwargs[cand_param]
        for v in call_kwargs.values():
            if isinstance(v, str) and v:
                return v
        for v in default_kwargs.values():
            if isinstance(v, str) and v:
                return v
        return None
    if spec_field.startswith("$"):
        pname = spec_field[1:]
        if pname in call_kwargs and isinstance(call_kwargs[pname], str):
            return call_kwargs[pname]
        if pname in default_kwargs and isinstance(default_kwargs[pname], str):
            return default_kwargs[pname]
        return None
    return spec_field


def evaluate_contract(
    specs: Optional[List[Dict[str, Any]]],
    output_value: Any,
    input_args: Tuple[Any, ...] = (),
    call_kwargs: Optional[Dict[str, Any]] = None,
    default_kwargs: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    """
    Evaluate declarative contract rules against a skill's output.
    Returns (passed, reason).
    """
    if not specs:
        return True, "ok"
    ok_schema, schema_msg = validate_contract(specs)
    if not ok_schema:
        return False, schema_msg

    ckw = call_kwargs or {}
    dkw = default_kwargs or {}
    in_first = input_args[0] if input_args else None

    def _rows() -> Optional[List[Dict[str, Any]]]:
        if isinstance(output_value, list):
            if all(isinstance(r, dict) for r in output_value):
                return output_value
            return None
        if isinstance(output_value, dict):
            return [output_value]
        return None

    for rule in specs:
        rtype = rule["type"]
        if rtype == "non_empty":
            if output_value is None or (
                isinstance(output_value, (list, dict, str, tuple, set)) and len(output_value) == 0
            ):
                return False, "Contract failed: output is empty"

        elif rtype == "same_length":
            if isinstance(in_first, list):
                if not isinstance(output_value, list) or len(output_value) != len(in_first):
                    return False, f"Contract failed: expected {len(in_first)} rows"

        elif rtype == "has_keys":
            rows = _rows()
            if rows is None:
                return False, "Contract failed: output must be dict or list of dicts"
            resolved_keys = [_resolve_field_name(k, ckw, dkw) for k in rule["keys"]]
            if any(k is None for k in resolved_keys):
                return False, "Contract failed: unresolved `$key` placeholder"
            for idx, r in enumerate(rows):
                missing = [k for k in resolved_keys if k not in r]
                if missing:
                    return False, f"Contract failed at row {idx}: missing keys {missing}"

        elif rtype == "field_type":
            rows = _rows()
            if rows is None:
                return False, "Contract failed: output must be dict or list of dicts"
            fname = _resolve_field_name(rule.get("field", "$target"), ckw, dkw)
            if not fname:
                return False, "Contract failed: could not resolve target field"
            exp = rule["expected"]
            for idx, r in enumerate(rows):
                if fname not in r:
                    return False, f"Contract failed at row {idx}: missing field `{fname}`"
                val = r[fname]
                if exp == "number":
                    ok_t = isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))
                elif exp == "int":
                    ok_t = isinstance(val, int) and not isinstance(val, bool)
                elif exp == "float":
                    ok_t = isinstance(val, float) and math.isfinite(val)
                elif exp == "str":
                    ok_t = isinstance(val, str)
                elif exp == "bool":
                    ok_t = isinstance(val, bool)
                elif exp == "list":
                    ok_t = isinstance(val, list)
                elif exp == "dict":
                    ok_t = isinstance(val, dict)
                else:
                    ok_t = False
                if not ok_t:
                    return False, f"Contract failed at row {idx}: `{fname}` expected {exp}, got {type(val).__name__}"

        elif rtype in ("regex", "forbid_regex"):
            rows = _rows()
            if rows is None:
                return False, "Contract failed: output must be dict or list of dicts"
            fname = _resolve_field_name(rule.get("field", "$target"), ckw, dkw)
            if not fname:
                return False, "Contract failed: could not resolve target field"
            max_regex_input_len = 16384
            compiled = re.compile(rule["pattern"])
            for idx, r in enumerate(rows):
                if fname not in r or r[fname] is None:
                    return False, f"Contract failed at row {idx}: missing `{fname}`"
                sval = str(r[fname])
                if len(sval) > max_regex_input_len:
                    return False, f"Contract failed at row {idx}: `{fname}` exceeds max regex input length ({max_regex_input_len})"
                matched = compiled.search(sval) is not None
                if rtype == "regex" and not matched:
                    return False, f"Contract failed at row {idx}: `{fname}`={sval!r} did not match {rule['pattern']!r}"
                if rtype == "forbid_regex" and matched:
                    return False, f"Contract failed at row {idx}: `{fname}`={sval!r} matched forbidden {rule['pattern']!r}"

        elif rtype == "number_range":
            rows = _rows()
            if rows is None:
                return False, "Contract failed: output must be dict or list of dicts"
            fname = _resolve_field_name(rule.get("field", "$target"), ckw, dkw)
            if not fname:
                return False, "Contract failed: could not resolve target field"
            min_v = rule.get("min")
            max_v = rule.get("max")
            for idx, r in enumerate(rows):
                val = r.get(fname)
                if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                    return False, f"Contract failed at row {idx}: `{fname}` must be finite number"
                if min_v is not None and float(val) < float(min_v):
                    return False, f"Contract failed at row {idx}: `{fname}`={val} < min {min_v}"
                if max_v is not None and float(val) > float(max_v):
                    return False, f"Contract failed at row {idx}: `{fname}`={val} > max {max_v}"

        elif rtype == "preserve_other_keys":
            if isinstance(in_first, list) and isinstance(output_value, list) and len(in_first) == len(output_value):
                for idx, (ir, orow) in enumerate(zip(in_first, output_value)):
                    if isinstance(ir, dict) and isinstance(orow, dict):
                        missing = [k for k in ir.keys() if k not in orow]
                        if missing:
                            return False, f"Contract failed at row {idx}: dropped keys {missing}"

    return True, "ok"
