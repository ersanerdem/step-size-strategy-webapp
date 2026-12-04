"""Glue between validated form data, the numerical core and the JSON sent to the page."""

from __future__ import annotations

import math
import time

import numpy as np
import stepsize_strategies as sss
import sympy as sp
from django.utils.translation import gettext as _

from . import charts, numerics
from .catalog import Problem
from .numerics import ComputationError, ScalarResult, SystemResult

_T = numerics.TIME_SYMBOL
_X = numerics.STATE_SYMBOLS[0]

_SCALAR_STRATEGIES = {"picard": sss.picard, "error": sss.error_analysis, "pi": sss.picard_error}


def _call_package(problem: Problem, data: dict, *, legacy: bool, max_steps: int) -> sss.Solution:
    """The strategy of ``problem`` from the stepsize-strategies package, with validated ``data``."""
    common = dict(t0=data["t0"], a=data["a"], b=data["b"], h_min=data["hp"], max_steps=max_steps)
    if problem.family == "scalar":
        if problem.method == "taylor":
            return sss.taylor(data["f"], order=data["k"], x0=data["x0"], delta=data["d"], **common)
        if problem.method == "error":
            common["delta"] = data["d"]
        return _SCALAR_STRATEGIES[problem.method](data["f"], x0=data["x0"], legacy=legacy, **common)

    n = problem.n
    matrix = [[data[f"a{i}{j}"] for j in range(1, n + 1)] for i in range(1, n + 1)]
    start = [data[f"x{i}1"] for i in range(1, n + 1)]
    if problem.family == "linear":
        return sss.linear_system(matrix, start, delta=data["d"], legacy=legacy, **common)
    phi = [data[f"fi{i}"] for i in range(n)]
    return sss.nonlinear_system(matrix, phi, start, delta=data["d"], legacy=legacy, **common)


def _site_error(exc: Exception, max_steps: int) -> ComputationError:
    """A package error as the site's (translated) message; the package speaks English only."""
    message = str(exc)
    if message.startswith("More than "):
        return numerics._too_many(max_steps)
    renamed = {
        "h_min must not be negative.": _("h* must not be negative."),
        "delta must be greater than 0.": _("The error tolerance must be greater than 0."),
    }
    return ComputationError(renamed.get(message) or _(message))


def _scalar_result(sol: sss.Solution) -> ScalarResult:
    t, x, h = sol.t.tolist(), sol.x.tolist(), sol.h.tolist()
    rows = [{"ite": i, "hi": h[i], "ti": t[i], "xi": x[i]} for i in range(len(h))]
    bound = [] if sol.error_bound is None else sol.error_bound.tolist()
    for row, value in zip(rows, bound):
        row["Bi"] = value
    return ScalarResult(rows=rows, t=t, x=x, h=h, bound=bound, stopped_by_hp=sol.stopped_by_h_min)


def _system_result(sol: sss.Solution) -> SystemResult:
    n = sol.dimension
    t, h, norm = sol.t.tolist(), sol.h.tolist(), sol.norm.tolist()
    comps = sol.x.T.tolist()
    local_error = [] if sol.local_error is None else sol.local_error.tolist()
    rows = []
    for i in range(len(h)):
        row = {"ite": i, "hi": h[i], "ti": t[i], "Xti": norm[i]}
        if local_error:
            row["LEi"] = local_error[i]
        for j in range(n):
            row[f"x{j + 1}ti"] = comps[j][i]
        rows.append(row)
    return SystemResult(n=n, rows=rows, t=t, h=h, norm=norm, comps=comps, local_error=local_error,
                        stopped_by_hp=sol.stopped_by_h_min)


