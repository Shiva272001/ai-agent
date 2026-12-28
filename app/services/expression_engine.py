"""Safe AST-based DAX-inspired expression engine for calculated columns and measures.
Never uses eval() or exec()."""
import ast
import re

import numpy as np
import pandas as pd


class ExpressionError(ValueError):
    pass


_COL_BRACKET = re.compile(r"\[([^\[\]]+)\]")


def _preprocess(expr: str, columns: list[str]):
    """Replace [Column Name] references with safe placeholder identifiers."""
    if not expr or not expr.strip():
        raise ExpressionError("Expression cannot be empty.")
    mapping = {}
    col_lookup = {str(c).lower(): str(c) for c in columns}

    def repl(match):
        raw = match.group(1).strip()
        real = col_lookup.get(raw.lower())
        if real is None:
            raise ExpressionError(f"Unknown column [{raw}].")
        key = f"__col_{len(mapping)}__"
        mapping[key] = real
        return key

    normalized = _COL_BRACKET.sub(repl, expr.strip())
    # Also support bare exact column names if identifier-safe
    return normalized, mapping


def _as_series(val, index):
    if isinstance(val, pd.Series):
        return val
    return pd.Series([val] * len(index), index=index)


def _eval_node(node, df: pd.DataFrame, col_map: dict, mode: str):
    """Evaluate a whitelisted AST node over DataFrame `df`."""
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, df, col_map, mode)

    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, str, bool)) or node.value is None:
            return node.value
        raise ExpressionError("Unsupported literal type.")

    if isinstance(node, ast.Name):
        if node.id in col_map:
            return df[col_map[node.id]]
        if node.id in df.columns:
            return df[node.id]
        lower_cols = {str(c).lower(): str(c) for c in df.columns}
        if node.id.lower() in lower_cols:
            return df[lower_cols[node.id.lower()]]
        if node.id.lower() in ("true", "false"):
            return node.id.lower() == "true"
        raise ExpressionError(f"Unknown identifier '{node.id}'. Use [Column Name] for column names.")

    if isinstance(node, ast.UnaryOp):
        v = _eval_node(node.operand, df, col_map, mode)
        if isinstance(node.op, ast.USub):
            return -v
        if isinstance(node.op, ast.UAdd):
            return +v
        if isinstance(node.op, ast.Not):
            return ~v if isinstance(v, pd.Series) else (not v)
        raise ExpressionError("Unsupported unary operator.")

    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, df, col_map, mode)
        right = _eval_node(node.right, df, col_map, mode)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            if isinstance(right, pd.Series):
                return left / right.replace(0, np.nan)
            if right == 0:
                return np.nan
            return left / right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            return left ** right
        raise ExpressionError("Unsupported binary operator.")

    if isinstance(node, ast.Compare):
        if len(node.ops) != 1 or len(node.comparators) != 1:
            raise ExpressionError("Chained comparisons are not supported.")
        left = _eval_node(node.left, df, col_map, mode)
        right = _eval_node(node.comparators[0], df, col_map, mode)
        op = node.ops[0]
        if isinstance(op, ast.Eq):
            return left == right
        if isinstance(op, ast.NotEq):
            return left != right
        if isinstance(op, ast.Lt):
            return left < right
        if isinstance(op, ast.LtE):
            return left <= right
        if isinstance(op, ast.Gt):
            return left > right
        if isinstance(op, ast.GtE):
            return left >= right
        raise ExpressionError("Unsupported comparison operator.")

    if isinstance(node, ast.BoolOp):
        vals = [_eval_node(v, df, col_map, mode) for v in node.values]
        cur = vals[0]
        for nxt in vals[1:]:
            if isinstance(node.op, ast.And):
                cur = cur & nxt if (isinstance(cur, pd.Series) or isinstance(nxt, pd.Series)) else (cur and nxt)
            elif isinstance(node.op, ast.Or):
                cur = cur | nxt if (isinstance(cur, pd.Series) or isinstance(nxt, pd.Series)) else (cur or nxt)
            else:
                raise ExpressionError("Unsupported boolean operator.")
        return cur

    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ExpressionError("Only simple function calls are allowed.")
        fn = node.func.id.upper()
        if node.keywords:
            raise ExpressionError("Keyword arguments are not supported.")

        if fn == "CALCULATE":
            if len(node.args) < 2:
                raise ExpressionError("CALCULATE requires (expression, condition).")
            cond = _eval_node(node.args[1], df, col_map, "column")
            sub = df[cond.fillna(False)] if isinstance(cond, pd.Series) else (df if cond else df.iloc[0:0])
            return _eval_node(node.args[0], sub, col_map, "measure")

        args = [_eval_node(a, df, col_map, mode) for a in node.args]

        if fn in ("SUM", "AVG", "AVERAGE", "COUNT", "MIN", "MAX", "MEDIAN"):
            if len(args) != 1:
                raise ExpressionError(f"{fn} expects 1 argument.")
            s = _as_series(args[0], df.index)
            if fn == "COUNT":
                return int(s.dropna().shape[0])
            num = pd.to_numeric(s, errors="coerce")
            if num.dropna().empty:
                return 0.0
            agg_map = {"SUM": num.sum, "AVG": num.mean, "AVERAGE": num.mean,
                       "MIN": num.min, "MAX": num.max, "MEDIAN": num.median}
            return float(agg_map[fn]())

        if fn == "DIVIDE":
            if len(args) not in (2, 3):
                raise ExpressionError("DIVIDE expects 2 or 3 arguments.")
            num_v, den_v = args[0], args[1]
            alt = args[2] if len(args) == 3 else 0
            if isinstance(den_v, pd.Series) or isinstance(num_v, pd.Series):
                n_s = _as_series(num_v, df.index)
                d_s = _as_series(den_v, df.index)
                return np.where(d_s.fillna(0) == 0, alt, n_s / d_s.replace(0, np.nan))
            return alt if not den_v else num_v / den_v

        if fn == "ROUND":
            if len(args) not in (1, 2):
                raise ExpressionError("ROUND expects 1 or 2 arguments.")
            digits = int(args[1]) if len(args) == 2 else 2
            return args[0].round(digits) if isinstance(args[0], pd.Series) else round(float(args[0]), digits)

        if fn == "ABS":
            if len(args) != 1:
                raise ExpressionError("ABS expects 1 argument.")
            return args[0].abs() if isinstance(args[0], pd.Series) else abs(args[0])

        if fn == "IF":
            if len(args) != 3:
                raise ExpressionError("IF expects 3 arguments: IF(condition, true_val, false_val).")
            cond, tv, fv = args
            if isinstance(cond, pd.Series):
                return pd.Series(np.where(cond.fillna(False), tv, fv), index=df.index)
            return tv if cond else fv

        if fn == "COALESCE":
            if len(args) < 2:
                raise ExpressionError("COALESCE expects at least 2 arguments.")
            cur = _as_series(args[0], df.index) if any(isinstance(a, pd.Series) for a in args) else args[0]
            for nxt in args[1:]:
                if isinstance(cur, pd.Series):
                    cur = cur.fillna(nxt)
                else:
                    cur = nxt if cur is None or pd.isna(cur) else cur
            return cur

        if fn in ("UPPER", "LOWER", "LEN"):
            if len(args) != 1:
                raise ExpressionError(f"{fn} expects 1 argument.")
            v = args[0]
            if isinstance(v, pd.Series):
                s = v.astype(str)
                return s.str.upper() if fn == "UPPER" else (s.str.lower() if fn == "LOWER" else s.str.len())
            s = str(v)
            return s.upper() if fn == "UPPER" else (s.lower() if fn == "LOWER" else len(s))

        if fn in ("YEAR", "MONTH"):
            if len(args) != 1:
                raise ExpressionError(f"{fn} expects 1 argument.")
            dt = pd.to_datetime(args[0], errors="coerce")
            return dt.dt.year if fn == "YEAR" else dt.dt.month

        raise ExpressionError(f"Unsupported function '{fn}'.")

    raise ExpressionError(f"Unsupported syntax ({type(node).__name__}).")


