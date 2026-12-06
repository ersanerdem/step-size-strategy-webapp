"""Glue between validated form data, the numerical core and the JSON sent to the page."""

from __future__ import annotations

import math
import time

import numpy as np
import stepsize_strategies as sss
import sympy as sp
from scipy.linalg import expm
from django.conf import settings
from django.utils.formats import get_format, number_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from . import active_terms, charts, numerics, palette, symbolic
from .catalog import Problem
from .forms import DEFAULT_METHODS, MAX_USER_STEPS
from .safeexpr import parse_function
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
    return ScalarResult(rows=rows, t=t, x=x, h=h, bound=bound, stopped_by_hp=sol.stopped_by_h_min, solution=sol)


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
                        stopped_by_hp=sol.stopped_by_h_min, solution=sol)


def solve(problem: Problem, data: dict, *, legacy: bool, max_steps: int) -> ScalarResult | SystemResult:
    """Run the strategy selected by ``problem`` (from the stepsize-strategies package) with
    already validated ``data``."""
    try:
        sol = _call_package(problem, data, legacy=legacy, max_steps=max_steps)
    except sss.ComputationError as exc:
        raise _site_error(exc, max_steps) from exc
    result = _scalar_result(sol) if problem.family == "scalar" else _system_result(sol)
    result.limits = active_terms.active_keys(problem, data, result)
    for row, key in zip(result.rows, result.limits):
        row["lim"] = active_terms.LABELS[key]  # the "active term" column (#9)
    return result


# --------------------------------------------------------------------------- Python code

_PACKAGE_FUNCTIONS = {"picard": "picard", "error": "error_analysis", "pi": "picard_error", "taylor": "taylor"}


def _typed(data: dict, key: str) -> str:
    """The expression as it was typed (``0.3*(20 - x)``), for the Python code; the parsed one when there is none or
    when the typed text is not Python's (a decimal comma)."""
    text = data.get(f"{key}_text") or ""
    return text if text and "," not in text else str(data[key])


def _py_number(value: float) -> str:
    """The shortest text that Python reads back as exactly ``value``."""
    value = float(value)
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def python_code(problem: Problem, data: dict, *, legacy: bool, compare: bool = False) -> str:
    """Python code that solves the same problem with the stepsize-strategies package and gives
    exactly the numbers shown on the page. ``compare`` adds the fixed-step comparison of the page
    after the code of the strategy, which stays word for word the same."""
    lines = ["# pip install stepsize-strategies", "import stepsize_strategies as sss", ""]
    params = [("a", data["a"]), ("b", data["b"])]
    if problem.family != "scalar" or problem.method in ("error", "taylor"):
        params.append(("delta", data["d"]))
    params += [("t0", data["t0"]), ("h_min", data["hp"])]
    if problem.family == "scalar":
        args = [f'"{_typed(data, "f")}"', f"x0={_py_number(data['x0'])}"]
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
            lines += [f'    "{_typed(data, f"fi{i}")}",' for i in range(n)]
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
    if compare and supports_comparison(problem) and any(selected_methods(data)[k] for k in ("m_g", "m_s", "m_u")):
        lines += ["", *_fixed_step_code(problem, data)]
    return "\n".join(lines) + "\n"


def selected_methods(data: dict) -> dict[str, bool]:
    """Which methods of the comparison are chosen (``m_g``: fixed step with the same guarantee, ``m_s``: same
    number of steps, ``m_u``: the user's own h, ``m_r``: RK45, ``m_d``: DOP853). A choice that was never made
    (data without the keys) is the default; the user's step counts only when one was entered."""
    chosen = {name: bool(data.get(name, on)) for name, on in DEFAULT_METHODS.items()}
    chosen["m_u"] = bool(data.get("m_u", False)) and bool(data.get("hu"))
    return chosen


def _fixed_step_code(problem: Problem, data: dict) -> list[str]:
    """The lines that run the chosen fixed-step methods of the comparison table with the package."""
    chosen = selected_methods(data)
    t0 = _py_number(data["t0"])
    if problem.family == "scalar":
        head = f'"{_typed(data, "f")}", x0={_py_number(data["x0"])}'
        if problem.method == "taylor":
            call = f"sss.baselines.taylor({head}, order={data['k']}, "
        else:
            call = f"sss.baselines.euler({head}, "
    else:
        call = "sss.baselines.euler(" + ("A=A, phi=phi, x0=x0, " if problem.family == "nonlinear" else "A=A, x0=x0, ")
    tail = f"a=span, t0={t0}"  # no max_steps: the site's own limits are not part of the code you copy
    lines = [
        "# Fixed-step comparison: the same method with one constant step (needs stepsize-strategies 0.2.1 or newer)",
        f"span = sol.t[-1] - {t0}",
    ]
    names, labels = ["sol.steps"], ["strategy"]
    if chosen["m_g"]:
        lines += [
            "h_safe = sss.baselines.guaranteed_fixed_step(sol)  # smallest step of the strategy, last step left out",
            f"same_guarantee = {call}{tail}, h=h_safe)",
        ]
        names.append("same_guarantee.steps")
        labels.append("same guarantee")
    if chosen["m_s"]:
        lines.append(f"same_steps = {call}{tail}, h=span / sol.steps)")
        names.append("same_steps.steps")
        labels.append("same number of steps")
    if chosen["m_u"]:
        lines += [
            f"h_user = {_py_number(data['hu'])}  # your own fixed step",
            f"your_step = {call}a=span, t0={t0}, h=h_user)",
        ]
        names.append("your_step.steps")
        labels.append("your step")
    return lines + [f"print({', '.join(names)})  # steps: {', '.join(labels)}"]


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


def _unit_suffix(example: dict | None, index: int) -> str:
    """`` s`` for the unit of variable ``index`` of a ready-made example (empty when it has none)."""
    if not example:
        return ""
    try:
        unit = example["variables"][index]["unit"]
    except (KeyError, IndexError):
        return ""
    return "" if unit in (str(_("none")), str(_("time unit")), str(_("units")), "") else f" {unit}"


def _x_unit(problem: Problem, example: dict | None) -> str:
    """The unit of the unknown: of ``x`` for one equation, the one the components share for a system (else empty)."""
    if not example:
        return ""
    if problem.family == "scalar":
        return _unit_suffix(example, 1).strip()
    units = {_unit_suffix(example, i).strip() for i in range(1, len(example["variables"]))}
    return units.pop() if len(units) == 1 else ""


def _with_unit(text: str, unit: str) -> str:
    return f"{text} {unit}" if unit else text


def with_units(charts: list[dict], problem: Problem, example: dict | None) -> list[dict]:
    """The axis titles of a ready-made example with their units: ``t (min)``, ``x: temperature (°C)``."""
    if not example:
        return charts
    tu, xu = _unit_suffix(example, 0).strip(), _x_unit(problem, example)
    meaning = example["variables"][1]["meaning"] if problem.family == "scalar" and len(example["variables"]) > 1 else ""
    for chart in charts:
        x, y = chart.get("xaxis"), chart.get("yaxis")
        if x and x.get("title") in ("t", "tᵢ") and tu:
            x["title"] = f"{x['title']} ({tu})"
        if not y:
            continue
        title = y.get("title")
        if title == "x(t)" and xu:
            y["title"] = f"x: {meaning} ({xu})" if meaning else f"x ({xu})"
        elif title == "hᵢ" and tu:
            y["title"] = f"hᵢ ({tu})"
        elif title in ("Bᵢ", "|xᵢ − x(tᵢ)|") and xu:
            y["title"] = f"{title} ({xu})"
    return charts


