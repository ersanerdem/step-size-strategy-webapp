"""Ready-made examples for every solver page (engineering and textbook problems).

Values are strings exactly as a user would type them. ``tests.PresetTests`` runs every
preset through the real solver, so a preset that stops working is caught by
``python manage.py test``.
"""

from __future__ import annotations

from django.utils.translation import gettext_lazy as _

from .catalog import Problem


# The closed-form solution of a ready-made example, to show next to the numerical one (only examples that have one;
# never a user's own problem). A scalar example: x(t) as text for the site's expression parser, with t0 = 0. A linear
# system: ``EXPM``, X(t) = e^{A (t - t0)} X(t0). ``tests.ExactSolutionTests`` checks every one against SciPy's solve_ivp.
EXPM = "expm"


def _system(matrix: list[list[str]], x0: list[str], phi: list[str] | None = None, **params: str) -> dict:
    """``params`` holds t0, a, b, hp, d (the interval length ``a`` is a keyword here)."""
    values = dict(params)
    n = len(matrix)
    for i in range(n):
        for j in range(n):
            values[f"a{i + 1}{j + 1}"] = matrix[i][j]
        values[f"x{i + 1}1"] = x0[i]
    for i, expr in enumerate(phi or []):
        values[f"fi{i}"] = expr
    return values


SCALAR = [
    {
        "id": "paper",
        "exact": "2*exp(t)-t-1",
        "title": _("Linear test problem  x' = t + x"),
        "description": _("A linear test problem with a known exact solution: x(t) = 2eᵗ − t − 1."),
        "values": {"f": "t+x", "t0": "0", "x0": "1", "a": "1", "b": "1", "hp": "0.00001", "d": "0.001"},
    },
    {
        "id": "logistic",
        "exact": "1/(1+9*exp(-t))",
        "title": _("Logistic population growth"),
        "description": _("x' = x(1 − x): growth that saturates at the carrying capacity 1."),
        "values": {"f": "x*(1-x)", "t0": "0", "x0": "0.1", "a": "8", "b": "1", "hp": "0.00001", "d": "0.001"},
    },
    {
        "id": "cooling",
        "exact": "20+70*exp(-0.3*t)",
        "title": _("Newton's law of cooling"),
        "description": _("A 90 °C object in a 20 °C room: x' = −0.3 (x − 20)."),
        "values": {"f": "-0.3*(x-20)", "t0": "0", "x0": "90", "a": "15", "b": "10", "hp": "0.00001", "d": "0.01"},
    },
    {
        "id": "decay",
        "exact": "100*exp(-0.5*t)",
        "title": _("Radioactive decay"),
        "description": _("x' = −0.5 x with 100 units at t = 0."),
        "values": {"f": "-0.5*x", "t0": "0", "x0": "100", "a": "10", "b": "10", "hp": "0.00001", "d": "0.01"},
    },
    {
        "id": "riccati",
        "title": _("Riccati equation"),
        "description": _("x' = t² + x², a classic non-linear test problem without an elementary solution."),
        "values": {"f": "t**2+x**2", "t0": "0", "x0": "0", "a": "1", "b": "1", "hp": "0.00001", "d": "0.001"},
    },
    {
        "id": "rc",
        "exact": "(cos(t)+sin(t)-exp(-t))/2",
        "title": _("RC circuit with sinusoidal source"),
        "description": _("Capacitor voltage: x' = cos(t) − x (RC = 1 s)."),
        "values": {"f": "cos(t)-x", "t0": "0", "x0": "0", "a": "10", "b": "1", "hp": "0.00001", "d": "0.001"},
    },
]

