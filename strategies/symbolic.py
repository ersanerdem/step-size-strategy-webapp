"""A closed-form solution of ``x' = f(t, x)``, ``x(t0) = x0`` with SymPy, for the exact-solution box of a result.

``sympy.dsolve`` can run for minutes or never return, and a thread cannot be stopped, so the work is done in a
separate process that is killed after ``TIMEOUT`` seconds (the clock starts when the process has finished loading,
so a slow start does not use up the time). Every failure (``NotImplementedError``, ``ValueError``, a time-out, ...)
ends in "no closed-form solution": nothing here may raise. A solution is only given when it passes SymPy's
``checkodesol`` *and* agrees with ``scipy.integrate.solve_ivp`` (rtol = 1e-10) at several points of ``[t0, t0 + a]``
and is real and finite there; an implicit solution (not solved for x) is checked with ``checkodesol`` only.

This module does not import Django (the child process loads it too). The result is cached by ``(f, t0, x0, a)``.
"""

from __future__ import annotations

import multiprocessing
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache

import numpy as np  # noqa: E402 - loaded here, so that the child is ready before the clock starts
import sympy as sp
from scipy.integrate import solve_ivp

TIMEOUT = 3.0  # seconds for dsolve and the checks, from the moment the process is ready
START_LIMIT = 60.0  # the process must be ready (modules loaded) within this
INTEGRAL_GRACE = 0.5  # after the solution, how long to wait for the form with the integral left unevaluated
CACHE_SIZE = 256
MAX_PARALLEL = 2  # at most this many solver processes at once; one more request is not attempted

_T = sp.Symbol("t")
_X = sp.Symbol("x")
_FUNC = sp.Function("x")

# The type shown for the equation: the first of these (best known first) that SymPy's classify_ode lists. "1st_exact" is
# last: it holds for most equations, so naming it before the others would hide what the equation is.
_TYPES = (
    ("separable", ("separable",)),
    ("linear", ("1st_linear",)),
    ("bernoulli", ("Bernoulli",)),
    ("homogeneous", ("1st_homogeneous_coeff_best", "1st_homogeneous_coeff_subs_dep_div_indep",
                     "1st_homogeneous_coeff_subs_indep_div_dep")),
    ("riccati", ("Riccati_special_minus2", "1st_rational_riccati")),
    ("almost_linear", ("almost_linear",)),
    ("exact", ("1st_exact",)),
)


@dataclass
class Symbolic:
    """``status``: ``"explicit"`` (x = ...), ``"implicit"`` (an equation in t and x) or ``"none"``.
    ``reason`` (when none): ``"timeout"``, ``"not_found"``, ``"invalid"``, ``"error"`` or ``"busy"``."""

    status: str = "none"
    reason: str = "not_found"
    type_key: str | None = None
    latex: str = ""
    expr: sp.Expr | None = None  # explicit: x(t) as an expression in t
    integral_latex: str | None = None  # the same solution with the integral left unevaluated (for later use)
    seconds: float = 0.0  # the whole call, process start included
    compute_seconds: float = 0.0  # from the process being ready to the solution (what the time limit counts)


def _equation(f_text: str):
    f = sp.nsimplify(sp.sympify(f_text, locals={"t": _T, "x": _X}), rational=True)  # 0.5 -> 1/2: exact algebra
    return sp.Eq(_FUNC(_T).diff(_T), f.subs(_X, _FUNC(_T)))


def _hints(eq) -> tuple:
    try:
        return tuple(sp.classify_ode(eq, _FUNC(_T)))
    except Exception:  # noqa: BLE001 - any failure: no type
        return ()


def _type_of(hints: tuple) -> tuple[str | None, str | None]:
    """``(type key, the hint it came from)`` of the best known type among ``hints``."""
    for key, names in _TYPES:
        for name in names:
            if name in hints:
                return key, name
    return None, None


def normalise(f_text: str) -> str:
    """``f`` in a form that does not depend on spelling (spaces, ``^`` or ``**``, ``0.5`` or ``1/2``, the order of the
    terms), for the cache key. The text itself when SymPy cannot read it."""
    try:
        return str(sp.nsimplify(sp.sympify(f_text.replace("^", "**"), locals={"t": _T, "x": _X}), rational=True))
    except Exception:  # noqa: BLE001
        return f_text


def warm_up(equations=()) -> None:
    """At start-up: load the parts of SymPy a search needs (``dsolve``'s solvers load on first use) and work out the
    type of every given equation (``classify`` is cached). Never raises."""
    try:
        _compute("x", 0.0, 1.0, 1.0)
        for f_text in equations:
            classify(f_text)
    except Exception:  # noqa: BLE001
        pass