def solve(problem: Problem, data: dict, *, legacy: bool, max_steps: int) -> ScalarResult | SystemResult:
    """Run the strategy selected by ``problem`` (from the stepsize-strategies package) with
    already validated ``data``."""
    try:
        sol = _call_package(problem, data, legacy=legacy, max_steps=max_steps)
    except sss.ComputationError as exc:
        raise _site_error(exc, max_steps) from exc
    return _scalar_result(sol) if problem.family == "scalar" else _system_result(sol)


# --------------------------------------------------------------------------- Python code

_PACKAGE_FUNCTIONS = {"picard": "picard", "error": "error_analysis", "pi": "picard_error", "taylor": "taylor"}


def _py_number(value: float) -> str:
    """The shortest text that Python reads back as exactly ``value``."""
    value = float(value)
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def python_code(problem: Problem, data: dict, *, legacy: bool) -> str:
    """Python code that solves the same problem with the stepsize-strategies package and gives
    exactly the numbers shown on the page."""
    lines = ["# pip install stepsize-strategies", "import stepsize_strategies as sss", ""]
    params = [("a", data["a"]), ("b", data["b"])]
    if problem.family != "scalar" or problem.method in ("error", "taylor"):
        params.append(("delta", data["d"]))
    params += [("t0", data["t0"]), ("h_min", data["hp"])]
    if problem.family == "scalar":
        args = [f'"{data["f"]}"', f"x0={_py_number(data['x0'])}"]
        if problem.method == "taylor":
            args.append(f"order={data['k']}")
        function = _PACKAGE_FUNCTIONS[problem.method]
    else:
        n = problem.n
        lines.append("A = [")
        for i in range(1, n + 1):
            lines.append("    [" + ", ".join(_py_number(data[f"a{i}{j}"]) for j in range(1, n + 1)) + "],")
        lines.append("]")
        lines.append("x0 = [" + ", ".join(_py_number(data[f"x{i}1"]) for i in range(1, n + 1)) + "]")
        if problem.family == "nonlinear":
            lines.append("phi = [")
            lines += [f'    "{data[f"fi{i}"]}",' for i in range(n)]
            lines.append("]")
            args, function = ["A", "phi", "x0"], "nonlinear_system"
        else:
            args, function = ["A", "x0"], "linear_system"
        lines.append("")
    args += [f"{name}={_py_number(value)}" for name, value in params]
    if legacy and problem.method != "taylor":
        args.append("legacy=True")
    lines.append(f"sol = sss.{function}(")
    lines.append("    " + ", ".join(args) + ",")
    lines.append(")")
    lines += [
        "",
        "print(sol)            # number of steps, final time",
        "print(sol.summary())  # the key figures",
        "# sol.t, sol.x, sol.h: time points, solution, step sizes",
        "# sol.plot()          # needs matplotlib",
    ]
    return "\n".join(lines) + "\n"


def _fmt(value: float) -> str:
    return format(value, ".6g")


# --------------------------------------------------------------------------- printed report


def _tex(value: float) -> str:
    """A number for LaTeX: ``1e-05`` becomes ``10^{-5}``, ``2.5e-07`` becomes ``2.5 \\cdot 10^{-7}``."""
    text = _fmt(value)
    if "e" not in text:
        return text
    mantissa, exponent = text.split("e")
    power = f"10^{{{int(exponent)}}}"
    if mantissa in ("1", "-1"):
        return power if mantissa == "1" else "-" + power
    return rf"{mantissa} \cdot {power}"


def _pmatrix(cells: list[list[str]]) -> str:
    return r"\begin{pmatrix}" + r" \\ ".join(" & ".join(row) for row in cells) + r"\end{pmatrix}"