_SUPERSCRIPT = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def param_table(problem: Problem, data: dict, example: dict | None) -> list[dict]:
    """The parameters of the printed report: ``symbol`` and ``value`` (LaTeX), ``meaning`` (in general) and
    ``model`` (in the model of the ready-made example; empty for the user's own problem)."""
    mine = (example or {}).get("param_meaning", {})
    time_unit = _unit_suffix(example, 0)
    tu, xu = _tex_unit(example, 0), _latex_unit(_x_unit(problem, example))
    rows = [
        ("t_{0}", _tex(data["t0"]) + tu, _("Initial time, at which the state is known."),
         _("The observation starts at t = %(t0)s%(unit)s.") % {"t0": _fmt(data["t0"]), "unit": time_unit} if example else ""),
        ("a", _tex(data["a"]) + tu, _("Length of the interval: the solution is sought on [t₀, t₀ + a]."), mine.get("a", "")),
        ("b", _tex(data["b"]) + xu,
         _("Half-height of the search rectangle R_i = {|t − t_i| ≤ a, |x − x_i| ≤ b} around the current point (t_i, x_i); "
           "the derivative bounds M are taken in R_i.")
         if problem.family == "scalar" else
         _("Radius of the search region around the current state X_i; the bounds on X, φ and dφ/dt are taken in it."),
         mine.get("b", "") % {"b": _fmt(data["b"])} if mine.get("b") else ""),
        ("h^{*}", _tex(data["hp"]) + tu, _("Smallest admissible step; the integration stops if the step falls below it."),
         _("If the step would fall below %(hp)s%(unit)s, the run stops there.") % {"hp": _fmt(data["hp"]), "unit": time_unit}
         if example else ""),
    ]
    if problem.family != "scalar" or problem.method in ("error", "taylor"):
        rows.append((r"\delta_{L}", _tex(data["d"]) + xu, _("Local error allowed in one step."), mine.get("d", "")))
    if problem.method == "taylor":
        rows.append(("k", str(data["k"]), _("Order of the Taylor method."),
                     _("Taylor method of order %(k)d; the local error is O(h%(p)s).") % {"k": data["k"], "p": str(data["k"] + 1).translate(_SUPERSCRIPT)}
                     if example else ""))
    return [{"symbol": symbol, "value": value, "meaning": str(meaning), "model": str(model)}
            for symbol, value, meaning, model in rows]


def model_box(example: dict) -> dict:
    """The "Model" section of the report: the story, the variables with their units and the initial condition."""
    return {"title": example["title"], "story": example["story"], "variables": example["variables"],
            "ic_meaning": example["ic_meaning"]}


def interpretation(problem: Problem, example: dict, result) -> str:
    """One sentence that says what the result means in the language of the model."""
    variables = example["variables"]
    t_end = result.t[-1]
    if problem.family == "scalar":
        finals = [result.x[-1]]
    else:
        finals = [c[-1] for c in result.comps]
    if problem.family == "scalar":
        variables = variables[:2]  # t and x; the others are constants of the model (RC, 0.3, ...)
    use_variables = len(variables) - 1 == len(finals)
    names = [v["meaning"] for v in variables[1:]] if use_variables else example.get("components") or [f"x{i + 1}" for i in range(len(finals))]
    parts = []
    for i, (name, value) in enumerate(zip(names, finals)):
        unit = _unit_suffix(example, i + 1) if use_variables else ""
        parts.append(f"{name} {_fmt(value)}{unit}")
    steps = len(result.h)
    values = {"t": _fmt(t_end), "tunit": _unit_suffix(example, 0), "values": "; ".join(parts), "steps": steps}
    return (ngettext("At t = %(t)s%(tunit)s: %(values)s. The strategy used %(steps)d step.",
                     "At t = %(t)s%(tunit)s: %(values)s. The strategy used %(steps)d steps.", steps) % values)


def _latex_unit(unit: str) -> str:
    """``unit`` as LaTeX text after a number (a space and the unit in text; empty if there is none)."""
    return rf"\ \text{{{unit}}}" if unit else ""


def _tex_unit(example: dict | None, index: int) -> str:
    """The unit of variable ``index`` of a ready-made example as LaTeX text (empty if none)."""
    return _latex_unit(_unit_suffix(example, index).strip())


def first_step_box(problem: Problem, data: dict, result, example: dict | None = None) -> dict:
    """The "First step" box (#9): every candidate term of the step formula with the numbers of this run, the active
    one marked, and the bounds ``M`` with the region they are taken in. ``lines``: LaTeX displays; ``terms``: the
    candidates as ``{key, value, active}`` (the active one equals ``h₀``, which comes from the solution itself)."""
    found = active_terms.step_terms(problem, data, result, 0)
    terms, info, active = found["terms"], found["info"], found["active"]
    h0 = result.h[0]
    tu = _tex_unit(example, 0)
    mark = rf"\quad\leftarrow\ \text{{{_('active')}}}"
    d = _tex(data["d"]) if "d" in data else ""

    def show(key: str, formula: str) -> str:
        """The active term is boxed and flagged."""
        return rf"\boxed{{{formula}}}{mark}" if key == active else formula

    lines: list[str] = []
    order: list[str] = []
    if problem.family == "scalar":
        method = problem.method
        lines.append(r"R_{0} = \{(t, x) : |t - t_{0}| \le a,\ |x - x_{0}| \le b\}")
        if method in ("picard", "pi", "taylor"):
            rate = (f"{_unit_suffix(example, 1).strip()}/{_unit_suffix(example, 0).strip()}"
                    if _unit_suffix(example, 0) and _unit_suffix(example, 1) else "")
            lines.append(rf"M_{{1}} = \max_{{R_{{0}}}} |f| = {_tex(info['M1'])}" + (rf"\ 	ext{{{rate}}}" if rate else ""))
        if method == "error":
            lines.append(rf"M_{{2}} = \max_{{R_{{0}}}} |f_{{t}} + f_{{x}} f| = {_tex(info['M2'])}")
        if method == "taylor":
            lines.append(rf"M_{{k+1}} = \max_{{R_{{0}}}} |x^{{(k+1)}}| = {_tex(info['Mk1'])}\quad (k = {info['k']})")
        if "a" in terms:
            lines.append(show("a", rf"a = {_tex(terms['a'])}{tu}"))
            order.append("a")
        if "b" in terms:
            radius = _tex(info.get("radius", data["b"]))
            lines.append(show("b", rf"\frac{{b}}{{M_{{1}}}} = \frac{{{radius}}}{{{_tex(info['M1'])}}} = {_tex(terms['b'])}{tu}"))
            order.append("b")
        if "delta" in terms:
            if method == "error":
                lines.append(show("delta", rf"\sqrt{{\frac{{2\delta_{{L}}}}{{M_{{2}}}}}} = "
                                           rf"\sqrt{{\frac{{2\cdot {d}}}{{{_tex(info['M2'])}}}}} = {_tex(terms['delta'])}{tu}"))
            else:
                k = info["k"]
                lines.append(show("delta", rf"\left(\frac{{(k+1)!\,\delta_{{L}}}}{{M_{{k+1}}}}\right)^{{1/(k+1)}} = "
                                           rf"\left(\frac{{{math.factorial(k + 1)}\cdot {d}}}{{{_tex(info['Mk1'])}}}\right)^{{1/{k + 1}}}"
                                           rf" = {_tex(terms['delta'])}{tu}"))
            order.append("delta")
    else:
        n = info["n"]
        lines.append(rf"\alpha = \max_{{j,k}} |a_{{jk}}| = {_tex(info['alpha'])},\quad "
                     rf"\beta = \max_{{j}} \left(b + |x_{{j}}(t_{{0}})|\right) = {_tex(info['beta'])}")
        if problem.family == "linear":
            formula = rf"\frac{{1}}{{\alpha N^{{5/4}}}}\sqrt{{\frac{{2\delta_{{L}}}}{{\beta}}}} = {_tex(terms['delta'])}{tu}"
        else:
            lines.append(rf"\gamma = {_tex(info['gamma'])},\quad \eta = {_tex(info['eta'])},\quad "
                         rf"N^{{2}}\beta\alpha^{{2}} + N\alpha\gamma + \eta = {_tex(info['denominator'])}\quad (N = {n})")
            formula = (rf"\frac{{1}}{{N^{{1/4}}}}\sqrt{{\frac{{2\delta_{{L}}}}{{N^{{2}}\beta\alpha^{{2}} + N\alpha\gamma + \eta}}}}"
                       rf" = {_tex(terms['delta'])}{tu}")
        lines.append(show("delta", formula))
        order.append("delta")
    if "T" in terms:
        lines.append(show("T", rf"T - t_{{0}} = {_tex(terms['T'])}{tu}"))
        order.append("T")
    names = {"a": "a", "b": r"\frac{b}{M_{1}}", "delta": r"h_{\delta}", "T": r"T - t_{0}"}
    if len(order) > 1:
        lines.append(r"h_{0} = \min\left\{" + ",\ ".join(names[k] for k in order) + r"\right\}" + rf" = {_tex(h0)}{tu}")
    else:
        lines.append(rf"h_{{0}} = {_tex(h0)}{tu}")
    return {"title": _("First step"), "lines": lines, "active": active,
            "terms": [{"key": k, "value": terms[k], "active": k == active} for k in order], "h0": h0}


