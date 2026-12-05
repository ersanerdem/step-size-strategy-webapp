"""Numerical code the site needs besides the step-size strategies themselves.

The six strategies (Picard, error analysis, Picard + error analysis, Taylor, linear and
non-linear systems) come from the ``stepsize-strategies`` package, the single source of the
algorithms; ``services.solve`` calls it and turns its ``Solution`` into the results below.

This module keeps what the package does not have: the result objects the charts and tables
use, the reference solutions with SciPy's RK45 and DOP853, the realised local error of every
step, and the names of the variables a formula may use. All functions are pure.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Sequence

import numpy as np
import sympy as sp
from scipy.integrate import solve_ivp

try:  # translated messages inside Django, plain English elsewhere
    from django.utils.translation import gettext as _
    from django.utils.translation import gettext_noop as N_
except ImportError:  # pragma: no cover
    def _(message: str) -> str:
        return message

    N_ = _

GRID_POINTS = 50  # the package estimates every maximum on a GRID_POINTS x GRID_POINTS grid
DEFAULT_MAX_STEPS = 5000
MAX_TAYLOR_ORDER = 4  # the site offers orders 1-4 (the package goes up to 8)


class ComputationError(ValueError):
    """The computation cannot be carried out for the given input."""


# Messages of stepsize_strategies.ComputationError, kept here so that makemessages keeps their
# Turkish translations (the package itself is English only; services translates them).
PACKAGE_MESSAGES = (
    N_("The function is not finite on the rectangle around the current point "
       "(division by zero, logarithm of a negative number, overflow ...)."),
    N_("The function value is not finite at a computed point."),
    N_("The solution became infinite or undefined (the solution blows up)."),
    N_("Matrix and initial vector sizes do not match."),
    N_("Matrix, vector and phi sizes do not match."),
    N_("phi (or its derivative) is not finite at the bounding point."),
    N_("phi is not finite at a computed point."),
    N_("a must be greater than 0."),
    N_("b must be greater than 0."),
)


# --------------------------------------------------------------------------- results


@dataclass
class ScalarResult:
    """Result for ``x' = f(t, x)``."""

    rows: list[dict] = field(default_factory=list)  # one dict per step (table rows)
    t: list[float] = field(default_factory=list)  # t_0 ... t_n   (n+1 values)
    x: list[float] = field(default_factory=list)  # x_0 ... x_n   (n+1 values)
    h: list[float] = field(default_factory=list)  # h_0 ... h_{n-1}
    bound: list[float] = field(default_factory=list)  # Taylor only: local error bound of every step
    stopped_by_hp: bool = False
    solution: object = None  # the package's Solution (the fixed-step comparison starts from it)


@dataclass
class SystemResult:
    """Result for systems ``X' = A X (+ phi(t, X))``."""

    n: int
    rows: list[dict] = field(default_factory=list)
    t: list[float] = field(default_factory=list)  # n_steps + 1 values
    h: list[float] = field(default_factory=list)  # n_steps values
    norm: list[float] = field(default_factory=list)  # ||X(t_i)||, n_steps + 1 values
    comps: list[list[float]] = field(default_factory=list)  # comps[j][i], n_steps + 1 values
    local_error: list[float] = field(default_factory=list)  # linear systems only
    stopped_by_hp: bool = False
    solution: object = None  # the package's Solution (the fixed-step comparison starts from it)


# --------------------------------------------------------------------------- helpers


def _scalar_value(fn: Callable, *args: float) -> float:
    with np.errstate(all="ignore"):  # numpy floats: 1/0 -> inf instead of ZeroDivisionError
        value = float(np.asarray(fn(*(np.float64(v) for v in args)), dtype=float))
    if not math.isfinite(value):
        raise ComputationError(_("The function value is not finite at a computed point."))
    return value


def _check_finite(values) -> None:
    if not np.all(np.isfinite(values)):
        raise ComputationError(_("The solution became infinite or undefined (the solution blows up)."))


def _too_many(max_steps: int) -> ComputationError:
    return ComputationError(
        _(
            "More than %(n)d steps would be needed. Increase h*, reduce a, "
            "or increase the error tolerance."
        )
        % {"n": max_steps}
    )


# --------------------------------------------------------------------------- reference methods (SciPy)