LINEAR = {
    2: [
        {
            "id": "oscillator",
            "exact": EXPM,
            "title": _("Harmonic oscillator"),
            "description": _("u'' + u = 0 written as a first-order system: x₁ = u (position), x₂ = u′ (velocity)."),
            "components": [_("position"), _("velocity")],
            "values": _system([["0", "1"], ["-1", "0"]], ["1", "0"], t0="0", a="6.28", b="1", hp="0.000001", d="0.001"),
        },
        {
            "id": "spring",
            "exact": EXPM,
            "title": _("Mass–spring–damper"),
            "description": _("m = 1 kg, c = 0.5 N·s/m, k = 4 N/m:  u'' + 0.5u' + 4u = 0; x₁ = u (position), x₂ = u′ (velocity)."),
            "components": [_("position"), _("velocity")],
            "values": _system([["0", "1"], ["-4", "-0.5"]], ["1", "0"], t0="0", a="10", b="1", hp="0.000001", d="0.005"),
        },
        {
            "id": "rlc",
            "exact": EXPM,
            "title": _("Series RLC circuit"),
            "description": _("L = 0.5 H, R = 1 Ω, C = 0.2 F; x₁ = q (charge), x₂ = i (current)."),
            "components": [_("charge q"), _("current i")],
            "values": _system([["0", "1"], ["-10", "-2"]], ["1", "0"], t0="0", a="5", b="1", hp="0.000001", d="0.01"),
        },
    ],
    3: [
        {
            "id": "chain",
            "exact": EXPM,
            "title": _("Radioactive decay chain A → B → C"),
            "description": _("k₁ = 1, k₂ = 0.5; x₁, x₂, x₃ are the amounts of A, B and C. Starts with only A."),
            "components": [_("amount of A"), _("amount of B"), _("amount of C")],
            "values": _system(
                [["-1", "0", "0"], ["1", "-0.5", "0"], ["0", "0.5", "0"]], ["1", "0", "0"],
                t0="0", a="10", b="1", hp="0.000001", d="0.001",
            ),
        },
        {
            "id": "third",
            "exact": EXPM,
            "title": _("Third-order equation"),
            "description": _("u''' + 3u'' + 3u' + u = 0 (critically damped); x₁ = u, x₂ = u′, x₃ = u″."),
            "components": [_("u"), _("u′"), _("u″")],
            "values": _system(
                [["0", "1", "0"], ["0", "0", "1"], ["-1", "-3", "-3"]], ["1", "0", "0"],
                t0="0", a="5", b="1", hp="0.000001", d="0.005",
            ),
        },
    ],
    4: [
        {
            "id": "twomass",
            "exact": EXPM,
            "title": _("Two coupled masses"),
            "description": _("Two equal masses between three springs; x₁, x₂: positions of the masses, x₃, x₄: their velocities."),
            "components": [_("position of mass 1"), _("position of mass 2"), _("velocity of mass 1"), _("velocity of mass 2")],
            "values": _system(
                [["0", "0", "1", "0"], ["0", "0", "0", "1"], ["-2", "1", "0", "0"], ["1", "-2", "0", "0"]],
                ["1", "0", "0", "0"], t0="0", a="10", b="1", hp="0.000001", d="0.005",
            ),
        },
    ],
}

NONLINEAR = {
    2: [
        {
            "id": "pendulum",
            "title": _("Damped pendulum"),
            "description": _("θ'' + 0.2θ' + sin θ = 0, starting at θ = 1 rad; x₁ = x = θ (angle), x₂ = y = θ′ (angular velocity)."),
            "components": [_("angle θ"), _("angular velocity θ′")],
            "values": _system([["0", "1"], ["0", "-0.2"]], ["1", "0"], ["0", "-sin(x)"], t0="0", a="10", b="1", hp="0.000001", d="0.001"),
        },
        {
            "id": "lotka",
            "title": _("Lotka–Volterra predator–prey"),
            "description": _("x₁ = x: prey, x₂ = y: predator.  x' = x − 0.5xy,  y' = −0.5y + 0.25xy."),
            "components": [_("prey"), _("predator")],
            "values": _system([["1", "0"], ["0", "-0.5"]], ["2", "1"], ["-0.5*x*y", "0.25*x*y"], t0="0", a="5", b="1", hp="0.000001", d="0.01"),
        },
        {
            "id": "vanderpol",
            "title": _("Van der Pol oscillator"),
            "description": _("u'' − (1 − u²)u' + u = 0 (μ = 1), a self-sustained oscillation from electronics; x₁ = x = u, x₂ = y = u′."),
            "components": [_("u"), _("u′")],
            "values": _system([["0", "1"], ["-1", "1"]], ["1", "0"], ["0", "-x**2*y"], t0="0", a="3", b="1", hp="0.000001", d="0.01"),
        },
    ],
    3: [
        {
            "id": "sir",
            "title": _("SIR epidemic model"),
            "description": _("Fractions of susceptible x₁ = x, infected x₂ = y and recovered x₃ = z; β = 0.5, γ = 0.1 per day."),
            "components": [_("susceptible"), _("infected"), _("recovered")],
            "values": _system(
                [["0", "0", "0"], ["0", "-0.1", "0"], ["0", "0.1", "0"]], ["0.99", "0.01", "0"],
                ["-0.5*x*y", "0.5*x*y", "0"], t0="0", a="40", b="1", hp="0.000001", d="0.01",
            ),
        },
    ],
    4: [
        {
            "id": "seir",
            "title": _("SEIR epidemic model"),
            "description": _("Susceptible x₁ = x, exposed x₂ = y, infected x₃ = z, recovered x₄ = w; β = 0.5, σ = 0.2, γ = 0.1 per day."),
            "components": [_("susceptible"), _("exposed"), _("infected"), _("recovered")],
            "values": _system(
                [["0", "0", "0", "0"], ["0", "-0.2", "0", "0"], ["0", "0.2", "-0.1", "0"], ["0", "0", "0.1", "0"]],
                ["0.99", "0", "0.01", "0"], ["-0.5*x*z", "0.5*x*z", "0", "0"],
                t0="0", a="40", b="1", hp="0.000001", d="0.01",
            ),
        },
    ],
}