@lru_cache(maxsize=64)
def classify(f_text: str) -> str | None:
    """The type key of ``x' = f(t, x)`` (for the ready-made examples, whose solution is written by hand)."""
    try:
        return _type_of(_hints(_equation(f_text)))[0]
    except Exception:  # noqa: BLE001
        return None


def _candidates(eq, t0, x0) -> list:
    """The solutions ``dsolve`` finds, each with its constant fixed by ``x(t0) = x0``."""
    try:
        found = sp.dsolve(eq, _FUNC(_T), ics={_FUNC(t0): x0})
    except Exception:  # noqa: BLE001 - e.g. "Couldn't solve for initial conditions": try with the general solution
        found = []
    found = list(found) if isinstance(found, (list, tuple)) else [found]
    if found:
        return found
    general = sp.dsolve(eq, _FUNC(_T))
    out = []
    for g in (list(general) if isinstance(general, (list, tuple)) else [general]):
        constants = sorted(g.free_symbols - {_T}, key=str)
        if not constants:
            out.append(g)
            continue
        try:
            fixed = sp.solve(g.subs({_T: t0, _FUNC(_T): x0}), constants[0], dict=True)
        except Exception:  # noqa: BLE001
            continue
        out += [g.subs(constants[0], s[constants[0]]) for s in fixed]
    return out


def _valid_explicit(eq, rhs, t0, x0, a) -> bool:
    if not sp.checkodesol(eq, sp.Eq(_FUNC(_T), rhs))[0]:
        return False
    g = sp.lambdify(_T, rhs, modules="numpy")
    f = sp.lambdify((_T, _X), eq.rhs.subs(_FUNC(_T), _X), modules="numpy")
    grid = np.linspace(t0, t0 + a, 7)
    try:
        with np.errstate(all="ignore"):
            values = np.asarray([complex(g(float(v))) for v in grid])
    except (ArithmeticError, ValueError, TypeError):  # division by zero, a power of zero ...: not defined on the interval
        return False
    if not np.all(np.isfinite(values)) or np.max(np.abs(values.imag)) > 1e-9 * (1 + np.max(np.abs(values.real))):
        return False
    values = values.real
    if abs(values[0] - float(x0)) > 1e-8 * (1 + abs(float(x0))):
        return False
    ref = solve_ivp(lambda t, y: [float(f(t, y[0]))], (t0, t0 + a), [float(x0)], t_eval=grid, rtol=1e-10, atol=1e-12,
                    method="DOP853")
    if not ref.success or ref.y.shape[1] != len(grid):
        return False
    return bool(np.allclose(values, ref.y[0], rtol=1e-6, atol=1e-8))


def _implicit_ok(eq, cand, t0, x0) -> bool:
    """An implicit solution ``F(t, x) = 0``: ``checkodesol``; where SymPy cannot decide that (it raises on logarithms of
    arctangents ...), the identity ``F_t + F_x f = 0`` at several points near ``(t0, x0)``."""
    try:
        if sp.checkodesol(eq, cand)[0]:
            return True
    except Exception:  # noqa: BLE001
        pass
    F = (cand.lhs - cand.rhs).subs(_FUNC(_T), _X)
    f = eq.rhs.subs(_FUNC(_T), _X)
    drift = sp.diff(F, _T) + sp.diff(F, _X) * f
    g = sp.lambdify((_T, _X), drift, modules="numpy")
    scale = sp.lambdify((_T, _X), abs(sp.diff(F, _T)) + abs(sp.diff(F, _X) * f), modules="numpy")
    rng = np.random.default_rng(1)
    good = 0
    with np.errstate(all="ignore"):
        for _ in range(8):
            point = (float(t0) + 0.2 * rng.uniform(0.2, 1), float(x0) + 0.2 * rng.uniform(0.2, 1))
            try:
                value, size = complex(g(*point)), complex(scale(*point))
            except Exception:  # noqa: BLE001
                continue
            if not (np.isfinite(value) and np.isfinite(size)):
                continue
            if abs(value) > 1e-8 * (1 + abs(size)):
                return False
            good += 1
    return good >= 3