REFERENCE_METHODS = ("RK45", "DOP853")
REFERENCE_RTOL = 1e-13  # with atol = delta the per-step tolerance of solve_ivp is about delta
DENSE_POINTS = 400  # the continuous curve of RK45 / DOP853 is drawn on a grid of this many points


@dataclass
class ReferenceRun:
    """A run of ``scipy.integrate.solve_ivp`` (an embedded Runge-Kutta pair with an error estimate)."""

    method: str
    t: list[float]
    x: list[float]
    h: list[float]
    nfev: int
    success: bool
    message: str
    dense_t: list[float] = field(default_factory=list)  # DENSE_POINTS times over the interval, for a smooth curve
    dense_x: list[list[float]] = field(default_factory=list)  # dense_x[j][k]: component j at dense_t[k]


def _dense_curve(sol, t0: float, t_end: float) -> tuple[list[float], list[list[float]]]:
    """The continuous solution of ``solve_ivp(..., dense_output=True)`` on a tight grid (the step
    points alone, joined by straight lines, would cut across the curve: RK45 and DOP853 take long steps)."""
    if getattr(sol, "sol", None) is None or not t_end > t0:  # a failed run without any step: the points are all there is
        return [], []
    grid = np.linspace(t0, t_end, DENSE_POINTS)
    values = np.atleast_2d(sol.sol(grid))
    return [float(v) for v in grid], [[float(v) for v in row] for row in values]


def solve_reference(method: str, f: Callable, *, t0: float, x0: float, a: float, delta: float) -> ReferenceRun:
    """Solve ``x' = f(t, x)`` on ``[t0, t0 + a]`` with SciPy's ``RK45`` or ``DOP853``.

    The tolerance is ``atol = delta`` and a tiny ``rtol``, so the error *estimate* of every
    accepted step is kept below about ``delta``. Unlike the step-size strategies this is a target
    for an estimate, not a bound.
    """
    if method not in REFERENCE_METHODS:
        raise ValueError(f"unknown method {method!r}")

    def rhs(t, y):
        return [_scalar_value(f, t, y[0])]

    sol = solve_ivp(rhs, (t0, t0 + a), [x0], method=method, atol=delta, rtol=REFERENCE_RTOL, dense_output=True)
    t = [float(v) for v in sol.t]
    x = [float(v) for v in sol.y[0]]
    _check_finite(x)
    dense_t, dense_x = _dense_curve(sol, t[0], t[-1])
    return ReferenceRun(
        method=method, t=t, x=x, h=[t[i + 1] - t[i] for i in range(len(t) - 1)],
        nfev=int(sol.nfev), success=bool(sol.success), message=str(sol.message), dense_t=dense_t, dense_x=dense_x,
    )


def _dop853_tableau():
    """Coefficients of the 12-stage, order 8 Dormand-Prince method (from SciPy), or ``None``."""
    try:
        from scipy.integrate._ivp import dop853_coefficients as c
    except ImportError:  # pragma: no cover - SciPy moved its private module
        return None
    n = c.N_STAGES
    return np.asarray(c.A[:n, :n], dtype=float), np.asarray(c.B, dtype=float), np.asarray(c.C[:n], dtype=float)


def _flow_all_steps(F: Callable, t: np.ndarray, Z0: np.ndarray, substeps: int) -> np.ndarray:
    """``z_i(t_{i+1})`` for every step ``i``: ``z_i' = F(t, z_i)``, ``z_i(t_i) = Z0[:, i]``.

    ``F(tt, Z)`` takes times of shape ``(N,)`` and states of shape ``(n, N)`` and returns
    ``(n, N)``: all steps are integrated at once. Order 8 Dormand-Prince on ``substeps`` fixed
    substeps (classical RK4 on 32 times as many if SciPy's coefficients are not available).
    """
    ts, z, h_all = t[:-1].copy(), Z0.copy(), np.diff(t)

    def G(tt, zz):
        with np.errstate(all="ignore"):
            return np.broadcast_to(np.asarray(F(tt, zz), dtype=float), zz.shape)

    tableau = _dop853_tableau()
    if tableau is None:
        n_sub = 32 * substeps
        h = h_all / n_sub
        for _ in range(n_sub):
            k1 = G(ts, z)
            k2 = G(ts + h / 2, z + h / 2 * k1)
            k3 = G(ts + h / 2, z + h / 2 * k2)
            k4 = G(ts + h, z + h * k3)
            z = z + h / 6 * (k1 + 2 * k2 + 2 * k3 + k4)
            ts = ts + h
        return z
    A, B, C = tableau
    h = h_all / substeps
    k = np.empty((len(C),) + z.shape)
    for _ in range(substeps):
        for s in range(len(C)):
            k[s] = G(ts + C[s] * h, z + h * np.tensordot(A[s, :s], k[:s], axes=1))
        z = z + h * np.tensordot(B, k, axes=1)
        ts = ts + h
    return z


