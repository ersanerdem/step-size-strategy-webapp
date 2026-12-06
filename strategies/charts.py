"""Chart data for Plotly (drawn in the browser).

The 2018 site drew PNG files with matplotlib on the server. Sending the numbers and
letting Plotly draw them in the browser gives zoomable, hoverable charts and saves
server CPU time (PythonAnywhere free accounts get 100 CPU seconds per day).
"""

from __future__ import annotations

from django.utils.translation import gettext as _

import numpy as np

from . import palette
from .numerics import STATE_SYMBOL_NAMES, ScalarResult, SystemResult

SUBSCRIPTS = "₁₂₃₄₅₆₇₈₉"


def component_label(j: int, meanings: list[str] | None = None) -> str:
    """Name of the component ``j`` (from 0) as it appears everywhere: ``x₁ (x)``, the symbol used in
    the formulas in brackets, and for a ready-made example what it stands for (``x₁ (x) · prey``)."""
    label = f"x{SUBSCRIPTS[j]} ({STATE_SYMBOL_NAMES[j]})"
    if meanings and j < len(meanings) and meanings[j]:
        label += f" · {meanings[j]}"
    return label

# Every series names its style: the page script looks the name up in the palette (``palette.json``: colour,
# line style, width and marker of every series, the same in the site, the report and the comparison table).
MAX_DRAWN_POINTS = 4000  # a longer series is drawn from every n-th point (a fixed step can take 200 000 steps)


def _thin(values, stride: int):
    return values if stride == 1 else values[::stride]


def _line(x, y, name: str, *, mode: str = "lines+markers", series: str = "strategy") -> dict:
    return {"type": "scatter", "mode": mode, "x": list(x), "y": list(y), "name": name, "series": series}


def _strategy_on_top(traces: list[dict]) -> list[dict]:
    """The strategy is drawn last, so that its curve lies over every other. The legend keeps the order given
    here (``legendrank``)."""
    ranked = [{**trace, "legendrank": 1000 + i} for i, trace in enumerate(traces)]
    for trace in ranked:
        if trace.get("series") == "exact" or trace.get("flag") == "band":
            trace["legendrank"] = 1900  # after every method
    def under(trace):  # the exact curve and its band are drawn first: below all others
        return trace.get("series") == "exact" or trace.get("flag") in BAND_FLAGS
    return ([t for t in ranked if under(t)] + [t for t in ranked if not under(t) and t.get("series") != "strategy"]
            + [t for t in ranked if not under(t) and t.get("series") == "strategy"])


BAND_FLAGS = ("band_lower", "band")


def exact_trace(t, y, *, legend: bool = True) -> dict:
    """The closed-form solution: a thin line in the palette's colour of ``exact``, drawn below every other curve and
    last in the legend."""
    trace = _line(t, y, _("Exact solution"), mode="lines", series="exact")
    trace["thin"] = True
    if not legend:
        trace["showlegend"] = False
    return trace


def band_traces(t, y, delta: float, name: str, series: str, group: str) -> list[dict]:
    """The band ``y(t) ± δ`` around an exact curve: two traces, the upper one filled down to the lower one (the page
    script gives the fill the colour of ``series`` with the palette's alpha). One legend entry, ``name``."""
    lower = {**_line(t, [v - delta for v in y], name, mode="lines", series=series), "flag": "band_lower",
             "showlegend": False, "legendgroup": group, "hoverinfo": "skip"}
    upper = {**_line(t, [v + delta for v in y], name, mode="lines", series=series), "flag": "band", "fill": "tonexty",
             "legendgroup": group, "hoverinfo": "skip", "legendrank": 1900}
    return [lower, upper]


def exact_band_label() -> str:
    return _("Exact solution ± δ")