def evaluate_expression(df: pd.DataFrame, expression: str, kind: str = "column"):
    """Evaluate a calculated column (returns Series) or measure (returns scalar)."""
    normalized, col_map = _preprocess(expression, list(df.columns))
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError as e:
        raise ExpressionError(f"Syntax error in expression: {e.msg}")
    result = _eval_node(tree, df, col_map, kind)
    if kind == "measure":
        if isinstance(result, pd.Series):
            num = pd.to_numeric(result, errors="coerce").dropna()
            return round(float(num.mean()), 4) if not num.empty else None
        if isinstance(result, (np.floating, np.integer, float, int)):
            return None if pd.isna(result) else round(float(result), 4)
        return result
    if isinstance(result, np.ndarray):
        return pd.Series(result, index=df.index)
    if not isinstance(result, pd.Series):
        return pd.Series([result] * len(df), index=df.index)
    return result


def apply_calculated_fields(df: pd.DataFrame, fields: list) -> tuple[pd.DataFrame, dict]:
    """Apply saved CalculatedField rows to a DataFrame and return (df, measures_dict)."""
    df = df.copy()
    measures = {}
    for f in fields:
        try:
            if f.field_kind == "measure":
                measures[f.name] = evaluate_expression(df, f.expression, kind="measure")
            else:
                df[f.name] = evaluate_expression(df, f.expression, kind="column")
        except ExpressionError:
            continue
    return df, measures