def report_data(problem: Problem, data: dict) -> dict:
    """The problem with the entered values (LaTeX) and the parameters, for the printed report."""
    t0, t_end = _tex(data["t0"]), _tex(data["t0"] + data["a"])
    interval = rf"t \in [{t0},\, {t_end}]"
    if problem.family == "scalar":
        latex = rf"x'(t) = {sp.latex(data['f'])},\quad x({t0}) = {_tex(data['x0'])},\quad {interval}"
    else:
        n = problem.n
        A = _pmatrix([[_tex(data[f"a{i}{j}"]) for j in range(1, n + 1)] for i in range(1, n + 1)])
        X0 = _pmatrix([[_tex(data[f"x{i}1"])] for i in range(1, n + 1)])
        names = _pmatrix([[name] for name in numerics.STATE_SYMBOL_NAMES[:n]])
        if problem.family == "linear":
            latex = rf"X' = A\,X,\quad A = {A},\quad X = {names},\quad X({t0}) = {X0},\quad {interval}"
        else:
            phi = _pmatrix([[sp.latex(data[f"fi{i}"])] for i in range(n)])
            latex = (rf"X' = A\,X + \varphi(t, X),\quad A = {A},\quad \varphi = {phi},\quad X = {names},"
                     rf"\quad X({t0}) = {X0},\quad {interval}")
    params = [["a", _tex(data["a"])], ["b", _tex(data["b"])], ["h^{*}", _tex(data["hp"])]]
    if problem.family != "scalar" or problem.method in ("error", "taylor"):
        params.append([r"\delta_{L}", _tex(data["d"])])
    if problem.method == "taylor":
        params.append(["k", str(data["k"])])
    return {"problem": latex, "params": params}


def summary(problem: Problem, result, data: dict, elapsed: float) -> list[dict]:
    """Key figures shown above the charts."""
    t_end_target = data["t0"] + data["a"]
    items = [
        {"label": _("Steps"), "value": str(len(result.h))},
        {"label": _("Reached t"), "value": f"{_fmt(result.t[-1])} / {_fmt(t_end_target)}"},
    ]
    if result.h:
        items += [
            {"label": _("Smallest step"), "value": _fmt(min(result.h))},
            {"label": _("Largest step"), "value": _fmt(max(result.h))},
        ]
    if problem.family == "scalar":
        items.append({"label": _("Final value x"), "value": _fmt(result.x[-1])})
        if result.bound:
            items.append({"label": _("Largest local error bound"), "value": _fmt(max(result.bound))})
    else:
        final = ", ".join(_fmt(c[-1]) for c in result.comps)
        items.append({"label": _("Final value X"), "value": f"({final})"})
        if result.local_error:
            items.append({"label": _("Largest local error"), "value": _fmt(max(result.local_error))})
    items.append({"label": _("Computation time"), "value": f"{elapsed * 1000:.0f} ms"})
    return items


def table_columns(problem: Problem, meanings: list[str] | None = None) -> list[dict]:
    """Columns of the table, CSV and Excel file. A component column names the symbol of the formulas
    and, for a ready-made example, what it stands for: ``x1(t_i) (x: prey)``."""
    columns = []
    for key, plain, latex in problem.columns:
        column = {"key": key, "plain": plain, "latex": latex, "note": ""}
        if key.startswith("x") and key.endswith("ti") and key[1:-2].isdigit():
            j = int(key[1:-2]) - 1
            symbol = numerics.STATE_SYMBOL_NAMES[j]
            meaning = meanings[j] if meanings and j < len(meanings) else ""
            column["plain"] = f"{plain} ({symbol}: {meaning})" if meaning else f"{plain} ({symbol})"
            column["latex"] = rf"{latex}\ ({symbol})"
            column["note"] = meaning
        columns.append(column)
    return columns


def xlsx_columns(problem: Problem, meanings: list[str] | None = None) -> list[tuple[str, str, str]]:
    return [(c["key"], c["plain"], c["latex"]) for c in table_columns(problem, meanings)]