def _chart(chart_id: str, title: str, traces: list[dict], xtitle: str, ytitle: str, *, log_y: bool = False,
           hline: dict | None = None, note: str | None = None) -> dict:
    chart = {
        "id": chart_id,
        "title": title,
        "traces": _strategy_on_top(traces),
        "xaxis": {"title": xtitle},
        "yaxis": {"title": ytitle, "type": "log" if log_y else "linear"},
    }
    if hline:
        chart["hline"] = hline  # a horizontal reference line with a legend entry, e.g. y = 1 for δ
    if note:
        chart["note"] = note  # a sentence under the chart
    return chart


def _delta_line(delta: float | None) -> dict | None:
    return {"y": delta, "label": palette.PALETTE["delta"]["label"]} if delta else None


def global_error_note() -> str:
    return _("The strategy bounds the local error by δ; the global error can accumulate.")


def exact_curve_traces(exact: tuple, delta: float | None, *, component: int = 0) -> list[dict]:
    """The exact solution of a scalar problem: its line, and the band ± δ when the strategy has a tolerance."""
    t, y = exact[0], exact[1][component]
    if not delta:
        return [exact_trace(t, y)]
    return band_traces(t, y, delta, exact_band_label(), "exact", "exact") + [exact_trace(t, y, legend=False)]


def scalar_charts(result: ScalarResult, exact: tuple | None = None, global_error: list[float] | None = None,
                  delta: float | None = None) -> list[dict]:
    """``exact``: ``(t, comps)`` of the closed-form solution, or ``None``; ``global_error``: ``|xᵢ − x(tᵢ)|`` of the run
    at ``t₁ … tₙ`` (one value per step); ``delta``: the tolerance of the strategy, if it has one."""
    steps = list(range(len(result.h)))
    solution = [_line(result.t, result.x, "xᵢ")]
    if exact:
        solution += exact_curve_traces(exact, delta)
    charts = [
        _chart("solution", _("Numerical solution"), solution, "t", "x(t)"),
        _chart("stepsize", _("Step size"), [_line(steps, result.h, "hᵢ", mode="markers")], "i", "hᵢ"),
    ]
    if result.bound:  # Taylor methods: the guaranteed bound of the local error of every step
        positive = all(v > 0 for v in result.bound)
        charts.append(
            _chart("localerror", _("Local error bound"), [_line(steps, result.bound, "Bᵢ", mode="markers")],
                   "i", "Bᵢ", log_y=positive)
        )
    if global_error is not None:
        run = {"name": "xᵢ", "t": result.t, "gerr": global_error, "series": "strategy"}
        charts = _after(charts, global_error_chart([run], delta=delta), after=("localerror", "stepsize"))
    return charts


