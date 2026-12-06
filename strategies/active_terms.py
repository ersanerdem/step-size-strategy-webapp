"""Which term of a strategy's step formula limits each step (#9).

The package returns the steps, not the bounds behind them, so the numbers are recomputed here from the
solution itself with the package's own ``rect_max_abs`` (the same grid, the same rectangle
``R_i = {|t - t_i| <= a, |x - x_i| <= b}`` around the current point). Every function is pure.

Keys of a term: ``a`` (the interval length), ``b`` (the Picard term ``b / M_1``), ``delta`` (the error term
of the formula, whatever the strategy) and ``T`` (the last step, cut off to land on ``T = t_0 + a``).
"""

from __future__ import annotations

import math

import numpy as np
import sympy as sp
from stepsize_strategies import _core as core
from stepsize_strategies import api as package_api

from . import numerics

_T = numerics.TIME_SYMBOL
_X = numerics.STATE_SYMBOLS[0]
LABELS = {"a": "a", "b": "b", "delta": "δ_L", "T": "T"}  # the text of the "active term" column
_REL = 1e-9


def _legacy(result) -> bool:
    solution = getattr(result, "solution", None)
    return bool(getattr(solution, "parameters", {}).get("legacy", False))


def _total_derivative(expr):
    return sp.diff(expr, _X) * expr + sp.diff(expr, _T)


def _pi_radius(result, data: dict, df, index: int, legacy: bool) -> float:
    """The search radius ``b_i`` of Picard + error analysis (it shrinks like h², replayed from the steps)."""
    a, radius = data["a"], data["b"]
    for j in range(1, index + 1):
        tm = core.rect_max_abs(df, result.t[j], result.x[j - 1], a, radius, legacy=legacy)
        radius = min(radius, 0.5 * tm * result.h[j - 1] ** 2)
    return radius


def _scalar_terms(problem, data: dict, result, i: int, cache: dict) -> dict:
    a, b, delta = data["a"], data["b"], data.get("d")
    t, x = result.t[i], result.x[i]
    legacy = _legacy(result)
    method = problem.method
    if "f" not in cache:
        cache["f"] = sp.lambdify((_T, _X), data["f"], modules="numpy")
        cache["df"] = sp.lambdify((_T, _X), _total_derivative(data["f"]), modules="numpy") if method in ("error", "pi") else None
        if method == "taylor":
            cache["derivs"] = package_api._taylor_derivatives(data["f"], data["k"])
    f, df = cache["f"], cache["df"]
    info: dict = {"a": a, "b": b}
    terms: dict = {}
    if method == "picard":
        m1 = core.rect_max_abs(f, t, x, a, b, legacy=legacy)
        info["M1"] = m1
        terms = {"a": a, "b": math.inf if m1 == 0 else b / m1}
    elif method == "error":
        mt = core.rect_max_abs(df, t, x, a, b, legacy=legacy)
        info["M2"] = mt
        terms = {"delta": math.inf if mt == 0 else math.sqrt(2.0 * delta / mt)}
    elif method == "pi":
        radius = b if i == 0 else _pi_radius(result, data, df, i, legacy)
        m1 = core.rect_max_abs(f, t, x, a, radius, legacy=legacy)
        info.update({"M1": m1, "radius": radius})
        terms = {"a": a, "b": math.inf if m1 == 0 else radius / m1}
    else:  # taylor
        k = data["k"]
        derivs = cache["derivs"]
        m1 = core.rect_max_abs(derivs[0], t, x, a, b)
        mk = core.rect_max_abs(derivs[k], t, x, a, b)
        info.update({"M1": m1, "Mk1": mk, "k": k})
        terms = {"a": a, "b": math.inf if m1 == 0 else b / m1,
                 "delta": math.inf if mk == 0 else (math.factorial(k + 1) * delta / mk) ** (1.0 / (k + 1))}
    return {"terms": terms, "info": info}


def _system_terms(problem, data: dict, result, i: int, cache: dict) -> dict:
    n, b, delta = problem.n, data["b"], data["d"]
    if "alpha" not in cache:
        cache["alpha"] = max(abs(data[f"a{r}{c}"]) for r in range(1, n + 1) for c in range(1, n + 1))
        if problem.family == "nonlinear":
            matrix = [[data[f"a{r}{c}"] for c in range(1, n + 1)] for r in range(1, n + 1)]
            cache["model"] = core.build_nonlinear_model(matrix, [data[f"fi{j}"] for j in range(n)], legacy=_legacy(result))
    alpha = cache["alpha"]
    beta = max(b + abs(comp[i]) for comp in result.comps)
    info: dict = {"alpha": alpha, "beta": beta, "n": n}
    if problem.family == "linear":
        h = math.inf if alpha == 0 else math.sqrt(2.0 * delta / beta) / (alpha * n ** 1.25)
        return {"terms": {"delta": h}, "info": info}
    probe = (data["t0"] + data["a"], *([beta] * n))
    model = cache["model"]
    gamma = float(np.max(np.abs(model.phi(*probe))))
    eta = float(np.max(np.abs(model.dphi(*probe))))
    denominator = n ** 2 * beta * alpha ** 2 + n * alpha * gamma + eta
    info.update({"gamma": gamma, "eta": eta, "denominator": denominator})
    h = math.inf if denominator == 0 else math.sqrt(2.0 * delta / denominator) / n ** 0.25
    return {"terms": {"delta": h}, "info": info}


def step_terms(problem, data: dict, result, i: int, cache: dict | None = None) -> dict:
    """The candidate terms of step ``i`` and what they are made of: ``{"terms": {key: value}, "info": {...},
    "active": key}``. The step is cut off to land on ``T`` when the formula would overshoot: then ``T`` is a term
    too (its value is the step that is left) and the active one."""
    cache = {} if cache is None else cache
    found = (_scalar_terms if problem.family == "scalar" else _system_terms)(problem, data, result, i, cache)
    terms = dict(found["terms"])
    step = result.h[i]
    natural = min(terms.values())
    if natural > step * (1 + _REL):
        terms["T"] = step
        active = "T"
    else:
        active = min(terms, key=lambda key: (terms[key], key != "delta"))
        if "a" in terms and abs(terms["a"] - step) <= _REL * abs(step):
            active = "a"  # a tie between a and another term is shown as a: the interval is the simpler reason
    return {"terms": terms, "info": found["info"], "active": active}


def active_keys(problem, data: dict, result) -> list[str]:
    """The key of the active term of every step. Only the last step can be cut off by ``T``, so only it is
    recomputed; the others follow from ``h`` (and, for Taylor, from the package's own ``limit``)."""
    count = len(result.h)
    keys: list[str] = []
    for i in range(count - 1):
        h = result.h[i]
        if problem.family != "scalar":
            keys.append("delta")
        elif problem.method == "error":
            keys.append("delta")
        elif abs(h - data["a"]) <= _REL * data["a"]:
            keys.append("a")
        elif problem.method == "taylor" and result.bound[i] >= data["d"] * (1 - _REL):
            keys.append("delta")  # the step is the error term exactly when its bound M h^(k+1)/(k+1)! equals δ_L
        else:
            keys.append("b")
    if count:
        keys.append(step_terms(problem, data, result, count - 1)["active"])
    return keys