def result_payload(problem: Problem, result, data: dict, elapsed: float, meanings: list[str] | None = None) -> dict:
    """Everything the page needs to show a result, as JSON-ready data."""
    keys = [key for key, _plain, _latex in problem.columns]
    if problem.family == "scalar":
        chart_list = charts.scalar_charts(result)
    else:
        chart_list = charts.system_charts(result, with_local_error=problem.family == "linear", meanings=meanings)
    notice = None
    if result.stopped_by_hp:
        notice = _("The integration stopped because the step size became smaller than h*.")
    elif not result.rows:
        notice = _("No step was taken.")
    return {
        "ok": True,
        "notice": notice,
        "summary": summary(problem, result, data, elapsed),
        "columns": table_columns(problem, meanings),
        "rows": [[row[key] for key in keys] for row in result.rows],
        "charts": chart_list,
    }


# --------------------------------------------------------------------------- comparison with SciPy

COMPARE_METHODS = ("error", "taylor")  # the strategies with an error tolerance delta


def supports_comparison(problem: Problem) -> bool:
    return problem.family != "scalar" or problem.method in COMPARE_METHODS


def _strategy_label(problem: Problem, data: dict) -> str:
    if problem.family == "linear":
        return _("Linear system strategy (Euler)")
    if problem.family == "nonlinear":
        return _("Non-linear system strategy (Euler)")
    if problem.method == "taylor":
        return _("Taylor, k = %(k)d") % {"k": data["k"]}
    return _("Error analysis (Euler)")


def _strategy_evaluations(problem: Problem, data: dict, steps: int) -> int:
    """Evaluations of f and its derivatives: the bounds are maxima over a grid of points."""
    grid = numerics.GRID_POINTS**2
    if problem.method == "taylor":
        return steps * (data["k"] + 2 * grid)
    return steps * (1 + grid)


def comparison(problem: Problem, result: ScalarResult, data: dict, elapsed: float) -> tuple[list[dict], dict]:
    """The same problem solved with SciPy's RK45 and DOP853 (``atol = delta``), and the realised
    local error of every step of all three methods. Returns ``(charts, table)``."""
    f = sp.lambdify((_T, _X), data["f"], modules="numpy")
    delta = data["d"]
    runs = [{
        "name": _strategy_label(problem, data), "t": result.t, "x": result.x, "h": result.h,
        "evals": _strategy_evaluations(problem, data, len(result.h)), "seconds": elapsed, "message": "",
    }]
    for method in numerics.REFERENCE_METHODS:
        start = time.perf_counter()
        ref = numerics.solve_reference(method, f, t0=data["t0"], x0=data["x0"], a=data["a"], delta=delta)
        runs.append({
            "name": method, "t": ref.t, "x": ref.x, "h": ref.h, "evals": ref.nfev,
            "seconds": time.perf_counter() - start, "message": "" if ref.success else ref.message,
        })
    for item in runs:
        item["ratio"] = [float(v) for v in numerics.realised_local_errors(f, item["t"], item["x"]) / delta]

    note = _("The strategy chooses every step before taking it, from a bound: no step may exceed δ. RK45 and DOP853 "
             "(atol = δ) choose the step after trying it, from an error estimate: for them δ is a target, not a bound. "
             "Most evaluations of the strategy come from its bounds on a 50 × 50 grid.")
    return charts.comparison_charts(runs), _comparison_table(runs, note)


def _comparison_table(runs: list[dict], note: str) -> dict:
    return {
        "columns": [_("Method"), _("Steps"), _("Evaluations of f and its derivatives"),
                    _("Largest local error / δ"), _("Steps above δ"), _("Time")],
        "rows": [
            [item["name"], str(len(item["h"])), f"{item['evals']:,}".replace(",", " "),
             _fmt(max(item["ratio"])) if item["ratio"] else "–",
             str(sum(1 for v in item["ratio"] if v > 1.0)), f"{item['seconds'] * 1000:.0f} ms"]
            for item in runs
        ],
        "note": note,
        "notes": [item["name"] + ": " + item["message"] for item in runs if item["message"]],
    }