def _compute(f_text: str, t0: float, x0: float, a: float) -> Symbolic:
    eq = _equation(f_text)
    hints = _hints(eq)
    type_key, hint = _type_of(hints)
    t0r, x0r = sp.nsimplify(t0, rational=True), sp.nsimplify(x0, rational=True)
    candidates = _candidates(eq, t0r, x0r)
    result = Symbolic(type_key=type_key, reason="not_found")
    implicit = None
    for cand in candidates:
        if cand.lhs == _FUNC(_T) and not cand.rhs.has(_FUNC):
            if _valid_explicit(eq, cand.rhs, t0, x0, a):
                result.status, result.reason, result.expr = "explicit", "", cand.rhs
                result.latex = sp.latex(cand)
                break
            result.reason = "invalid"
        elif implicit is None:
            if _implicit_ok(eq, cand, t0, x0):
                implicit = cand
    if result.status != "explicit" and implicit is not None:
        result.status, result.reason, result.latex = "implicit", "", sp.latex(implicit)
    result._hint = hint if hint and hint + "_Integral" in hints else (hints[0] if hints else None)  # noqa: SLF001
    return result


def _integral(f_text: str, hint) -> str | None:
    if not hint:
        return None
    try:
        eq = _equation(f_text)
        name = hint if hint.endswith("_Integral") else hint + "_Integral"
        return sp.latex(sp.dsolve(eq, _FUNC(_T), hint=name))
    except Exception:  # noqa: BLE001
        return None


def _worker(conn, f_text, t0, x0, a):  # runs in the child process
    try:
        conn.send(("ready", None))
        try:
            result = _compute(f_text, t0, x0, a)
        except Exception:  # noqa: BLE001 - NotImplementedError, ValueError, TypeError ... of SymPy: not found
            result = Symbolic(reason="not_found")
        hint = getattr(result, "_hint", None)
        conn.send(("result", (result.status, result.reason, result.type_key, result.latex,
                              str(result.expr) if result.expr is not None else None)))
        conn.send(("integral", _integral(f_text, hint)))
    except Exception:  # noqa: BLE001 - the parent sees the pipe close
        pass
    finally:
        conn.close()


_cache: OrderedDict = OrderedDict()
_lock = threading.Lock()
_slots = threading.BoundedSemaphore(MAX_PARALLEL)


def _context():
    # fork where there is one (fast, and the web server's own executable is not started again); spawn on Windows
    return multiprocessing.get_context("fork" if hasattr(os, "fork") else "spawn")


def _run_process(f_text: str, t0: float, x0: float, a: float, timeout: float) -> Symbolic:
    ctx = _context()
    receive, send = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_worker, args=(send, f_text, t0, x0, a), daemon=True)
    started = time.monotonic()
    result, integral = Symbolic(reason="timeout"), None
    try:
        process.start()
        send.close()
        if not receive.poll(START_LIMIT) or receive.recv()[0] != "ready":
            return Symbolic(reason="error")
        ready_at = time.monotonic()
        deadline = ready_at + timeout
        got = False
        while True:
            wait = deadline - time.monotonic()
            if wait <= 0 or not receive.poll(wait):
                break
            kind, payload = receive.recv()
            if kind == "result":
                status, reason, type_key, latex, expr = payload
                result = Symbolic(status, reason, type_key, latex, sp.sympify(expr, locals={"t": _T}) if expr else None)
                result.compute_seconds = time.monotonic() - ready_at
                got = True
                deadline = min(deadline, time.monotonic() + INTEGRAL_GRACE)
            elif kind == "integral":
                integral = payload
                break
        if not got:
            result = Symbolic(reason="timeout")
        result.integral_latex = integral
    except (EOFError, OSError):
        result = Symbolic(reason="error")
    finally:
        if process.is_alive():
            process.kill()
        process.join(2)
        receive.close()
    result.seconds = time.monotonic() - started
    return result


def solve(f_text: str, t0: float, x0: float, a: float, *, timeout: float | None = None) -> Symbolic:
    """The closed-form solution of ``x' = f(t, x)`` (``f_text``: SymPy text in t and x), ``x(t0) = x0``, checked on
    ``[t0, t0 + a]``. Never raises."""
    key = (normalise(f_text), float(t0), float(x0), float(a))  # "not found" and "timeout" are cached too
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    if not _slots.acquire(timeout=1.0):
        return Symbolic(reason="busy")
    try:
        result = _run_process(f_text, float(t0), float(x0), float(a), TIMEOUT if timeout is None else timeout)
    except Exception:  # noqa: BLE001 - no process could be started
        return Symbolic(reason="error")
    finally:
        _slots.release()
    if result.reason not in ("busy", "error"):
        with _lock:
            _cache[key] = result
            while len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
    return result
