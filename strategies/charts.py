"""Chart data for Plotly (drawn in the browser).

The 2018 site drew PNG files with matplotlib on the server. Sending the numbers and
letting Plotly draw them in the browser gives zoomable, hoverable charts and saves
server CPU time (PythonAnywhere free accounts get 100 CPU seconds per day).
"""

from __future__ import annotations

from django.utils.translation import gettext as _

from .numerics import STATE_SYMBOL_NAMES, ScalarResult, SystemResult

SUBSCRIPTS = "₁₂₃₄₅₆₇₈₉"


def component_label(j: int, meanings: list[str] | None = None) -> str:
    """Name of the component ``j`` (from 0) as it appears everywhere: ``x₁ (x)``, the symbol used in
    the formulas in brackets, and for a ready-made example what it stands for (``x₁ (x) · prey``)."""
    label = f"x{SUBSCRIPTS[j]} ({STATE_SYMBOL_NAMES[j]})"
    if meanings and j < len(meanings) and meanings[j]:
        label += f" · {meanings[j]}"
    return label

# Every series has a fixed slot; the page script turns the slot into a colour of the
# current theme (light or dark), so a series keeps its colour in every chart. Line style
# and marker shape repeat the slot, so the series can be told apart without colour too.
DASHES = ("solid", "dash", "dot", "dashdot")
MAX_DRAWN_POINTS = 4000  # a longer series is drawn from every n-th point (a fixed step can take 200 000 steps)


def _thin(values, stride: int):
    return values if stride == 1 else values[::stride]
SYMBOLS = ("circle", "square", "diamond", "triangle-up")


def _line(x, y, name: str, *, mode: str = "lines+markers", slot: int = 0, dash: str | None = None) -> dict:
    return {
        "type": "scatter", "mode": mode, "x": list(x), "y": list(y), "name": name,
        "slot": slot, "dash": dash or DASHES[slot % len(DASHES)], "symbol": SYMBOLS[slot % len(SYMBOLS)],
    }


def _chart(chart_id: str, title: str, traces: list[dict], xtitle: str, ytitle: str, *, log_y: bool = False,
           hline: dict | None = None) -> dict:
    chart = {
        "id": chart_id,
        "title": title,
        "traces": traces,
        "xaxis": {"title": xtitle},
        "yaxis": {"title": ytitle, "type": "log" if log_y else "linear"},
    }
    if hline:
        chart["hline"] = hline  # a labelled horizontal reference line, e.g. y = 1 for "local error = δ"
    return chart


def scalar_charts(result: ScalarResult) -> list[dict]:
    steps = list(range(len(result.h)))
    charts = [
        _chart("solution", _("Numerical solution"), [_line(result.t, result.x, "xᵢ")], "t", "x(t)"),
        _chart("stepsize", _("Step size"), [_line(steps, result.h, "hᵢ", mode="markers")], "i", "hᵢ"),
    ]
    if result.bound:  # Taylor methods: the guaranteed bound of the local error of every step
        positive = all(v > 0 for v in result.bound)
        charts.append(
            _chart("localerror", _("Local error bound"), [_line(steps, result.bound, "Bᵢ", mode="markers")],
                   "i", "Bᵢ", log_y=positive)
        )
    return charts


def system_charts(result: SystemResult, *, with_local_error: bool, meanings: list[str] | None = None) -> list[dict]:
    steps = list(range(len(result.h)))
    names = [component_label(j, meanings) for j in range(result.n)]
    components = [_line(result.t, result.comps[j], names[j], mode="lines", slot=j) for j in range(result.n)]
    charts = [
        _chart("components", _("Components of the solution"), components, "t", "xⱼ(t)"),
        _chart("norm", _("Norm of the numerical solution"), [_line(result.t, result.norm, "‖X‖", mode="lines")], "t", "‖X(t)‖"),
        _chart("stepsize", _("Step size"), [_line(steps, result.h, "hᵢ", mode="markers")], "i", "hᵢ"),
    ]
    if with_local_error and result.local_error:
        positive = all(v > 0 for v in result.local_error)
        charts.append(
            _chart(
                "localerror", _("Local error"),
                [_line(steps, result.local_error, "‖LEᵢ‖", mode="markers")], "i", "‖LEᵢ‖", log_y=positive,
            )
        )
    charts.append(
        _chart("phase", _("Phase plane"), [_line(result.comps[0], result.comps[1], "(x₁, x₂)", mode="lines")], names[0], names[1])
    )
    if result.n >= 3:
        charts.append(
            {
                "id": "trajectory",
                "title": _("Trajectory in 3D"),
                "traces": [
                    {
                        "type": "scatter3d", "mode": "lines", "name": "(x₁, x₂, x₃)",
                        "x": result.comps[0], "y": result.comps[1], "z": result.comps[2],
                    }
                ],
                "scene": {"xaxis": {"title": names[0]}, "yaxis": {"title": names[1]}, "zaxis": {"title": names[2]}},
            }
        )
    return charts