def realised_local_errors_system(F: Callable, t: Sequence[float], X: np.ndarray, *, substeps: int = 8) -> np.ndarray:
    """``||z_i(t_{i+1}) - X_{i+1}||_2`` for every step of a computed solution of ``X' = F(t, X)``.

    ``X`` has shape ``(n, steps + 1)``; ``F`` as in :func:`_flow_all_steps`. The reference error
    is many orders of magnitude below the local errors shown, except where those are already at
    rounding level (about 1e-15 relative).
    """
    t = np.asarray(t, dtype=float)
    X = np.asarray(X, dtype=float)
    if t.size < 2:
        return np.zeros(0)
    errors = np.linalg.norm(_flow_all_steps(F, t, X[:, :-1], substeps) - X[:, 1:], axis=0)
    if not np.all(np.isfinite(errors)):
        raise ComputationError(_("The local error could not be computed (the solution is not finite)."))
    return errors


def realised_local_errors(f: Callable, t: Sequence[float], x: Sequence[float], *, substeps: int = 8) -> np.ndarray:
    """``|z_i(t_{i+1}) - x_{i+1}|`` for every step of a computed solution of ``x' = f(t, x)``;
    ``z_i`` solves ``z' = f(t, z)``, ``z(t_i) = x_i`` (the scalar case of the function above)."""
    def F(tt, Z):
        return np.broadcast_to(np.asarray(f(tt, Z[0]), dtype=float), Z.shape[1:])[None, :]

    return realised_local_errors_system(F, t, np.asarray(x, dtype=float).reshape(1, -1), substeps=substeps)


def solve_reference_system(method: str, F: Callable, *, t0: float, x0: Sequence[float], a: float,
                           atol: float) -> ReferenceRun:
    """``X' = F(t, X)`` (``F`` takes a scalar time and a vector ``(n,)``) with SciPy's RK45 or DOP853.

    ``atol`` is used for every component; SciPy measures the error estimate in the RMS norm of the
    components scaled by ``atol``, so ``atol = delta / sqrt(n)`` targets ``||LE||_2 <= delta``.
    ``ReferenceRun.x`` holds the components, ``x[j][i]``.
    """
    if method not in REFERENCE_METHODS:
        raise ValueError(f"unknown method {method!r}")

    def rhs(t, y):
        with np.errstate(all="ignore"):
            value = np.asarray(F(np.float64(t), np.asarray(y, dtype=float)), dtype=float).reshape(-1)
        if not np.all(np.isfinite(value)):
            raise ComputationError(_("The function value is not finite at a computed point."))
        return value

    sol = solve_ivp(rhs, (t0, t0 + a), list(x0), method=method, atol=atol, rtol=REFERENCE_RTOL, dense_output=True)
    t = [float(v) for v in sol.t]
    comps = [[float(v) for v in row] for row in sol.y]
    _check_finite(sol.y)
    dense_t, dense_x = _dense_curve(sol, t[0], t[-1])
    return ReferenceRun(
        method=method, t=t, x=comps, h=[t[i + 1] - t[i] for i in range(len(t) - 1)],
        nfev=int(sol.nfev), success=bool(sol.success), message=str(sol.message), dense_t=dense_t, dense_x=dense_x,
    )


# --------------------------------------------------------------------------- variable names

STATE_SYMBOL_NAMES = ("x", "y", "z", "w")  # names usable in phi(t, x, y, z, w)
TIME_SYMBOL = sp.Symbol("t")
STATE_SYMBOLS = tuple(sp.Symbol(name) for name in STATE_SYMBOL_NAMES)


def symbol_table(n: int) -> dict[str, sp.Symbol]:
    """Names allowed inside phi_j for an ``n``-dimensional system (``n=1``: t, x)."""
    table = {"t": TIME_SYMBOL}
    table.update({name: STATE_SYMBOLS[j] for j, name in enumerate(STATE_SYMBOL_NAMES[:n])})
    return table