def _system_functions(problem: Problem, data: dict):
    """``(point, vectorised)``: the right-hand side ``A X (+ phi(t, X))`` for one state ``(n,)`` and for
    many states at once (times ``(N,)``, states ``(n, N)``)."""
    n = problem.n
    A = np.array([[data[f"a{i}{j}"] for j in range(1, n + 1)] for i in range(1, n + 1)], dtype=float)
    if problem.family == "linear":
        return (lambda t, y: A @ y), (lambda tt, Z: A @ Z)
    args = (numerics.TIME_SYMBOL, *numerics.STATE_SYMBOLS[:n])
    parts = [sp.lambdify(args, data[f"fi{i}"], modules="numpy") for i in range(n)]

    def phi(tt, Z):
        with np.errstate(all="ignore"):
            return np.stack([np.broadcast_to(np.asarray(c(tt, *Z), dtype=float), np.shape(tt)) for c in parts])

    return (lambda t, y: A @ y + phi(np.float64(t), y)), (lambda tt, Z: A @ Z + phi(tt, Z))


def system_comparison(problem: Problem, result: SystemResult, data: dict, elapsed: float,
                      meanings: list[str] | None = None) -> tuple[list[dict], dict]:
    """A system strategy next to RK45 and DOP853. SciPy measures the error estimate in the RMS norm
    of the components, so ``atol = delta / sqrt(n)`` targets ``||LE||_2 <= delta``, the norm used here."""
    n = problem.n
    delta = data["d"]
    point, vectorised = _system_functions(problem, data)
    steps = len(result.h)
    runs = [{
        "name": _strategy_label(problem, data), "t": result.t, "comps": result.comps, "h": result.h,
        "evals": steps * (1 if problem.family == "linear" else 3), "seconds": elapsed, "message": "",
    }]
    for method in numerics.REFERENCE_METHODS:
        start = time.perf_counter()
        ref = numerics.solve_reference_system(method, point, t0=data["t0"], x0=[data[f"x{i}1"] for i in range(1, n + 1)],
                                              a=data["a"], atol=delta / math.sqrt(n))
        runs.append({
            "name": method, "t": ref.t, "comps": ref.x, "h": ref.h, "evals": ref.nfev,
            "seconds": time.perf_counter() - start, "message": "" if ref.success else ref.message,
        })
    for item in runs:
        X = np.array(item["comps"], dtype=float)
        item["norm"] = [float(v) for v in np.linalg.norm(X, axis=0)]
        item["ratio"] = [float(v) for v in numerics.realised_local_errors_system(vectorised, item["t"], X) / delta]
    note = _("The strategy chooses every step before taking it, from a bound: no step may exceed δ_L. RK45 and DOP853 "
             "choose the step after trying it, from an error estimate: for them δ_L is a target, not a bound "
             "(atol = δ_L/√N, so that the target is the same Euclidean norm of the local error, ‖LE‖ ≤ δ_L).")
    return charts.system_comparison_charts(runs, meanings), _comparison_table(runs, note)


def run(problem: Problem, data: dict, *, legacy: bool, max_steps: int,
        meanings: list[str] | None = None) -> tuple[object, dict]:
    """Solve and build the payload; returns ``(result, payload)``. ``meanings``: what the components of a
    ready-made system example stand for (prey, predator, ...), shown in the charts and the table."""
    start = time.perf_counter()
    result = solve(problem, data, legacy=legacy, max_steps=max_steps)
    elapsed = time.perf_counter() - start
    payload = result_payload(problem, result, data, elapsed, meanings)
    payload["python"] = python_code(problem, data, legacy=legacy)
    payload["report"] = report_data(problem, data)
    if data.get("cmp") and supports_comparison(problem) and result.rows:
        if problem.family == "scalar":
            payload["charts"], payload["comparison"] = comparison(problem, result, data, elapsed)
        else:
            payload["charts"], payload["comparison"] = system_comparison(problem, result, data, elapsed, meanings)
    return result, payload