# The same examples for Taylor methods, solved with order k = 3 (the order can be changed on the page).
TAYLOR = [{**p, "values": {**p["values"], "k": "3"}} for p in SCALAR]


# Picard + error analysis: the search radius shrinks like h² (b_i = min(b_{i-1}, ½·T·h²)), so a step can collapse
# quadratically and stop the integration (h < h*) before t₀ + a. Its list therefore differs from the others':
# a larger radius b where that is enough (Riccati b = 2, the linear test problem b = 5), the RC circuit kept as an
# example of the early stop (b = 1; it needs b of about 10⁴), and cooling and decay left out (they need b of about 1000).
PI_RADIUS = {"riccati": "2", "paper": "5"}
PI_LEFT_OUT = {"cooling", "decay"}
PI_NOTES = {
    "rc": _("Capacitor voltage: x' = cos(t) − x (RC = 1 s). On this page it stops early on purpose (h < h*): the search "
            "radius shrinks like h², so the step size collapses; b of about 10⁴ would be needed to reach t = a."),
}
PICARD_ERROR = [
    {**p, "description": PI_NOTES.get(p["id"], p["description"]),
     "values": {**p["values"], **({"b": PI_RADIUS[p["id"]]} if p["id"] in PI_RADIUS else {})}}
    for p in SCALAR if p["id"] not in PI_LEFT_OUT
]


def presets_for(problem: Problem) -> list[dict]:
    if problem.family == "scalar":
        if problem.method == "pi":
            return PICARD_ERROR
        return TAYLOR if problem.method == "taylor" else SCALAR
    table = LINEAR if problem.family == "linear" else NONLINEAR
    return table.get(problem.n, [])


def scalar_example_equations() -> list[str]:
    """The right-hand sides f(t, x) (text) of the scalar examples that have a closed-form solution written by hand."""
    from .catalog import PROBLEMS

    found = []
    for problem in PROBLEMS:
        if problem.family == "scalar" and not problem.is_calc:
            for preset in presets_for(problem):
                if preset.get("exact") and preset["values"].get("f") not in found:
                    found.append(preset["values"]["f"])
    return found


def presets_json(problem: Problem) -> list[dict]:
    """JSON-ready presets (lazy translations evaluated in the current language)."""
    return [
        {"id": p["id"], "title": str(p["title"]), "description": str(p["description"]), "values": p["values"],
         "components": [str(c) for c in p.get("components", [])], "exact": p.get("exact")}
        for p in presets_for(problem)
    ]


def _same_value(sent: str, value: str) -> bool:
    """``sent`` equals the preset's ``value`` as text, or as a number (``1e-5`` and ``0.00001``)."""
    sent = sent.strip()
    if sent == value:
        return True
    try:
        return float(sent) == float(value)
    except ValueError:
        return False


def matching_preset(problem: Problem, query, fields=None) -> dict | None:
    """The ready-made example whose values were sent unchanged (``query``: request.GET or request.POST).

    Only then is it named in the report and are its components called by what they stand for:
    with any value changed, the problem is the user's own and the meanings may no longer fit.
    ``fields``: the names of the page's inputs. A preset value for an input the page does not have
    (δ on the Picard pages: the scalar examples are shared with the error-analysis pages) is not
    sent, so it is not compared."""
    for preset in presets_json(problem):
        values = {name: str(value) for name, value in preset["values"].items()
                  if fields is None or name in fields}
        if all(_same_value(query.get(name, ""), value) for name, value in values.items()):
            return preset
    return None
