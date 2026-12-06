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


# The model behind every ready-made example (#8): what is modelled, what the symbols stand for, what the initial
# condition and the parameters mean in that model. Merged into the presets below by ``id``.


def _v(symbol: str, meaning, unit) -> tuple:
    return (symbol, meaning, unit)


def _pm(a, b, d) -> dict:
    """What a, b and δ_L mean in this model (t₀ and h* are explained in the same way for every example)."""
    return {"a": a, "b": b, "d": d}


_T_S = _("s")
_NONE = _("none")
_T_DAY = _("day")

STORIES = {
    "paper": {
        "story": _("The linear test problem of the source paper. It models no real system; its exact solution is known, "
                   "so it measures how accurate the step size strategy is."),
        "variables": [_v("t", _("independent variable"), _NONE), _v("x", _("unknown function (state)"), _NONE)],
        "ic_meaning": _("x(0) = 1: the state starts at 1."),
        "param_meaning": _pm(_("the solution is sought on [0, 1]"),
                             _("the exact solution reaches 2e − 2 ≈ 3.44, so b = 1 is only a search band; the strategy "
                               "uses it to bound the derivatives"),
                             _("each step may add an error of at most 0.001 (dimensionless)")),
    },
    "logistic": {
        "story": _("Logistic growth: a population grows fast while resources are plentiful and levels off at the "
                   "carrying capacity. x is the population as a fraction of that capacity."),
        "variables": [_v("t", _("time"), _("time unit")), _v("x", _("population / carrying capacity"), _NONE)],
        "ic_meaning": _("x(0) = 0.1: the population starts at 10 % of the carrying capacity."),
        "param_meaning": _pm(_("the first 8 time units of growth"),
                             _("x stays between 0.1 and 1, so a band of ±1 around x₀ contains the whole solution"),
                             _("each step may add an error of at most 0.001, i.e. 0.1 % of the carrying capacity")),
    },
    "cooling": {
        "story": _("Newton's law of cooling: a body loses heat at a rate proportional to its temperature difference "
                   "from the room. x is the body's temperature; 0.3 per minute is the cooling coefficient."),
        "variables": [_v("t", _("time"), _("min")), _v("x", _("temperature of the body"), _("°C")),
                      _v("20", _("room temperature"), _("°C")), _v("0.3", _("cooling coefficient"), _("1/min"))],
        "ic_meaning": _("x(0) = 90: the body is at 90 °C at the start."),
        "param_meaning": _pm(_("the first 15 minutes of cooling"),
                             _("the temperature falls from 90 °C to about 20.5 °C, a drop of 70 °C; b = 10 °C is a "
                               "search band, the solution leaves it"),
                             _("each step may add an error of at most 0.01 °C")),
    },
    "decay": {
        "story": _("Radioactive decay: the number of undecayed nuclei falls at a rate proportional to the number "
                   "present. x is the amount left; 0.5 per time unit is the decay constant."),
        "variables": [_v("t", _("time"), _("time unit")), _v("x", _("amount of the substance left"), _("units")),
                      _v("0.5", _("decay constant"), _("1/time unit"))],
        "ic_meaning": _("x(0) = 100: there are 100 units at the start."),
        "param_meaning": _pm(_("the first 10 time units (about 7 half-lives)"),
                             _("the amount falls from 100 to 0.7, a drop of about 99; b = 10 is a search band, the "
                               "solution leaves it"),
                             _("each step may add an error of at most 0.01 units")),
    },
    "riccati": {
        "story": _("A classic non-linear test problem without an elementary solution; the solution can blow up in "
                   "finite time. It models no particular system and is used to test step size strategies."),
        "variables": [_v("t", _("independent variable"), _NONE), _v("x", _("unknown function (state)"), _NONE)],
        "ic_meaning": _("x(0) = 0: the state starts at zero."),
        "param_meaning": _pm(_("the solution is sought on [0, 1]"),
                             _("x stays below 0.4 on [0, 1], so b = 1 contains the solution"),
                             _("each step may add an error of at most 0.001 (dimensionless)")),
    },
    "rc": {
        "story": _("An RC circuit driven by a sinusoidal source cos t (Kirchhoff's voltage law). x is the voltage "
                   "across the capacitor; the time constant RC is 1 s."),
        "variables": [_v("t", _("time"), _T_S), _v("x", _("capacitor voltage"), _("V")),
                      _v("RC", _("time constant"), _T_S), _v("cos t", _("source voltage"), _("V"))],
        "ic_meaning": _("x(0) = 0: the capacitor is empty at t = 0."),
        "param_meaning": _pm(_("the first 10 seconds of the circuit's operation"),
                             _("the voltage stays within about ±0.71 V, so |x − x₀| ≤ 1 V contains the solution"),
                             _("each step may add an error of at most 1 mV")),
    },
    "oscillator": {
        "story": _("A harmonic oscillator (a mass on an ideal spring, no friction): u'' + u = 0 with unit mass and "
                   "stiffness. It is written as a first-order system."),
        "variables": [_v("t", _("time"), _T_S), _v("x₁ = u", _("position"), _("m")),
                      _v("x₂ = u′", _("velocity"), _("m/s"))],
        "ic_meaning": _("Position 1, velocity 0: the mass is pulled 1 m aside and released."),
        "param_meaning": _pm(_("one full period (2π ≈ 6.28 s)"),
                             _("the position stays within ±1 m, so a band of 1 around the start holds the motion"),
                             _("each step may add an error of at most 0.001 m (norm of the state)")),
    },
    "spring": {
        "story": _("A mass–spring–damper: m = 1 kg, damping c = 0.5 N·s/m, stiffness k = 4 N/m. Friction makes the "
                   "oscillation die out."),
        "variables": [_v("t", _("time"), _T_S), _v("x₁ = u", _("displacement"), _("m")),
                      _v("x₂ = u′", _("velocity"), _("m/s"))],
        "ic_meaning": _("Displacement 1 m, velocity 0: the spring is stretched 1 m and released."),
        "param_meaning": _pm(_("the first 10 seconds of the motion"),
                             _("the displacement stays within ±1 m; the velocity reaches about 1.7 m/s, beyond a band of 1"),
                             _("each step may add an error of at most 0.005 (norm of the state)")),
    },
    "rlc": {
        "story": _("A series RLC circuit with L = 0.5 H, R = 1 Ω, C = 0.2 F, no source. The capacitor discharges "
                   "through the coil and the resistor in a decaying oscillation."),
        "variables": [_v("t", _("time"), _T_S), _v("x₁ = q", _("charge on the capacitor"), _("C")),
                      _v("x₂ = i", _("current"), _("A"))],
        "ic_meaning": _("q = 1, i = 0: the capacitor is charged and no current flows at t = 0."),
        "param_meaning": _pm(_("the first 5 seconds after the circuit is closed"),
                             _("the charge stays within ±1 C; the current reaches about −2.1 A, beyond a band of 1"),
                             _("each step may add an error of at most 0.01 (norm of the state)")),
    },
    "chain": {
        "story": _("A radioactive decay chain A → B → C with rates k₁ = 1 and k₂ = 0.5 per time unit. A turns into "
                   "B, B into the stable substance C."),
        "variables": [_v("t", _("time"), _("time unit")), _v("x₁", _("amount of A"), _("units")),
                      _v("x₂", _("amount of B"), _("units")), _v("x₃", _("amount of C"), _("units"))],
        "ic_meaning": _("Only A is present (1 unit); B and C have not formed yet."),
        "param_meaning": _pm(_("the first 10 time units, until almost everything has become C"),
                             _("every amount stays between 0 and 1, so a band of 1 holds them"),
                             _("each step may add an error of at most 0.001 units")),
    },
    "third": {
        "story": _("The third-order equation u''' + 3u'' + 3u' + u = 0, critically damped (a triple root −1). It is "
                   "written as a first-order system."),
        "variables": [_v("t", _("independent variable"), _NONE), _v("x₁ = u", _("function"), _NONE),
                      _v("x₂ = u′", _("first derivative"), _NONE), _v("x₃ = u″", _("second derivative"), _NONE)],
        "ic_meaning": _("u = 1, u′ = 0, u″ = 0 at t = 0."),
        "param_meaning": _pm(_("the solution is sought on [0, 5]"),
                             _("u and its derivatives stay within about ±1, so a band of 1 holds them"),
                             _("each step may add an error of at most 0.005 (norm of the state)")),
    },
    "twomass": {
        "story": _("Two equal masses between three identical springs (walls at both ends). Their motions are "
                   "coupled, so energy passes back and forth."),
        "variables": [_v("t", _("time"), _T_S), _v("x₁, x₂", _("positions of the masses"), _("m")),
                      _v("x₃, x₄", _("velocities of the masses"), _("m/s"))],
        "ic_meaning": _("Mass 1 is displaced by 1 m, mass 2 is at rest in place; both start at zero velocity."),
        "param_meaning": _pm(_("the first 10 seconds of the motion"),
                             _("the displacements stay within ±1 m, so a band of 1 holds them"),
                             _("each step may add an error of at most 0.005 (norm of the state)")),
    },
    "pendulum": {
        "story": _("A damped pendulum, θ'' + 0.2θ' + sin θ = 0: gravity pulls it back, friction slows it, and sin θ "
                   "(not θ) makes the equation non-linear."),
        "variables": [_v("t", _("time"), _T_S), _v("x₁ = θ", _("angle from the vertical"), _("rad")),
                      _v("x₂ = θ′", _("angular velocity"), _("rad/s"))],
        "ic_meaning": _("θ = 1 rad, θ′ = 0: the pendulum is released from rest at about 57°."),
        "param_meaning": _pm(_("the first 10 seconds of the swing"),
                             _("the angle stays within ±1 rad and the angular velocity within about ±0.8 rad/s"),
                             _("each step may add an error of at most 0.001 (norm of the state)")),
    },
    "lotka": {
        "story": _("Lotka–Volterra predator–prey: prey multiply on their own and are eaten, predators die out "
                   "without prey. The two populations rise and fall in turn."),
        "variables": [_v("t", _("time"), _("time unit")), _v("x₁ = x", _("prey population"), _("units")),
                      _v("x₂ = y", _("predator population"), _("units"))],
        "ic_meaning": _("2 prey and 1 predator at the start."),
        "param_meaning": _pm(_("the first 5 time units of the populations' cycle"),
                             _("the prey rise to about 4.3 and the predators to 3.5; b = 1 is a search band, "
                               "the solution leaves it"),
                             _("each step may add an error of at most 0.01 (norm of the state)")),
    },
    "vanderpol": {
        "story": _("The Van der Pol oscillator (μ = 1) from electronics: it feeds energy in at small amplitudes and "
                   "removes it at large ones, so it settles into a self-sustained oscillation (limit cycle)."),
        "variables": [_v("t", _("time"), _T_S), _v("x₁ = u", _("voltage / displacement"), _("V")),
                      _v("x₂ = u′", _("its rate of change"), _("V/s"))],
        "ic_meaning": _("u = 1, u′ = 0 at t = 0."),
        "param_meaning": _pm(_("the first 3 seconds, before the limit cycle is reached"),
                             _("u stays within about ±2 and u′ within about ±2.1; b = 1 is only a search band"),
                             _("each step may add an error of at most 0.01 (norm of the state)")),
    },
    "sir": {
        "story": _("The SIR epidemic model: the population is split into susceptible, infected and recovered "
                   "people (as fractions). Infection rate β = 0.5 per day, recovery rate γ = 0.1 per day."),
        "variables": [_v("t", _("time"), _T_DAY), _v("x₁ = x", _("susceptible fraction"), _NONE),
                      _v("x₂ = y", _("infected fraction"), _NONE), _v("x₃ = z", _("recovered fraction"), _NONE)],
        "ic_meaning": _("99 % susceptible, 1 % infected, nobody recovered: the epidemic has just started."),
        "param_meaning": _pm(_("the first 40 days of the epidemic"),
                             _("all fractions are between 0 and 1, so a band of 1 holds the whole solution"),
                             _("each step may add an error of at most 0.01, i.e. 1 % of the population")),
    },
    "seir": {
        "story": _("The SEIR epidemic model: SIR with a latent (exposed) stage between catching the disease and "
                   "being infectious. β = 0.5, incubation rate σ = 0.2, recovery rate γ = 0.1 per day."),
        "variables": [_v("t", _("time"), _T_DAY), _v("x₁ = x", _("susceptible fraction"), _NONE),
                      _v("x₂ = y", _("exposed fraction"), _NONE), _v("x₃ = z", _("infected fraction"), _NONE),
                      _v("x₄ = w", _("recovered fraction"), _NONE)],
        "ic_meaning": _("99 % susceptible, none exposed, 1 % infected, nobody recovered."),
        "param_meaning": _pm(_("the first 40 days of the epidemic"),
                             _("all fractions are between 0 and 1, so a band of 1 holds the whole solution"),
                             _("each step may add an error of at most 0.01, i.e. 1 % of the population")),
    },
}


def _attach_stories() -> None:
    for table in (SCALAR, *LINEAR.values(), *NONLINEAR.values()):
        for preset in table:
            preset.update(STORIES[preset["id"]])


_attach_stories()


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
         "components": [str(c) for c in p.get("components", [])], "exact": p.get("exact"),
         "story": str(p["story"]),
         "variables": [{"symbol": symbol, "meaning": str(meaning), "unit": str(unit)} for symbol, meaning, unit in p["variables"]],
         "ic_meaning": str(p["ic_meaning"]),
         "param_meaning": {key: str(text) for key, text in p["param_meaning"].items()}}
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
    (δ_L on the Picard pages: the scalar examples are shared with the error-analysis pages) is not
    sent, so it is not compared."""
    for preset in presets_json(problem):
        values = {name: str(value) for name, value in preset["values"].items()
                  if fields is None or name in fields}
        if all(_same_value(query.get(name, ""), value) for name, value in values.items()):
            return preset
    return None