def _fixed_curve(run: dict, xs, ys) -> dict:
    """A fixed-step run in a chart of the solution: a thin dashed line without markers."""
    stride = max(1, len(xs) // MAX_DRAWN_POINTS)
    line = _line(_thin(xs, stride), _thin(ys, stride), run["name"], mode="lines", slot=run["slot"],
                 dash=run.get("dash"))
    line["thin"] = True
    return line


def _step_line(run: dict) -> dict:
    """The step sizes of a run. A fixed step is one value: a horizontal dashed line across the interval."""
    if run.get("fixed"):
        return _line([run["t"][0], run["t"][-1]], [run["h_fixed"]] * 2, run["name"], mode="lines", slot=run["slot"],
                     dash=run.get("dash", "dash"))
    return _line(run["t"][:-1], run["h"], run["name"], slot=run["slot"])


def _exceeding_points(runs: list[dict]) -> dict | None:
    """The steps whose realised local error is above δ, of all runs, as red markers (``flag``: the page
    draws them red whatever the slot); ``None`` when no step is above δ."""
    x, y, names = [], [], []
    for run in runs:
        for t, v in zip(run["t"][:-1], run["ratio"]):
            if v > 1.0:
                x.append(t)
                y.append(v)
                names.append(run["name"])
    if not x:
        return None
    trace = _line(x, y, _("Local error above δ"), mode="markers")
    trace.update({"flag": "exceed", "text": names, "hovertemplate": "%{text}<br>t = %{x}<br>‖LE‖ / δ = %{y:.4g}<extra></extra>"})
    return trace


def _ratio_chart(runs: list[dict]) -> dict:
    ratios = []
    positive = True
    for r in runs:
        values = [v if v > 0 else None for v in r["ratio"]]  # an exact step cannot be shown on a log axis
        positive = positive and any(v is not None for v in values)
        stride = max(1, len(values) // MAX_DRAWN_POINTS)
        ratios.append(_line(_thin(r["t"][:-1], stride), _thin(values, stride), r["name"], mode="markers", slot=r["slot"]))
    above = _exceeding_points(runs)
    if above:
        ratios.append(above)
    return _chart("localerror", _("Realised local error / δ"), ratios, "tᵢ", "‖LEᵢ‖ / δ", log_y=positive,
                  hline={"y": 1, "label": _("local error = δ")})


def system_comparison_charts(runs: list[dict], meanings: list[str] | None = None) -> list[dict]:
    """A system strategy next to the fixed-step runs, RK45 and DOP853: norm, phase plane, step size and
    local error (the fixed-step runs are thin dashed lines in the first two)."""
    curves = [r for r in runs if not r.get("fixed")]
    fixed = [r for r in runs if r.get("fixed")]
    norm = [_line(r["t"], r["norm"], r["name"], slot=r["slot"]) for r in curves]
    norm += [_fixed_curve(r, r["t"], r["norm"]) for r in fixed]
    # SciPy takes few, long steps: joined by straight lines they would cut across the orbit, so only points.
    phase = [_line(r["comps"][0], r["comps"][1], r["name"], slot=r["slot"],
                   mode="lines+markers" if r["slot"] == 0 else "markers") for r in curves]
    phase += [_fixed_curve(r, r["comps"][0], r["comps"][1]) for r in fixed]
    steps = [_step_line(r) for r in runs]
    return [
        _chart("norm", _("Norm of the numerical solution"), norm, "t", "‖X(t)‖"),
        _chart("phase", _("Phase plane"), phase, component_label(0, meanings), component_label(1, meanings)),
        _chart("stepsize", _("Step size"), steps, "tᵢ", "hᵢ", log_y=all(h > 0 for r in runs for h in r["h"])),
        _ratio_chart(runs),
    ]


def comparison_charts(runs: list[dict]) -> list[dict]:
    """A strategy next to the fixed-step runs, RK45 and DOP853. ``runs``: dicts with name, t, x, h, slot and
    ratio (realised local error / δ of every step); the strategy comes first. The solution is drawn
    for all runs, the fixed steps as thin dashed lines."""
    solution = [_fixed_curve(r, r["t"], r["x"]) if r.get("fixed") else _line(r["t"], r["x"], r["name"], slot=r["slot"]) for r in runs]
    steps = [_step_line(r) for r in runs]
    return [
        _chart("solution", _("Numerical solution"), solution, "t", "x(t)"),
        _chart("stepsize", _("Step size"), steps, "tᵢ", "hᵢ",
               log_y=all(h > 0 for r in runs for h in r["h"])),  # the steps differ by orders of magnitude
        _ratio_chart(runs),
    ]