def system_charts(result: SystemResult, *, with_local_error: bool, meanings: list[str] | None = None,
                  exact: tuple | None = None, global_error: list[float] | None = None,
                  delta: float | None = None) -> list[dict]:
    steps = list(range(len(result.h)))
    names = [component_label(j, meanings) for j in range(result.n)]
    components = [_line(result.t, result.comps[j], names[j], mode="lines", series=palette.COMPONENT_SERIES[j])
                  for j in range(result.n)]
    if exact and delta:  # a band y_j(t) ± δ for every component, in the colour of the component (the norm has none)
        for j in range(result.n):
            components += band_traces(exact[0], exact[1][j], delta, f"{exact_band_label()}: {names[j]}",
                                      palette.COMPONENT_SERIES[j], f"exact{j}")
    charts = [
        _chart("components", _("Components of the solution"), components, "t", "xⱼ(t)"),
        _chart("norm", _("Norm of the numerical solution"),
               [_line(result.t, result.norm, "‖X‖", mode="lines")] + ([exact_trace(exact[0], _norms(exact[1]))] if exact else []),
               "t", "‖X(t)‖"),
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
    if global_error is not None:
        run = {"name": "‖X‖", "t": result.t, "gerr": global_error, "series": "strategy"}
        charts = _after(charts, global_error_chart([run], system=True, delta=delta), after=("localerror", "stepsize"))
    phase = [_line(result.comps[0], result.comps[1], "(x₁, x₂)", mode="lines")]
    if exact:
        phase.append(exact_trace(exact[1][0], exact[1][1]))
    charts.append(_chart("phase", _("Phase plane"), phase, names[0], names[1]))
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
    """A fixed-step run in a chart of the solution: a thin line without markers (its style is the palette's)."""
    stride = max(1, len(xs) // MAX_DRAWN_POINTS)
    line = _line(_thin(xs, stride), _thin(ys, stride), run["name"], mode="lines", series=_series(run))
    line["thin"] = True
    return line


def _series(run: dict) -> str:
    return palette.series_for_slot(run["slot"])


def _reference_curve(run: dict, xs, ys, dense_xs, dense_ys) -> list[dict]:
    """RK45 / DOP853 in a chart of the solution: the continuous curve (SciPy's dense output on a tight grid) and,
    over it, the points where a step ended, as markers (not joined by lines: the steps are long)."""
    series = _series(run)
    if not dense_xs:  # no dense output (a run that failed at once): the step points joined, as before
        return [_line(xs, ys, run["name"], series=series)]
    curve = _line(dense_xs, dense_ys, run["name"], mode="lines", series=series)
    curve["thin"] = True
    curve["legendgroup"] = run["name"]
    points = _line(xs, ys, run["name"], mode="markers", series=series)
    points.update({"legendgroup": run["name"], "showlegend": False})
    return [curve, points]


def _solution_traces(run: dict, xs, ys, dense_xs=None, dense_ys=None) -> list[dict]:
    if run.get("fixed"):
        return [_fixed_curve(run, xs, ys)]
    if run["slot"] in (1, 2):  # RK45, DOP853
        return _reference_curve(run, xs, ys, dense_xs or [], dense_ys or [])
    return [_line(xs, ys, run["name"], series=_series(run))]


def _step_line(run: dict) -> dict:
    """The step sizes of a run. A fixed step is one value: a horizontal line across the interval."""
    if run.get("fixed"):
        return _line([run["t"][0], run["t"][-1]], [run["h_fixed"]] * 2, run["name"], mode="lines", series=_series(run))
    return _line(run["t"][:-1], run["h"], run["name"], series=_series(run))


def _exceeding_points(runs: list[dict]) -> dict | None:
    """The steps whose realised local error is above δ, of all runs, as red markers (``flag``: the page
    draws them red whatever the series); ``None`` when no step is above δ."""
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
    trace.pop("series")
    return trace


def _ratio_chart(runs: list[dict]) -> dict:
    ratios = []
    positive = True
    for r in runs:
        values = [v if v > 0 else None for v in r["ratio"]]  # an exact step cannot be shown on a log axis
        positive = positive and any(v is not None for v in values)
        stride = max(1, len(values) // MAX_DRAWN_POINTS)
        ratios.append(_line(_thin(r["t"][:-1], stride), _thin(values, stride), r["name"], mode="markers", series=_series(r)))
    above = _exceeding_points(runs)
    if above:
        ratios.append(above)
    return _chart("localerror", _("Realised local error / δ"), ratios, "tᵢ", "‖LEᵢ‖ / δ", log_y=positive,
                  hline={"y": 1, "label": palette.PALETTE["delta"]["label"]})


def global_error_chart(runs: list[dict], *, system: bool = False, delta: float | None = None) -> dict:
    """The global error at the step points, ``|xᵢ − x(tᵢ)|`` (the maximum norm for a system), of every run in its
    own colour and line style, on a log axis, with δ as a dashed horizontal line. ``runs``: dicts with name, t, slot
    (or ``series``) and ``gerr``: one value per step, at ``t₁ … tₙ`` (the last values of ``t``). An exact value (0)
    cannot be shown on a log axis and is left out."""
    traces, positive = [], False
    for run in runs:
        values = [v if v > 0 else None for v in run["gerr"]]
        times = run["t"][len(run["t"]) - len(values):]
        positive = positive or any(v is not None for v in values)
        stride = max(1, len(values) // MAX_DRAWN_POINTS)
        series = run.get("series") or _series(run)
        traces.append(_line(_thin(times, stride), _thin(values, stride), run["name"], mode="lines+markers", series=series))
    title = _("Global error ‖Xᵢ − X(tᵢ)‖∞") if system else _("Global error |xᵢ − x(tᵢ)|")
    return _chart("globalerror", title, traces, "tᵢ", "‖Xᵢ − X(tᵢ)‖∞" if system else "|xᵢ − x(tᵢ)|", log_y=positive,
                  hline=_delta_line(delta), note=global_error_note())


def _after(chart_list: list[dict], chart: dict | None, *, after: tuple[str, ...]) -> list[dict]:
    """Put ``chart`` right below the chart named first in ``after`` that exists (below the last chart when none does)."""
    if chart is None:
        return chart_list
    ids = [c["id"] for c in chart_list]
    index = next((ids.index(name) for name in after if name in ids), len(chart_list) - 1)
    return chart_list[:index + 1] + [chart] + chart_list[index + 1:]


def _norms(dense_x: list[list[float]]) -> list[float]:
    return [float(v) for v in np.linalg.norm(np.array(dense_x, dtype=float), axis=0)] if dense_x else []


def system_comparison_charts(runs: list[dict], meanings: list[str] | None = None, exact: tuple | None = None,
                             delta: float | None = None) -> list[dict]:
    """A system strategy next to the fixed-step runs, RK45 and DOP853: norm, phase plane, step size and
    local error. RK45 and DOP853 are continuous curves with their step points marked."""
    norm, phase = [], []
    for r in runs:
        dense = r.get("dense_x") or []
        norm += _solution_traces(r, r["t"], r["norm"], r.get("dense_t"), _norms(dense))
        phase += _solution_traces(r, r["comps"][0], r["comps"][1], dense[0] if dense else None, dense[1] if dense else None)
    if exact:
        norm.append(exact_trace(exact[0], _norms(exact[1])))
        phase.append(exact_trace(exact[1][0], exact[1][1]))
    steps = [_step_line(r) for r in runs]
    chart_list = [
        _chart("norm", _("Norm of the numerical solution"), norm, "t", "‖X(t)‖"),
        _chart("phase", _("Phase plane"), phase, component_label(0, meanings), component_label(1, meanings)),
        _chart("stepsize", _("Step size"), steps, "tᵢ", "hᵢ", log_y=all(h > 0 for r in runs for h in r["h"])),
        _ratio_chart(runs),
    ]
    if all("gerr" in r for r in runs):  # the exact solution is known
        chart_list.append(global_error_chart(runs, system=True, delta=delta))
    return chart_list


def comparison_charts(runs: list[dict], exact: tuple | None = None, delta: float | None = None) -> list[dict]:
    """A strategy next to the fixed-step runs, RK45 and DOP853. ``runs``: dicts with name, t, x, h, slot and
    ratio (realised local error / δ of every step); the strategy comes first. The solution is drawn
    for all runs: RK45 and DOP853 as continuous curves with their step points marked."""
    solution = []
    for r in runs:
        dense = r.get("dense_x") or []
        solution += _solution_traces(r, r["t"], r["x"], r.get("dense_t"), dense[0] if dense else None)
    if exact:
        solution += exact_curve_traces(exact, delta)
    steps = [_step_line(r) for r in runs]
    chart_list = [
        _chart("solution", _("Numerical solution"), solution, "t", "x(t)"),
        _chart("stepsize", _("Step size"), steps, "tᵢ", "hᵢ",
               log_y=all(h > 0 for r in runs for h in r["h"])),  # the steps differ by orders of magnitude
        _ratio_chart(runs),
    ]
    if all("gerr" in r for r in runs):  # the exact solution is known
        chart_list.append(global_error_chart(runs, delta=delta))
    return chart_list