def report_data(problem: Problem, data: dict, example: dict | None = None, result=None) -> dict:
    """The problem with the entered values (LaTeX) and the parameters, for the printed report. The problem comes in
    two lines: the equation (``problem``) and its conditions (``conditions``: the initial value and the interval),
    so that no line is wider than a phone's screen when the equation itself is short."""
    t0, t_end = _tex(data["t0"]), _tex(data["t0"] + data["a"])
    interval = rf"t \in [{t0},\, {t_end}]"
    if problem.family == "scalar":
        latex = rf"x'(t) = {sp.latex(data['f'])}"
        if example and example.get("model_equation"):  # the model's own form, and under it the same with the numbers
            latex = (r"\begin{aligned}" + example["model_equation"] + r" \\ &= " + sp.latex(data["f"]) + r"\end{aligned}")
        conditions = rf"x({t0}) = {_tex(data['x0'])},\quad {interval}"
    else:
        n = problem.n
        A = _pmatrix([[_tex(data[f"a{i}{j}"]) for j in range(1, n + 1)] for i in range(1, n + 1)])
        X0 = _pmatrix([[_tex(data[f"x{i}1"])] for i in range(1, n + 1)])
        names = _pmatrix([[name] for name in numerics.STATE_SYMBOL_NAMES[:n]])
        if problem.family == "linear":
            latex = rf"X' = A\,X,\quad A = {A},\quad X = {names}"
        else:
            phi = _pmatrix([[sp.latex(data[f"fi{i}"])] for i in range(n)])
            latex = rf"X' = A\,X + \varphi(t, X),\quad A = {A},\quad \varphi = {phi},\quad X = {names}"
        conditions = rf"X({t0}) = {X0},\quad {interval}"
    tu, xu = _tex_unit(example, 0), _latex_unit(_x_unit(problem, example))
    params = [["a", _tex(data["a"]) + tu], ["b", _tex(data["b"]) + xu], ["h^{*}", _tex(data["hp"]) + tu]]
    if problem.family != "scalar" or problem.method in ("error", "taylor"):
        params.append([r"\delta_{L}", _tex(data["d"]) + xu])
    if problem.method == "taylor":
        params.append(["k", str(data["k"])])
    report = {"problem": latex, "conditions": conditions, "params": params,
              "param_table": param_table(problem, data, example)}
    if example:
        report["model"] = model_box(example)
        if result is not None and result.rows:
            report["interpretation"] = interpretation(problem, example, result)
    if result is not None and result.rows:
        report["first_step"] = first_step_box(problem, data, result, example)
    return report


def summary(problem: Problem, result, data: dict, elapsed: float, example: dict | None = None) -> list[dict]:
    """Key figures shown above the charts; for a ready-made example in its own language: the units, and
    ``Final temperature`` instead of ``Final value x``."""
    tu, xu = _unit_suffix(example, 0).strip(), _x_unit(problem, example)
    t_end_target = data["t0"] + data["a"]
    items = [
        {"label": _("Steps"), "value": str(len(result.h))},
        {"label": _("Reached t"), "value": _with_unit(f"{_fmt(result.t[-1])} / {_fmt(t_end_target)}", tu)},
    ]
    if result.h:
        items += [
            {"label": _("Smallest step"), "value": _with_unit(_fmt(min(result.h)), tu)},
            {"label": _("Largest step"), "value": _with_unit(_fmt(max(result.h)), tu)},
        ]
    if problem.family == "scalar":
        label = (example or {}).get("final_label") or _("Final value x")
        items.append({"label": label, "value": _with_unit(_fmt(result.x[-1]), xu)})
        if result.bound:
            items.append({"label": _("Largest local error bound"), "value": _with_unit(_fmt(max(result.bound)), xu)})
    else:
        final = ", ".join(_fmt(c[-1]) for c in result.comps)
        items.append({"label": _("Final value X"), "value": _with_unit(f"({final})", xu)})
        if result.local_error:
            items.append({"label": _("Largest local error"), "value": _with_unit(_fmt(max(result.local_error)), xu)})
    items.append({"label": _("Computation time"), "value": f"{elapsed * 1000:.0f} ms"})
    return items


def table_rows(problem: Problem, result) -> list[dict]:
    """The rows of the table, CSV and Excel file: the N steps and the end point ``i = N`` (``t_N = T``, ``x_N``),
    N + 1 points in all. The end point has no step (``hi`` is ``None``: "—" on the page, empty in the CSV) and no
    bound or local error; those cells stay ``None``."""
    rows = list(result.rows)
    n = len(rows)
    if not n or len(result.t) <= n:
        return rows
    last = {"ite": n, "hi": None, "ti": result.t[n]}
    if problem.family == "scalar":
        last["xi"] = result.x[n]
    else:
        if len(result.norm) > n:
            last["Xti"] = result.norm[n]
        for j, comp in enumerate(result.comps):
            last[f"x{j + 1}ti"] = comp[n]
    return rows + [last]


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


