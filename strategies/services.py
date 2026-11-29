"""Glue between validated form data, the numerical core and the JSON sent to the page."""

from __future__ import annotations

import math
import time

import numpy as np
import sympy as sp
from django.utils.translation import gettext as _

from . import charts, numerics
from .catalog import Problem
from .numerics import ScalarResult, SystemResult

_T = numerics.TIME_SYMBOL
_X = numerics.STATE_SYMBOLS[0]


def solve(problem: Problem, data: dict, *, legacy: bool, max_steps: int) -> ScalarResult | SystemResult:
    """Run the algorithm selected by ``problem`` with already validated ``data``."""
    if problem.family == "scalar" and problem.method == "taylor":
        expr = data["f"]
        derivs = [expr]  # D_0 = f,  D_{m+1} = dD_m/dt + dD_m/dx * f
        for _m in range(data["k"]):
            derivs.append(sp.diff(derivs[-1], _T) + sp.diff(derivs[-1], _X) * expr)
        fns = [sp.lambdify((_T, _X), d, modules="numpy") for d in derivs]
        return numerics.solve_taylor(
            fns, t0=data["t0"], x0=data["x0"], a=data["a"], b=data["b"], hp=data["hp"],
            delta=data["d"], max_steps=max_steps,
        )

    if problem.family == "scalar":
        expr = data["f"]
        f = sp.lambdify((_T, _X), expr, modules="numpy")
        df = None
        if problem.method in ("error", "pi"):
            total = sp.diff(expr, _X) * expr + sp.diff(expr, _T)  # f_x * f + f_t
            df = sp.lambdify((_T, _X), total, modules="numpy")
        return numerics.solve_scalar(
            problem.method, f, df,
            t0=data["t0"], x0=data["x0"], a=data["a"], b=data["b"], hp=data["hp"],
            delta=data.get("d"), max_steps=max_steps, legacy=legacy,
        )

    n = problem.n
    matrix = [[data[f"a{i}{j}"] for j in range(1, n + 1)] for i in range(1, n + 1)]
    start = [data[f"x{i}1"] for i in range(1, n + 1)]
    common = dict(t0=data["t0"], a=data["a"], b=data["b"], hp=data["hp"], delta=data["d"], max_steps=max_steps)

    if problem.family == "linear":
        return numerics.solve_linear_system(matrix, start, legacy=legacy, **common)

    phi = [data[f"fi{i}"] for i in range(n)]
    model = numerics.build_nonlinear_model(matrix, phi, legacy=legacy)
    return numerics.solve_nonlinear_system(matrix, start, model, **common)


def _fmt(value: float) -> str:
    return format(value, ".6g")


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


def result_payload(problem: Problem, result, data: dict, elapsed: float) -> dict:
    """Everything the page needs to show a result, as JSON-ready data."""
    keys = [key for key, _plain, _latex in problem.columns]
    if problem.family == "scalar":
        chart_list = charts.scalar_charts(result)
    else:
        chart_list = charts.system_charts(result, with_local_error=problem.family == "linear")
    notice = None
    if result.stopped_by_hp:
        notice = _("The integration stopped because the step size became smaller than h*.")
    elif not result.rows:
        notice = _("No step was taken.")
    return {
        "ok": True,
        "notice": notice,
        "summary": summary(problem, result, data, elapsed),
        "columns": [{"key": key, "latex": latex} for key, _plain, latex in problem.columns],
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


def system_comparison(problem: Problem, result: SystemResult, data: dict, elapsed: float) -> tuple[list[dict], dict]:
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
    return charts.system_comparison_charts(runs), _comparison_table(runs, note)


def run(problem: Problem, data: dict, *, legacy: bool, max_steps: int) -> tuple[object, dict]:
    """Solve and build the payload; returns ``(result, payload)``."""
    start = time.perf_counter()
    result = solve(problem, data, legacy=legacy, max_steps=max_steps)
    elapsed = time.perf_counter() - start
    payload = result_payload(problem, result, data, elapsed)
    if data.get("cmp") and supports_comparison(problem) and result.rows:
        compare = comparison if problem.family == "scalar" else system_comparison
        payload["charts"], payload["comparison"] = compare(problem, result, data, elapsed)
    return result, payload
