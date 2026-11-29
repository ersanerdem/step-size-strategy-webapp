"""Numerical core of the step-size strategies (no Django, no plotting, no file I/O).

All functions are pure: they take numbers / callables and return a result object.
That makes them testable and safe to call from concurrent requests (the old views
wrote intermediate files that every visitor shared).

Behaviour is kept identical to the original views, with these deliberate fixes:

* ``legacy=False`` (default)
    - the bound ``M`` is the maximum over the *whole* rectangle
      ``|t - t_i| <= a, |x - x_i| <= b`` (a 50x50 grid). The old code paired two
      ``linspace`` arrays element by element, i.e. only looked at one diagonal.
    - the local error of linear systems uses the matrix exponential
      ``scipy.linalg.expm(h*A)``. The old code used ``numpy.exp(A*h)`` which is the
      element-wise exponential and is wrong for non-diagonal ``A``.
    - the total derivative of phi for non-linear systems is
      ``phi_t + J_x(phi) (A X + phi)``; the old code paired the terms in the wrong order.
* ``legacy=True`` reproduces the original numbers exactly.
* The loop stops cleanly when ``h < h*`` and when the interval is exhausted. The old
  code crashed with an ``IndexError`` (hidden by a bare ``except``) when ``h == h*``.
* Every run is limited to ``max_steps`` steps.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Sequence

import numpy as np
import sympy as sp
from scipy.integrate import solve_ivp
from scipy.linalg import expm

try:  # translated messages inside Django, plain English elsewhere
    from django.utils.translation import gettext as _
except ImportError:  # pragma: no cover
    def _(message: str) -> str:
        return message

GRID_POINTS = 50
DEFAULT_MAX_STEPS = 5000
_END_TOLERANCE = 1e-12


class ComputationError(ValueError):
    """The computation cannot be carried out for the given input."""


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


# --------------------------------------------------------------------------- helpers


def _check_inputs(a: float, b: float, hp: float, delta: float | None = None) -> None:
    if not a > 0:
        raise ComputationError(_("a must be greater than 0."))
    if not b > 0:
        raise ComputationError(_("b must be greater than 0."))
    if hp < 0:
        raise ComputationError(_("h* must not be negative."))
    if delta is not None and not delta > 0:
        raise ComputationError(_("The error tolerance must be greater than 0."))


def _choose_step(h: float, covered: float, a: float, hp: float) -> float | None:
    """Return the step to take, or ``None`` when the integration must stop."""
    remaining = a - covered
    if remaining <= _END_TOLERANCE * max(1.0, abs(a)):
        return None  # reached t0 + a
    if not (h > 0 and h >= hp):
        return None  # step size fell below the prescribed minimum h*
    return min(h, remaining)


def _finished(covered: float, a: float) -> bool:
    return covered >= a - _END_TOLERANCE * max(1.0, abs(a))


def rect_max_abs(
    fn: Callable,
    t_center: float,
    x_center: float,
    a: float,
    b: float,
    *,
    legacy: bool = False,
) -> float:
    """max |fn(t, x)| over ``|t - t_c| <= a, |x - x_c| <= b`` (grid approximation)."""
    ts = np.linspace(t_center - a, t_center + a, GRID_POINTS)
    xs = np.linspace(x_center - b, x_center + b, GRID_POINTS)
    if legacy:
        grid_t, grid_x = ts, xs  # original behaviour: pair the points (one diagonal)
    else:
        grid_t, grid_x = np.meshgrid(ts, xs)
    with np.errstate(all="ignore"):
        values = np.abs(np.asarray(fn(grid_t, grid_x), dtype=float))
    values = np.broadcast_to(values, grid_t.shape)
    peak = float(np.max(values))
    if not math.isfinite(peak):
        raise ComputationError(
            _(
                "The function is not finite on the rectangle around the current point "
                "(division by zero, logarithm of a negative number, overflow ...)."
            )
        )
    return peak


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


# --------------------------------------------------------------------------- scalar equations


def solve_scalar(
    method: str,
    f: Callable,
    df: Callable | None,
    *,
    t0: float,
    x0: float,
    a: float,
    b: float,
    hp: float,
    delta: float | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    legacy: bool = False,
) -> ScalarResult:
    """Explicit Euler with a variable step.

    ``method``:
        ``"picard"``  h = min(a, b/M),               M = max|f|
        ``"error"``   h = sqrt(2*delta/M),           M = max|f_t + f_x f|
        ``"pi"``      Picard + error analysis: the radius b_i shrinks with the
                      second derivative bound, h = min(a, b_i/M_i).

    ``df`` is the total derivative ``f_t + f_x f`` (needed for ``error`` and ``pi``).
    """
    if method not in ("picard", "error", "pi"):
        raise ValueError(f"unknown method {method!r}")
    if method in ("error", "pi") and df is None:
        raise ValueError("df is required for this method")
    _check_inputs(a, b, hp, delta if method == "error" else None)

    res = ScalarResult()
    t, x, covered = t0, x0, 0.0
    res.t.append(t)
    res.x.append(x)
    radius = b  # b_i, only changes for method == "pi"
    prev_h = 0.0
    prev_radius = b

    i = 0
    while True:
        if i >= max_steps:
            raise _too_many(max_steps)

        if method == "picard":
            m = rect_max_abs(f, t, x, a, b, legacy=legacy)
            h = a if m == 0 else min(a, b / m)
        elif method == "error":
            m = rect_max_abs(df, t, x, a, b, legacy=legacy)
            h = math.inf if m == 0 else math.sqrt(2.0 * delta / m)
        else:  # "pi"
            if i == 0:
                radius = b
            else:
                tm = rect_max_abs(df, t, res.x[i - 1], a, prev_radius, legacy=legacy)
                radius = min(prev_radius, 0.5 * tm * prev_h**2)
            m = rect_max_abs(f, t, x, a, radius, legacy=legacy)
            h = a if m == 0 else min(a, radius / m)

        if method == "pi" and i == 0:
            step = h if h > 0 else None  # the original always performs the first step
        else:
            step = _choose_step(h, covered, a, hp)
        if step is None:
            res.stopped_by_hp = not _finished(covered, a)
            break

        slope = _scalar_value(f, t, x)
        res.rows.append({"ite": i, "hi": step, "ti": t, "xi": x})
        res.h.append(step)
        x = x + step * slope
        t = t + step
        covered += step
        _check_finite([x, t])
        res.t.append(t)
        res.x.append(x)
        prev_h, prev_radius = step, radius
        i += 1

    return res


# --------------------------------------------------------------------------- Taylor methods

MAX_TAYLOR_ORDER = 4


def solve_taylor(
    derivs: Sequence[Callable],
    *,
    t0: float,
    x0: float,
    a: float,
    b: float,
    hp: float,
    delta: float,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> ScalarResult:
    """Taylor method of order ``k`` for ``x' = f(t, x)`` with an a priori step.

    ``derivs`` holds ``k + 1`` callables ``D_0 .. D_k`` with ``x^{(m+1)} = D_m(t, x)``
    along solutions: ``D_0 = f`` and ``D_{m+1} = dD_m/dt + dD_m/dx * f``.

    One step is ``x_{i+1} = x_i + sum_{m=1..k} h^m / m! * D_{m-1}(t_i, x_i)``. Its local
    error is ``h^{k+1} / (k+1)! * |x^{(k+1)}(xi)|``, so the step

        h_i = min{ a, b / M_1, ((k+1)! delta / M_{k+1})^{1/(k+1)} }

    with ``M_1 = max|D_0|`` and ``M_{k+1} = max|D_k|`` over the rectangle
    ``|t - t_i| <= a, |x - x_i| <= b`` keeps the local error below ``delta``. The
    Picard part ``b / M_1`` keeps the exact solution through ``(t_i, x_i)`` inside that
    rectangle during the step, so the bound ``M_{k+1}`` really applies. ``k = 1`` is
    Euler's method. The bound covers the truncation error of the step; floating-point
    rounding comes on top of it, and the maxima are estimated on a grid.

    The same algorithm as ``stepsize_strategies.taylor`` (Python package, version 0.2).
    """
    if len(derivs) < 2:
        raise ValueError("derivs must contain at least D_0 and D_1 (order >= 1)")
    _check_inputs(a, b, hp, delta)
    k = len(derivs) - 1
    factorials = [math.factorial(m) for m in range(k + 2)]

    res = ScalarResult()
    t, x, covered = t0, x0, 0.0
    res.t.append(t)
    res.x.append(x)

    i = 0
    while True:
        if i >= max_steps:
            raise _too_many(max_steps)
        m1 = rect_max_abs(derivs[0], t, x, a, b)
        mk = rect_max_abs(derivs[k], t, x, a, b)
        h_picard = a if m1 == 0 else min(a, b / m1)
        h_error = math.inf if mk == 0 else (factorials[k + 1] * delta / mk) ** (1.0 / (k + 1))
        step = _choose_step(min(h_picard, h_error), covered, a, hp)
        if step is None:
            res.stopped_by_hp = not _finished(covered, a)
            break

        increment = 0.0
        power = 1.0
        for m in range(1, k + 1):
            power *= step
            increment += power / factorials[m] * _scalar_value(derivs[m - 1], t, x)
        bound = mk * step ** (k + 1) / factorials[k + 1]
        res.rows.append({"ite": i, "hi": step, "ti": t, "xi": x, "Bi": bound})
        res.h.append(step)
        res.bound.append(bound)
        x = x + increment
        t = t + step
        covered += step
        _check_finite([x, t])
        res.t.append(t)
        res.x.append(x)
        i += 1

    return res


# --------------------------------------------------------------------------- reference methods (SciPy)

REFERENCE_METHODS = ("RK45", "DOP853")
REFERENCE_RTOL = 1e-13  # with atol = delta the per-step tolerance of solve_ivp is about delta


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


def solve_reference(method: str, f: Callable, *, t0: float, x0: float, a: float, delta: float) -> ReferenceRun:
    """Solve ``x' = f(t, x)`` on ``[t0, t0 + a]`` with SciPy's ``RK45`` or ``DOP853``.

    The tolerance is ``atol = delta`` and a tiny ``rtol``, so the error *estimate* of every
    accepted step is kept below about ``delta``. Unlike the strategies above this is a target
    for an estimate, not a bound.
    """
    if method not in REFERENCE_METHODS:
        raise ValueError(f"unknown method {method!r}")

    def rhs(t, y):
        return [_scalar_value(f, t, y[0])]

    sol = solve_ivp(rhs, (t0, t0 + a), [x0], method=method, atol=delta, rtol=REFERENCE_RTOL)
    t = [float(v) for v in sol.t]
    x = [float(v) for v in sol.y[0]]
    _check_finite(x)
    return ReferenceRun(
        method=method, t=t, x=x, h=[t[i + 1] - t[i] for i in range(len(t) - 1)],
        nfev=int(sol.nfev), success=bool(sol.success), message=str(sol.message),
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

    sol = solve_ivp(rhs, (t0, t0 + a), list(x0), method=method, atol=atol, rtol=REFERENCE_RTOL)
    t = [float(v) for v in sol.t]
    comps = [[float(v) for v in row] for row in sol.y]
    _check_finite(sol.y)
    return ReferenceRun(
        method=method, t=t, x=comps, h=[t[i + 1] - t[i] for i in range(len(t) - 1)],
        nfev=int(sol.nfev), success=bool(sol.success), message=str(sol.message),
    )


# --------------------------------------------------------------------------- systems (shared)


def _as_column(values: Sequence[float]) -> np.ndarray:
    return np.asarray(values, dtype=float).reshape(-1, 1)


def _push_state(res: SystemResult, time: float, vec: np.ndarray) -> None:
    res.t.append(time)
    res.norm.append(float(np.linalg.norm(vec)))
    for j in range(res.n):
        res.comps[j].append(float(vec[j, 0]))


# --------------------------------------------------------------------------- linear systems


def solve_linear_system(
    A: Sequence[Sequence[float]],
    x0: Sequence[float],
    *,
    t0: float,
    a: float,
    b: float,
    hp: float,
    delta: float,
    max_steps: int = DEFAULT_MAX_STEPS,
    legacy: bool = False,
) -> SystemResult:
    """Euler for ``X' = A X`` with  h = sqrt(2*delta/beta) / (alpha * N**1.25).

    ``alpha = max|a_ij|``, ``beta = max(b + |X_k|)``. The local error of every step is
    ``|| exp(h A) X_k - X_{k+1} ||`` (``expm`` unless ``legacy``).
    """
    A = np.asarray(A, dtype=float)
    n = A.shape[0]
    if A.shape != (n, n) or len(x0) != n:
        raise ComputationError(_("Matrix and initial vector sizes do not match."))
    _check_inputs(a, b, hp, delta)

    alpha = float(np.max(np.abs(A)))
    y = _as_column(x0)
    res = SystemResult(n=n, comps=[[] for _ in range(n)])
    t, covered = t0, 0.0

    _push_state(res, t, y)
    k = 0
    while True:
        if k >= max_steps:
            raise _too_many(max_steps)
        beta = float(np.max(b + np.abs(y)))
        h = math.inf if alpha == 0 else math.sqrt(2.0 * delta / beta) / (alpha * n**1.25)
        step = _choose_step(h, covered, a, hp)
        if step is None:
            res.stopped_by_hp = not _finished(covered, a)
            break

        y_next = y + step * (A @ y)
        exact = (np.exp(A * step) if legacy else expm(A * step)) @ y
        local_error = float(np.linalg.norm(exact - y_next))
        _check_finite(y_next)

        row = {"ite": k, "hi": step, "ti": t, "Xti": res.norm[-1], "LEi": local_error}
        for j in range(n):
            row[f"x{j + 1}ti"] = float(y[j, 0])
        res.rows.append(row)
        res.h.append(step)
        res.local_error.append(local_error)

        y = y_next
        t += step
        covered += step
        _push_state(res, t, y)
        k += 1
    return res


# --------------------------------------------------------------------------- non-linear systems

STATE_SYMBOL_NAMES = ("x", "y", "z", "w")  # names usable in phi(t, x, y, z, w)
TIME_SYMBOL = sp.Symbol("t")
STATE_SYMBOLS = tuple(sp.Symbol(name) for name in STATE_SYMBOL_NAMES)


def symbol_table(n: int) -> dict[str, sp.Symbol]:
    """Names allowed inside phi_j for an ``n``-dimensional system (``n=1``: t, x)."""
    table = {"t": TIME_SYMBOL}
    table.update({name: STATE_SYMBOLS[j] for j, name in enumerate(STATE_SYMBOL_NAMES[:n])})
    return table


@dataclass
class NonlinearModel:
    n: int
    phi: Callable  # (t, x1..xn) -> array (n,)
    dphi: Callable  # total time derivative of phi along solutions of X' = A X + phi


def build_nonlinear_model(
    A: Sequence[Sequence[float]],
    phi_exprs: Sequence[sp.Expr],
    *,
    legacy: bool = False,
) -> NonlinearModel:
    """Compile phi and its total time derivative along solutions of ``X' = A X + phi``.

    Correct formula:  d(phi)/dt = phi_t + J_x(phi) * (A X + phi).

    The original code multiplied the Jacobian columns ``(t, x1..xn)`` by the vector
    ``(x1', .., xn', 1)`` - i.e. in the wrong order (phi_t was paired with x1', phi_x1
    with x2', ...). ``legacy=True`` reproduces that ordering.
    """
    n = len(phi_exprs)
    xs = STATE_SYMBOLS[:n]
    phi = sp.Matrix(list(phi_exprs))
    a_matrix = sp.Matrix([[sp.Float(v) for v in row] for row in A])
    state = sp.Matrix(list(xs))
    rhs = a_matrix * state + phi
    if legacy:
        jac_full = phi.jacobian([TIME_SYMBOL, *xs])  # n x (n+1), columns t, x1..xn
        total = jac_full * sp.Matrix([*rhs, sp.Integer(1)])
    else:
        total = phi.diff(TIME_SYMBOL) + phi.jacobian(list(xs)) * rhs

    args = (TIME_SYMBOL, *xs)
    phi_fn = sp.lambdify(args, phi, modules="numpy")
    dphi_fn = sp.lambdify(args, total, modules="numpy")

    def _wrap(fn: Callable) -> Callable:
        def call(*values: float) -> np.ndarray:
            with np.errstate(all="ignore"):  # numpy floats: 1/0 -> inf instead of ZeroDivisionError
                return np.asarray(fn(*(np.float64(v) for v in values)), dtype=float).reshape(-1)

        return call

    return NonlinearModel(n=n, phi=_wrap(phi_fn), dphi=_wrap(dphi_fn))


def solve_nonlinear_system(
    A: Sequence[Sequence[float]],
    x0: Sequence[float],
    model: NonlinearModel,
    *,
    t0: float,
    a: float,
    b: float,
    hp: float,
    delta: float,
    max_steps: int = DEFAULT_MAX_STEPS,
) -> SystemResult:
    """Euler for ``X' = A X + phi(t, X)``.

    h = sqrt(2*delta / (N^2 beta alpha^2 + N alpha gamma + eta)) / N^0.25
    with beta = max(b + |X_k|), gamma = max|phi(t0+a, beta, ..)|, eta = max|dphi/dt(t0+a, beta, ..)|.
    """
    A = np.asarray(A, dtype=float)
    n = A.shape[0]
    if n != model.n or A.shape != (n, n) or len(x0) != n:
        raise ComputationError(_("Matrix, vector and phi sizes do not match."))
    _check_inputs(a, b, hp, delta)

    alpha = float(np.max(np.abs(A)))
    y = _as_column(x0)
    res = SystemResult(n=n, comps=[[] for _ in range(n)])
    t, covered = t0, 0.0
    t_end = t0 + a

    _push_state(res, t, y)
    k = 0
    while True:
        if k >= max_steps:
            raise _too_many(max_steps)
        beta = float(np.max(b + np.abs(y)))
        probe = (t_end, *([beta] * n))
        gamma = float(np.max(np.abs(model.phi(*probe))))
        eta = float(np.max(np.abs(model.dphi(*probe))))
        if not (math.isfinite(gamma) and math.isfinite(eta)):
            raise ComputationError(_("phi (or its derivative) is not finite at the bounding point."))
        denominator = n**2 * beta * alpha**2 + n * alpha * gamma + eta
        h = math.inf if denominator == 0 else math.sqrt(2.0 * delta / denominator) / n**0.25
        step = _choose_step(h, covered, a, hp)
        if step is None:
            res.stopped_by_hp = not _finished(covered, a)
            break

        forcing = model.phi(t, *y[:, 0])
        if forcing.shape != (n,) or not np.all(np.isfinite(forcing)):
            raise ComputationError(_("phi is not finite at a computed point."))
        y_next = y + step * (A @ y) + step * forcing.reshape(-1, 1)
        _check_finite(y_next)

        row = {"ite": k, "hi": step, "ti": t, "Xti": res.norm[-1]}
        for j in range(n):
            row[f"x{j + 1}ti"] = float(y[j, 0])
        res.rows.append(row)
        res.h.append(step)

        y = y_next
        t += step
        covered += step
        _push_state(res, t, y)
        k += 1
    return res