def exact_table_columns(problem: Problem, rows: list[dict], exact_fn) -> tuple[list[dict], list[list[float]]]:
    """The extra columns of the table of steps when the problem has an exact solution: ``x(t_i)`` (one per component
    for a system) and the global error ``|x_i - x(t_i)|`` (``‖·‖∞`` for a system). Computed from the very rows the
    table and the CSV hold. ``([], [])`` when there is no exact solution."""
    if exact_fn is None or not rows:
        return [], []
    n = 1 if problem.family == "scalar" else problem.n
    keys = ["xi"] if n == 1 else [f"x{j}ti" for j in range(1, n + 1)]
    reference = np.asarray(exact_fn(np.asarray([row["ti"] for row in rows], dtype=float)), dtype=float)  # (n, rows)
    state = np.asarray([[row[key] for row in rows] for key in keys], dtype=float)
    error = np.max(np.abs(state - reference), axis=0)
    if n == 1:
        columns = [{"key": "xex", "plain": "x(t_i)", "latex": "x(t_{i})", "note": ""},
                   {"key": "gerr", "plain": "|x_i-x(t_i)|", "latex": r"|x_{i}-x(t_{i})|", "note": "", "sci": True}]
    else:
        columns = [{"key": f"x{j}ex", "plain": f"x{j}_exact(t_i)", "latex": rf"x_{{{j}}}^{{\mathrm{{ex}}}}(t_{{i}})",
                    "note": ""} for j in range(1, n + 1)]
        columns.append({"key": "gerr", "plain": "||X_i-X(t_i)||_inf", "latex": r"\|X_{i}-X(t_{i})\|_{\infty}",
                        "note": "", "sci": True})
    values = [[float(reference[j][i]) for j in range(n)] + [float(error[i])] for i in range(len(rows))]
    return columns, values


def xlsx_columns(problem: Problem, meanings: list[str] | None = None) -> list[tuple[str, str, str]]:
    return [(c["key"], c["plain"], c["latex"]) for c in table_columns(problem, meanings)]


def xlsx_table(problem: Problem, result, meanings: list[str] | None = None) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """``(rows, columns)`` of the Excel file: the table of steps and, when the problem has an exact solution,
    the columns ``y_exact`` (``y_exact_1 …`` for a system: one per component) and ``global_error`` (‖·‖∞ for a
    system) of every row, at the row's ``tᵢ``."""
    columns = xlsx_columns(problem, meanings)
    fn = getattr(result, "exact_fn", None)
    table = table_rows(problem, result)
    if fn is None or not table:
        return table, columns
    t = result.t[:len(table)]  # row i holds t_i and x_i; the last row is the end point t_N = T
    reference = np.asarray(fn(np.asarray(t, dtype=float)), dtype=float)  # (n, rows)
    if problem.family == "scalar":
        state = np.asarray([result.x[:len(t)]], dtype=float)
    else:
        state = np.asarray([c[:len(t)] for c in result.comps], dtype=float)
    error = np.max(np.abs(state - reference), axis=0)
    names = ["y_exact"] if len(reference) == 1 else [f"y_exact_{j + 1}" for j in range(len(reference))]
    rows = [{**row, **{name: float(reference[j][i]) for j, name in enumerate(names)}, "global_error": float(error[i])}
            for i, row in enumerate(table)]
    return rows, columns + [(name, name, name) for name in names] + [("global_error", "global_error", "global_error")]


def _stop_notice(problem: Problem, result) -> str | None:
    """Why the integration ended early (or that no step was taken); ``None`` when it reached the end."""
    if result.stopped_by_hp:
        notice = _("The integration stopped because the step size became smaller than h*.")
        if problem.method == "pi":
            notice += " " + _("In this strategy the search radius shrinks like h², so the step size can collapse "
                              "quadratically. A larger b lets the integration go further.")
        return notice
    if not result.rows:
        return _("No step was taken.")
    return None


def result_payload(problem: Problem, result, data: dict, elapsed: float, meanings: list[str] | None = None,
                   exact: tuple | None = None, exact_fn=None, example: dict | None = None) -> dict:
    """Everything the page needs to show a result, as JSON-ready data."""
    keys = [key for key, _plain, _latex in problem.columns]
    delta = data.get("d")
    if problem.family == "scalar":
        gerr = step_global_errors(exact_fn, result.t, [result.x])
        chart_list = charts.scalar_charts(result, exact, gerr, delta, name=_method_name(problem, data, in_sentence=True),
                                          limits=getattr(result, "limits", None))
    else:
        gerr = step_global_errors(exact_fn, result.t, result.comps)
        chart_list = charts.system_charts(result, with_local_error=problem.family == "linear", meanings=meanings,
                                          exact=exact, global_error=gerr, delta=delta, limits=getattr(result, "limits", None))
    chart_list = with_units(chart_list, problem, example)
    notice = _stop_notice(problem, result)
    table = table_rows(problem, result)
    extra_columns, extra_values = exact_table_columns(problem, table, exact_fn)
    return {
        "ok": True,
        "notice": notice,
        "summary": summary(problem, result, data, elapsed, example),
        "columns": table_columns(problem, meanings) + extra_columns,
        "rows": [[row.get(key) for key in keys] + extra_values[i] if extra_values else [row.get(key) for key in keys]
                 for i, row in enumerate(table)],
        "charts": chart_list,
    }


# --------------------------------------------------------------------------- exact solution (ready-made examples)

EXACT_POINTS = 400  # the exact curve is drawn on a grid of this many points


def exact_function(problem: Problem, data: dict, spec):
    """The closed-form solution of a ready-made example as ``F(t)``: times ``(N,)`` -> states ``(n, N)``; ``None``
    when the example has none (``spec`` empty) or the problem is the user's own. ``spec``: an expression in t for a
    scalar example (parsed with the site's own parser), ``"expm"`` for a linear system: X(t) = e^{A (t - t0)} X(t0)."""
    if spec is None or spec == "":
        return None
    if problem.family == "scalar":
        expr = spec if isinstance(spec, sp.Basic) else parse_function(spec, {"t": _T})
        g = sp.lambdify(_T, expr, modules="numpy")
        return lambda t: np.broadcast_to(np.asarray(g(np.asarray(t, dtype=float)), dtype=float), np.shape(t))[None, :]
    if problem.family == "linear" and spec == "expm":
        n = problem.n
        A = np.array([[data[f"a{i}{j}"] for j in range(1, n + 1)] for i in range(1, n + 1)], dtype=float)
        x0 = np.array([data[f"x{i}1"] for i in range(1, n + 1)], dtype=float)
        t0 = data["t0"]
        return lambda t: np.stack([expm(A * (float(v) - t0)) @ x0 for v in np.atleast_1d(t)], axis=1)
    return None


_TYPE_NAMES = {  # the type of an equation, as named in the box of the exact solution
    "separable": lambda: _("Separable"),
    "linear": lambda: _("First-order linear"),
    "bernoulli": lambda: _("Bernoulli"),
    "homogeneous": lambda: _("Homogeneous"),
    "riccati": lambda: _("Riccati"),
    "almost_linear": lambda: _("Almost linear"),
    "exact": lambda: _("Exact differential"),
}


def _type_name(key: str | None) -> str | None:
    return _TYPE_NAMES[key]() if key in _TYPE_NAMES else None


def _solution_box(type_key: str | None, latex: str, *, implicit: bool = False) -> dict:
    return {"title": _("Exact solution"), "type": _type_name(type_key), "latex": latex,
            "label": _("Closed-form (implicit) solution") if implicit else None, "message": None}


def exact_for(problem: Problem, data: dict, spec) -> tuple[object, dict | None, symbolic.Symbolic | None]:
    """``(F, box, symbolic result)`` of the exact solution of a result. ``F``: as in ``exact_function`` (``None``
    when there is none to draw); ``box``: what the page shows in the exact-solution box (``None``: no box).

    A ready-made example that came unchanged has its solution written by hand (``spec``); that comes first. Any
    other scalar equation is tried with SymPy (``symbolic.solve``: a separate process with a time limit). Systems
    have no symbolic attempt: a linear example has ``expm``, the others nothing."""
    if problem.family != "scalar":
        return exact_function(problem, data, spec), None, None
    f_text = str(data["f"])
    if spec:
        expr = parse_function(spec, {"t": _T})
        latex = sp.latex(sp.Eq(sp.Function("x")(_T), expr))
        return exact_function(problem, data, expr), _solution_box(symbolic.classify(f_text), latex), None
    if not getattr(settings, "STEPSIZE_SYMBOLIC", True):
        return None, None, None
    found = symbolic.solve(f_text, data["t0"], data["x0"], data["a"])
    if found.status == "explicit":
        return (exact_function(problem, data, found.expr), _solution_box(found.type_key, found.latex), found)
    if found.status == "implicit":
        return None, _solution_box(found.type_key, found.latex, implicit=True), found
    if found.reason == "busy":
        return None, None, found
    box = {"title": _("Exact solution"), "type": None, "latex": None, "label": None,
           "message": _("No closed-form solution was found. Most real problems are like this, which is why numerical "
                        "methods and a reliable step choice are needed.")}
    return None, box, found


def exact_curve(fn, t0: float, t_end: float) -> tuple[list[float], list[list[float]]] | None:
    """``(t, comps)`` of the exact solution on ``[t0, t_end]``, for the charts."""
    if fn is None or not t_end > t0:
        return None
    grid = np.linspace(t0, t_end, EXACT_POINTS)
    values = fn(grid)
    return grid.tolist(), [[float(v) for v in row] for row in values]


def global_errors(fn, t, comps) -> list[float] | None:
    """``|x(tᵢ) - x_exact(tᵢ)|`` at the points ``t`` (the maximum norm ‖·‖∞ over the components for a system);
    ``comps``: one list of values per component. ``None`` when there is no exact solution."""
    if fn is None or len(t) == 0:
        return None
    reference = np.asarray(fn(np.asarray(t, dtype=float)), dtype=float)
    return [float(v) for v in np.max(np.abs(np.asarray(comps, dtype=float) - reference), axis=0)]


def step_global_errors(fn, t, comps) -> list[float] | None:
    """The global error after every step: at ``t₁ … tₙ``, so one value per step (the error at ``t₀`` is 0 and not
    a result of a step). ``t``, ``comps``: the whole run, ``t₀`` included."""
    return global_errors(fn, t[1:], [list(c)[1:] for c in comps])


def _final_error(fn, t_end: float, state) -> float:
    """``|x(T) - x_exact(T)|`` (the maximum norm for a system); ``state``: the final value(s) of a run."""
    reference = fn(np.array([t_end]))[:, 0]
    return float(np.max(np.abs(np.atleast_1d(np.asarray(state, dtype=float)) - reference)))


def _run_final_error(fn, run: dict) -> float:
    state = [run["x"][-1]] if "x" in run else [c[-1] for c in run["comps"]]
    return _final_error(fn, run["t"][-1], state)


def _loc3(value: float) -> str:
    return format(value, ".3g").replace(".", get_format("DECIMAL_SEPARATOR"))


def exact_sentence(strategy_error: float, user_error: float | None, unit: str = "") -> str:
    """The lesson's sentence on the final error against the exact solution (and that a local guarantee is not a global one)."""
    values = {"strategy": _with_unit(_loc3(strategy_error), unit),
              "user": _with_unit(_loc3(user_error), unit) if user_error is not None else ""}
    if user_error is None:
        return _("Final error against the exact solution: strategy %(strategy)s. The local error guarantee does not mean "
                 "the final error is below δ_L too.") % values
    return _("Final error against the exact solution: strategy %(strategy)s, your h %(user)s. The local error guarantee does "
             "not mean the final error is below δ_L too.") % values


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


FIXED_MAX_STEPS = 20000  # a fixed step as small as the smallest step of the strategy can need many steps
# Slots of the series (colour and line style in the charts): the strategy first, SciPy's methods keep
# theirs, the two fixed-step runs follow.
SLOT_STRATEGY, SLOT_RK45, SLOT_DOP853, SLOT_FIXED_GUARANTEE, SLOT_FIXED_STEPS, SLOT_FIXED_USER = 0, 1, 2, 3, 4, 5


# the checkbox ("Methods to compare") of every row of the comparison, by slot; the strategy has none
METHOD_OF_SLOT = {SLOT_RK45: "m_r", SLOT_DOP853: "m_d", SLOT_FIXED_GUARANTEE: "m_g", SLOT_FIXED_STEPS: "m_s", SLOT_FIXED_USER: "m_u"}


def _h_text(h: float) -> str:
    """A step with 3 significant digits, keeping trailing zeros (``0.0270``); decimal comma in Turkish."""
    text = format(float(h), "#.3g")
    if "e" in text:
        mantissa, exponent = text.split("e")
        text = f"{mantissa}e{int(exponent)}"
    return text.replace(".", get_format("DECIMAL_SEPARATOR"))


def _method_name(problem: Problem, data: dict, *, in_sentence: bool = False) -> str:
    """The method of the strategy: ``Euler`` or ``Taylor k = 3`` in the rows of the table, ``Taylor (k = 3)``
    in the sentence under it (where a number follows the name)."""
    if problem.method != "taylor":
        return "Euler"
    return (_("Taylor (k = %(k)d)") if in_sentence else _("Taylor k = %(k)d")) % {"k": data["k"]}


def _fixed_baseline(problem: Problem, data: dict, h: float, span: float, max_steps: int = FIXED_MAX_STEPS) -> sss.Solution:
    """The fixed-step counterpart of the strategy (``sss.baselines``) with the step ``h`` over ``span``."""
    common = dict(a=span, h=h, t0=data["t0"], max_steps=max_steps)
    if problem.family == "scalar":
        if problem.method == "taylor":
            return sss.baselines.taylor(data["f"], order=data["k"], x0=data["x0"], **common)
        return sss.baselines.euler(data["f"], x0=data["x0"], **common)
    n = problem.n
    matrix = [[data[f"a{i}{j}"] for j in range(1, n + 1)] for i in range(1, n + 1)]
    start = [data[f"x{i}1"] for i in range(1, n + 1)]
    phi = [data[f"fi{i}"] for i in range(n)] if problem.family == "nonlinear" else None
    return sss.baselines.euler(A=matrix, phi=phi, x0=start, **common)


def _fixed_runs(problem: Problem, data: dict, result) -> tuple[list[dict], list[str]]:
    """The two fixed-step runs of the comparison: with the step that gives the strategy's own guarantee
    (its smallest step) and with as many steps as the strategy took. Returns ``(runs, notes)``; a run
    that cannot be made (too many steps ...) is left out and named in the notes."""
    steps = len(result.h)
    span = result.t[-1] - data["t0"]  # what the strategy covered (all of [t0, t0 + a] unless h* stopped it)
    per_step = data["k"] if problem.method == "taylor" else 1  # evaluations of f or of its derivatives
    method = _method_name(problem, data)
    h_same = span / steps
    chosen = selected_methods(data)
    h_safe = sss.baselines.guaranteed_fixed_step(result.solution) if chosen["m_g"] else None
    specs = []
    if chosen["m_g"]:
        specs.append((_("Fixed step – same guarantee (h = %(h)s)") % {"h": _h_text(h_safe)},
                      SLOT_FIXED_GUARANTEE, h_safe, FIXED_MAX_STEPS))
    if chosen["m_s"]:
        specs.append((_("Fixed step – same step count (h = %(h)s)") % {"h": _h_text(h_same)},
                      SLOT_FIXED_STEPS, h_same, FIXED_MAX_STEPS))
    if chosen["m_u"]:
        specs.append((_("Fixed step – your h"),
                      SLOT_FIXED_USER, data["hu"], MAX_USER_STEPS + 1))  # one step of room for rounding noise
    runs, notes = [], []
    for name, slot, h, limit in specs:
        start = time.perf_counter()
        try:
            fixed = _fixed_baseline(problem, data, h, span, limit)
        except sss.ComputationError as exc:
            notes.append(name + ": " + str(_site_error(exc, limit)))
            continue
        seconds = time.perf_counter() - start
        run = {
            "name": name, "t": fixed.t.tolist(), "h": fixed.h.tolist(), "h_fixed": h, "slot": slot,
            "evals": len(fixed.h) * per_step, "seconds": seconds, "message": "", "fixed": True,
        }
        if problem.family == "scalar":
            run["x"] = fixed.x.tolist()
        else:
            run["comps"] = fixed.x.T.tolist()
        runs.append(run)
    return runs, notes


def _percent(value: float) -> str:
    return number_format(round(value, 1), decimal_pos=1)


def fixed_step_summary(problem: Problem, data: dict, runs: list[dict]) -> str:
    """One honest sentence under the table: the fixed step that gives the same guarantee against the
    strategy's steps, and what the same number of steps does. Without a gain it says so."""
    strategy = runs[0]
    steps = len(strategy["h"])
    if not any(r.get("fixed") for r in runs):
        return ""  # no fixed step chosen: nothing to say
    guarantee = next((r for r in runs if r.get("slot") == SLOT_FIXED_GUARANTEE), None)
    same_steps = next((r for r in runs if r.get("slot") == SLOT_FIXED_STEPS), None)
    parts = []
    if guarantee is not None:
        fixed = len(guarantee["h"])
        values = {"method": _method_name(problem, data, in_sentence=True), "fixed": fixed, "steps": steps,
                  "h": _h_text(guarantee["h_fixed"])}
        above = sum(1 for v in guarantee["ratio"] if v > 1.0)
        if above:  # the smallest step of the strategy did not hold the bound everywhere (not seen on the examples)
            parts.append(_("With the strategy's smallest step (h = %(h)s), fixed-step %(method)s takes %(fixed)d steps and the local "
                           "error exceeds δ_L in %(above)d of them; the strategy took %(steps)d steps.")
                         % {**values, "above": above})
        else:
            share = abs(fixed - steps) / fixed * 100
            if steps < fixed and round(share, 1) > 0:
                tail = _("(%(percent)s%% fewer)") % {"percent": _percent(share)}
            elif steps > fixed and round(share, 1) > 0:
                tail = _("(%(percent)s%% more)") % {"percent": _percent(share)}
            else:
                tail = _("(the same number)")
            parts.append(_("Fixed-step %(method)s would give the same guarantee with h = %(h)s in %(fixed)d steps; the strategy took %(steps)d steps %(tail)s.")
                         % {**values, "tail": tail})
    if same_steps is not None:
        count = sum(1 for v in same_steps["ratio"] if v > 1.0)
        if count:
            parts.append(ngettext(
                "With the same number of steps, the local error of the fixed step exceeded δ_L in %(count)d step.",
                "With the same number of steps, the local error of the fixed step exceeded δ_L in %(count)d steps.",
                count) % {"count": count})
        else:
            parts.append(_("With the same number of steps, the local error of the fixed step did not exceed δ_L either."))
    if guarantee is not None:
        parts.append(_("The safe fixed step was taken from the strategy's own smallest step; without the strategy, "
                       "which fixed step guarantees δ_L cannot be known in advance."))
    return " ".join(parts)


def _loc(value: float) -> str:
    """A number as in the cards (6 significant digits), with the decimal separator of the language."""
    return _fmt(value).replace(".", get_format("DECIMAL_SEPARATOR"))


def _share(ratio: float) -> str:
    """``ratio`` (local error / δ_L) as a percentage with two significant digits, without an exponent."""
    percent = ratio * 100
    if percent <= 0:
        return number_format(0, decimal_pos=1)
    decimals = min(6, max(1, 1 - math.floor(math.log10(percent))))
    return number_format(round(percent, decimals), decimal_pos=decimals)


def strategy_ratios(problem: Problem, data: dict, result) -> list[float]:
    """The realised local error of every step of the strategy, divided by δ_L (the same numbers as the
    column "Max. LE / δ_L" of the comparison)."""
    delta = data["d"]
    if problem.family == "scalar":
        f = sp.lambdify((_T, _X), data["f"], modules="numpy")
        errors = numerics.realised_local_errors(f, result.t, result.x)
    else:
        _point, vectorised = _system_functions(problem, data)
        errors = numerics.realised_local_errors_system(vectorised, result.t, np.array(result.comps, dtype=float))
    return [float(v) / delta for v in errors]


def limit_sentence(limits: list[str] | None) -> str | None:
    """One sentence on which term of the formula limited the steps: ``The first 6 steps were limited by b, then the
    next 11 steps by δ_L; the last step was shortened to reach T.`` (#9)."""
    if not limits:
        return None
    names = active_terms.LABELS
    body = list(limits)
    cut = bool(body) and body[-1] == "T"
    if cut:
        body.pop()
    runs: list[list] = []
    for key in body:
        if runs and runs[-1][0] == key:
            runs[-1][1] += 1
        else:
            runs.append([key, 1])
    parts: list[str] = []
    if len(runs) > 4:  # it changes too often to tell in order: the counts
        counts = {key: body.count(key) for key in active_terms.LABELS if body.count(key)}
        parts.append(_("The steps were limited by: %(counts)s") % {"counts": ", ".join(f"{names[k]} ({v})" for k, v in counts.items())})
    elif len(runs) == 1:
        key, n = runs[0]
        parts.append(ngettext("The step was limited by %(term)s", "All %(n)d steps were limited by %(term)s", n)
                     % {"n": n, "term": names[key]})
    else:
        for i, (key, n) in enumerate(runs):
            values = {"n": n, "term": names[key]}
            if i == 0:
                parts.append((_("The first step was limited by %(term)s") if n == 1 else
                              _("The first %(n)d steps were limited by %(term)s")) % values)
            else:
                parts.append(ngettext("the next %(n)d step by %(term)s", "the next %(n)d steps by %(term)s", n) % values)
    text = ", ".join(parts)
    if cut:
        tail = _("the last step was shortened to reach T")
        text = f"{text}; {tail}" if parts else tail[0].upper() + tail[1:]
    return text + "."


def lesson_sentences(problem: Problem, data: dict, result, ratio: list[float] | None) -> list[str]:
    """The first sentences of the lesson box: how the strategy ended, from the numbers of this result.
    ``ratio``: local error / δ_L of every step (``None`` for a strategy without δ_L)."""
    steps = len(result.h)
    values = {"steps": steps, "t": _loc(result.t[-1]), "end": _loc(data["t0"] + data["a"])}
    if ratio:
        values["percent"] = _share(max(ratio))
        values["count"] = sum(1 for v in ratio if v > 1.0)
    if result.stopped_by_hp:
        sentences = [_stop_notice(problem, result)]
        if ratio:
            sentences.append(ngettext(
                "It reached t = %(t)s of %(end)s in %(steps)d step; the largest local error was %(percent)s%% of δ_L.",
                "It reached t = %(t)s of %(end)s in %(steps)d steps; the largest local error was %(percent)s%% of δ_L.",
                steps) % values)
        else:
            sentences.append(ngettext("It reached t = %(t)s of %(end)s in %(steps)d step.",
                                      "It reached t = %(t)s of %(end)s in %(steps)d steps.", steps) % values)
        return sentences
    if not ratio:
        return [ngettext("The strategy reached the end (t = %(t)s) in %(steps)d step.",
                         "The strategy reached the end (t = %(t)s) in %(steps)d steps.", steps) % values]
    if values["count"] == 0:
        return [ngettext(
            "The strategy reached the end in %(steps)d step; the local error did not exceed δ_L in any step (largest: %(percent)s%% of δ_L).",
            "The strategy reached the end in %(steps)d steps; the local error did not exceed δ_L in any step (largest: %(percent)s%% of δ_L).",
            steps) % values]
    return [_("The strategy reached the end in %(steps)d steps; the local error exceeded δ_L in %(count)d of them (largest: %(percent)s%% of δ_L).") % values]


def comparison_sentences(runs: list[dict]) -> list[str]:
    """What the comparison adds to the lesson: one sentence about the fixed steps (the user's own h first,
    then the same number of steps, then the same guarantee) and one about RK45 / DOP853 when they exceeded δ_L."""
    def above(run: dict) -> int:
        return sum(1 for v in run["ratio"] if v > 1.0)

    by_slot = {r.get("slot"): r for r in runs}
    sentences = []
    mine, same, safe = by_slot.get(SLOT_FIXED_USER), by_slot.get(SLOT_FIXED_STEPS), by_slot.get(SLOT_FIXED_GUARANTEE)
    if mine is not None:
        k, n, h = above(mine), len(mine["h"]), _h_text(mine["h_fixed"])
        if k:
            sentences.append(_("With your h = %(h)s, δ_L was exceeded in %(count)d of %(steps)d steps.") % {"h": h, "count": k, "steps": n})
        else:
            sentences.append(_("With your h = %(h)s, δ_L was never exceeded in the %(steps)d steps.") % {"h": h, "steps": n})
    elif same is not None:
        k, n = above(same), len(same["h"])
        if k:
            sentences.append(ngettext("With the same number of equal steps (%(steps)d), δ_L was exceeded in %(count)d step.",
                                      "With the same number of equal steps (%(steps)d), δ_L was exceeded in %(count)d steps.",
                                      k) % {"steps": n, "count": k})
        else:
            sentences.append(_("With the same number of equal steps (%(steps)d), δ_L was not exceeded.") % {"steps": n})
    elif safe is not None:
        sentences.append(_("Giving the same guarantee with a fixed step takes %(steps)d steps; that h can only be known after the strategy has run.")
                         % {"steps": len(safe["h"])})
    over = [(r["name"], above(r)) for r in runs if r.get("slot") in (SLOT_RK45, SLOT_DOP853) and above(r)]
    if len(over) == 1:
        sentences.append(_("For %(name)s, δ_L is a target, not a bound; it exceeded it in %(count)d steps.") % {"name": over[0][0], "count": over[0][1]})
    elif over:
        sentences.append(_("For %(first)s and %(second)s, δ_L is a target, not a bound; they exceeded it in %(count1)d and %(count2)d steps.")
                         % {"first": over[0][0], "second": over[1][0], "count1": over[0][1], "count2": over[1][1]})
    return sentences


def comparison(problem: Problem, result: ScalarResult, data: dict, elapsed: float, exact_fn=None) -> tuple[list[dict], dict]:
    """The same problem solved with the fixed-step counterpart of the method (the step that gives the same
    guarantee, and as many steps as the strategy took) and with SciPy's RK45 and DOP853 (``atol = delta``),
    and the realised local error of every step of all of them. Returns ``(charts, table)``."""
    f = sp.lambdify((_T, _X), data["f"], modules="numpy")
    delta = data["d"]
    runs = [{
        "name": _strategy_label(problem, data), "t": result.t, "x": result.x, "h": result.h, "slot": SLOT_STRATEGY,
        "evals": _strategy_evaluations(problem, data, len(result.h)), "seconds": elapsed, "message": "",
    }]
    fixed_runs, skipped = _fixed_runs(problem, data, result)
    runs += fixed_runs
    for method, slot, key in zip(numerics.REFERENCE_METHODS, (SLOT_RK45, SLOT_DOP853), ("m_r", "m_d")):
        if not selected_methods(data)[key]:
            continue
        start = time.perf_counter()
        ref = numerics.solve_reference(method, f, t0=data["t0"], x0=data["x0"], a=data["a"], delta=delta)
        runs.append({
            "name": method, "t": ref.t, "x": ref.x, "h": ref.h, "evals": ref.nfev, "slot": slot,
            "dense_t": ref.dense_t, "dense_x": ref.dense_x,
            "seconds": time.perf_counter() - start, "message": "" if ref.success else ref.message,
        })
    for item in runs:
        item["ratio"] = [float(v) for v in numerics.realised_local_errors(f, item["t"], item["x"]) / delta]
        gerr = step_global_errors(exact_fn, item["t"], [item["x"]])
        if gerr is not None:
            item["gerr"] = gerr

    note = _("The strategy chooses every step before taking it, from a bound: no step may exceed δ_L. RK45 and DOP853 "
             "(atol = δ_L) choose the step after trying it, from an error estimate: for them δ_L is a target, not a bound. "
             "Most evaluations of the strategy come from its bounds on a 50 × 50 grid.")
    curve = exact_curve(exact_fn, data["t0"], result.t[-1])
    return charts.comparison_charts(runs, curve, delta), _comparison_table(problem, data, runs, note, skipped, exact_fn)


def _comparison_table(problem: Problem, data: dict, runs: list[dict], note: str, skipped: list[str], exact_fn=None) -> dict:
    """The comparison table. ``slots``: the series slot of every row (its colour); ``highlight``: cells
    ``[row, column]`` to stress, the steps above δ_L of the fixed step with the same number of steps."""
    columns = [_("Method"), _("Steps"), _("Evaluations"), _("Max. LE / δ_L"), _("Steps > δ_L"), _("Time")]
    highlight = [[row, 4] for row, item in enumerate(runs) if item.get("slot") == SLOT_FIXED_STEPS]
    final = None
    extra = ""
    if data.get("m_u") and data.get("hu"):
        extra += _("Your h = %(h)s.") % {"h": _h_text(data["hu"])} + " "
    if exact_fn is not None:
        extra += (_("Final error: ‖X(T) − X_exact(T)‖∞.") if problem.family != "scalar"
                  else _("Final error: |x(T) − x_exact(T)|.")) + " "
    if exact_fn is not None:  # a ready-made example with a closed-form solution: the error at the end of every run
        final = [_run_final_error(exact_fn, item) for item in runs]
        columns.append(_("Final error"))
    return {
        "columns": columns,
        "rows": [
            [item["name"], str(len(item["h"])), f"{item['evals']:,}".replace(",", " "),
             _fmt(max(item["ratio"])) if item["ratio"] else "–",
             str(sum(1 for v in item["ratio"] if v > 1.0)), f"{item['seconds'] * 1000:.0f} ms"]
            + ([_fmt(final[row])] if final else [])
            for row, item in enumerate(runs)
        ],
        "slots": [item["slot"] for item in runs],
        "series": [palette.series_for_slot(item["slot"]) for item in runs],  # the colour key of every row
        "methods": [METHOD_OF_SLOT[item["slot"]] for item in runs if item["slot"] in METHOD_OF_SLOT],  # what the rows contain
        "highlight": highlight,
        "summary": fixed_step_summary(problem, data, runs),
        "note": _("Evaluations: of f and its derivatives. LE: local error; Max. LE / δ_L: the largest local error of a "
                  "step, divided by δ_L. Steps > δ_L: steps whose local error is above δ_L.") + " " + extra + note,
        "notes": skipped + [item["name"] + ": " + item["message"] for item in runs if item["message"]],
        # taken out again by run(): the lesson box of the page is made from it
        "lesson_inputs": {"ratio": runs[0]["ratio"], "sentences": comparison_sentences(runs),
                          "user_error": next((final[i] for i, r in enumerate(runs) if final and r.get("slot") == SLOT_FIXED_USER), None)},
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
                      meanings: list[str] | None = None, exact_fn=None) -> tuple[list[dict], dict]:
    """A system strategy next to RK45 and DOP853. SciPy measures the error estimate in the RMS norm
    of the components, so ``atol = delta / sqrt(n)`` targets ``||LE||_2 <= delta``, the norm used here."""
    n = problem.n
    delta = data["d"]
    point, vectorised = _system_functions(problem, data)
    steps = len(result.h)
    runs = [{
        "name": _strategy_label(problem, data), "t": result.t, "comps": result.comps, "h": result.h,
        "evals": steps * (1 if problem.family == "linear" else 3), "seconds": elapsed, "message": "",
        "slot": SLOT_STRATEGY,
    }]
    fixed_runs, skipped = _fixed_runs(problem, data, result)
    runs += fixed_runs
    for method, slot, key in zip(numerics.REFERENCE_METHODS, (SLOT_RK45, SLOT_DOP853), ("m_r", "m_d")):
        if not selected_methods(data)[key]:
            continue
        start = time.perf_counter()
        ref = numerics.solve_reference_system(method, point, t0=data["t0"], x0=[data[f"x{i}1"] for i in range(1, n + 1)],
                                              a=data["a"], atol=delta / math.sqrt(n))
        runs.append({
            "name": method, "t": ref.t, "comps": ref.x, "h": ref.h, "evals": ref.nfev, "slot": slot,
            "dense_t": ref.dense_t, "dense_x": ref.dense_x,
            "seconds": time.perf_counter() - start, "message": "" if ref.success else ref.message,
        })
    for item in runs:
        X = np.array(item["comps"], dtype=float)
        item["norm"] = [float(v) for v in np.linalg.norm(X, axis=0)]
        item["ratio"] = [float(v) for v in numerics.realised_local_errors_system(vectorised, item["t"], X) / delta]
        gerr = step_global_errors(exact_fn, item["t"], X)
        if gerr is not None:
            item["gerr"] = gerr
    note = _("The strategy chooses every step before taking it, from a bound: no step may exceed δ_L. RK45 and DOP853 "
             "choose the step after trying it, from an error estimate: for them δ_L is a target, not a bound "
             "(atol = δ_L/√N, so that the target is the same Euclidean norm of the local error, ‖LE‖ ≤ δ_L).")
    curve = exact_curve(exact_fn, data["t0"], result.t[-1])
    return charts.system_comparison_charts(runs, meanings, curve, delta), _comparison_table(problem, data, runs, note, skipped, exact_fn)


def run(problem: Problem, data: dict, *, legacy: bool, max_steps: int,
        meanings: list[str] | None = None, exact=None, example: dict | None = None) -> tuple[object, dict]:
    """Solve and build the payload; returns ``(result, payload)``. ``meanings``: what the components of a
    ready-made system example stand for (prey, predator, ...), shown in the charts and the table. ``exact``: the
    closed-form solution of a ready-made example (see ``exact_function``), drawn and measured against."""
    start = time.perf_counter()
    result = solve(problem, data, legacy=legacy, max_steps=max_steps)
    elapsed = time.perf_counter() - start
    exact_fn, exact_box, found = exact_for(problem, data, exact) if result.rows else (None, None, None)
    payload = result_payload(problem, result, data, elapsed, meanings, exact_curve(exact_fn, data["t0"], result.t[-1]),
                             exact_fn, example)
    compare = bool(data.get("cmp")) and supports_comparison(problem) and bool(result.rows)
    payload["python"] = python_code(problem, data, legacy=legacy, compare=compare)
    payload["report"] = report_data(problem, data, example, result)
    ratio, extra, user_error = None, [], None
    if compare:
        if problem.family == "scalar":
            payload["charts"], payload["comparison"] = comparison(problem, result, data, elapsed, exact_fn)
            payload["charts"] = with_units(payload["charts"], problem, example)
        else:
            payload["charts"], payload["comparison"] = system_comparison(problem, result, data, elapsed, meanings, exact_fn)
            payload["charts"] = with_units(payload["charts"], problem, example)
        inputs = payload["comparison"].pop("lesson_inputs")
        ratio, extra, user_error = inputs["ratio"], inputs["sentences"], inputs["user_error"]
    elif result.rows and supports_comparison(problem):
        ratio = strategy_ratios(problem, data, result)
    lesson = lesson_sentences(problem, data, result, ratio) + extra if result.rows else []
    limits = limit_sentence(getattr(result, "limits", None))
    if limits:
        lesson.append(limits)
    if exact_fn is not None and supports_comparison(problem):  # only a strategy with δ_L has a local guarantee to set against it
        final = [result.x[-1]] if problem.family == "scalar" else [c[-1] for c in result.comps]
        lesson.append(exact_sentence(_final_error(exact_fn, result.t[-1], final), user_error, _x_unit(problem, example)))
    payload["lesson"] = lesson
    payload["exact_box"] = exact_box
    if exact_fn is None and result.rows and not (found and found.reason == "busy"):
        note = _("No exact solution was found; the comparison is not shown.")
        payload["exact_note"] = note  # under the first chart
        payload["charts"][0]["note"] = note
    result.exact_fn = exact_fn  # for the Excel file: y_exact and global_error of every row
    result.exact_integral = found.integral_latex if found else None  # kept for later use, not shown
    return result, payload
