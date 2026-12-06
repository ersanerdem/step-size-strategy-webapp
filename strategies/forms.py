"""Forms: validation of every numeric input and function expression (no ``eval``)."""

from __future__ import annotations

import math

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .catalog import Problem
from .numerics import MAX_TAYLOR_ORDER, STATE_SYMBOL_NAMES, symbol_table
from .safeexpr import ExpressionError, parse_function, parse_number


def _text_input(maxlength: int, *, inputmode: str = "text", placeholder: str = "") -> forms.TextInput:
    return forms.TextInput(
        attrs={
            "class": "form-control",
            "maxlength": maxlength,
            "autocomplete": "off",
            "spellcheck": "false",
            "inputmode": inputmode,
            "placeholder": placeholder,
        }
    )


def _clean_text(value) -> str:
    return "" if value is None else str(value).strip()


class NumberField(forms.Field):
    """A real number. ``0,5``, ``1e-3`` and constant expressions such as ``pi/2`` are accepted."""

    def __init__(self, *, minimum=None, strictly_positive=False, **kwargs):
        self.minimum = minimum
        self.strictly_positive = strictly_positive
        kwargs.setdefault("widget", _text_input(40, inputmode="decimal"))
        super().__init__(**kwargs)

    def to_python(self, value):
        value = _clean_text(value)
        if value == "":
            return None
        try:
            number = parse_number(value)
        except ExpressionError as exc:
            raise ValidationError(str(exc), code="invalid") from exc
        if self.strictly_positive and not number > 0:
            raise ValidationError(_("Must be greater than 0."), code="min_value")
        if self.minimum is not None and number < self.minimum:
            raise ValidationError(_("Must be at least %(min)s.") % {"min": self.minimum}, code="min_value")
        return number


class ExpressionField(forms.Field):
    """A function of the variables in ``variables``; ``clean`` returns a sympy expression."""

    is_expression = True

    def __init__(self, *, variables: dict, preview_prefix: str = "", **kwargs):
        self.variables = variables
        self.preview_prefix = preview_prefix
        kwargs.setdefault("widget", _text_input(200, placeholder=", ".join(variables)))
        super().__init__(**kwargs)

    def to_python(self, value):
        value = _clean_text(value)
        if value == "":
            return None
        try:
            return parse_function(value, self.variables)
        except ExpressionError as exc:
            raise ValidationError(str(exc), code="invalid") from exc


MAX_USER_STEPS = 100_000  # the most steps a fixed step of the user's own may take: the 2 x 2 system with all methods ticked takes about 6 s here, twice that at 200 000 (over 10 s)


# The methods of the comparison next to the strategy (field name -> label). ``msel`` marks a form that has
# been through the checkboxes, so that "nothing ticked" can be told from "no choice made yet" (an old link).
COMPARE_METHODS = (
    ("m_g", gettext_lazy("Fixed step (same guarantee)")),
    ("m_s", gettext_lazy("Fixed step (same number of steps)")),
    ("m_u", gettext_lazy("Fixed step (my own h)")),
    ("m_r", "RK45"),
    ("m_d", "DOP853"),
)
DEFAULT_METHODS = {"m_g": True, "m_s": True, "m_u": False, "m_r": True, "m_d": False}


def _method_fields() -> dict:
    return {
        name: forms.BooleanField(required=False, label=label, initial=DEFAULT_METHODS[name],
                                 widget=forms.CheckboxInput(attrs={"class": "form-check-input"}))
        for name, label in COMPARE_METHODS
    }


def _steps_needed(a: float, h: float) -> int:
    """Steps of length ``h`` over ``a``; rounding noise (a / h = 100000.00000000001) does not add a step."""
    return math.ceil(round(a / h, 6))


def _user_step_field() -> NumberField:
    return NumberField(
        label=gettext_lazy("Your fixed step h (optional)"), required=False, strictly_positive=True,
        help_text=gettext_lazy("Adds the fixed step you choose to the comparison."),
    )


class ProblemForm(forms.Form):
    """Input form for one solver page. Field names match the original site.

    Labels are LaTeX (rendered by MathJax); ``help_text`` explains each field.
    """

    def __init__(self, *args, problem: Problem, **kwargs):
        super().__init__(*args, **kwargs)
        self.problem = problem
        n = problem.n
        fields = self.fields
        interval = gettext_lazy("Length of the interval [t₀, t₀ + a]; also the half-width of the search rectangle in t.")
        radius = gettext_lazy("Half-width of the search rectangle around the solution.")
        minimum = gettext_lazy("Minimum allowed step size. The integration stops if the step falls below it.")

        if problem.family == "scalar":
            fields["f"] = ExpressionField(
                label="f(t,x)", variables=symbol_table(1), preview_prefix="x' =",
                help_text=gettext_lazy("Right-hand side. Use t, x, + − * / ^ and sin, cos, exp, log, sqrt …"),
            )
            fields["t0"] = NumberField(label="t_{0}", help_text=gettext_lazy("Initial time."))
            fields["x0"] = NumberField(label="x_{0}", help_text=gettext_lazy("Initial value x(t₀)."))
            fields["a"] = NumberField(label="a", strictly_positive=True, help_text=interval)
            fields["b"] = NumberField(label="b", strictly_positive=True, help_text=radius)
            fields["hp"] = NumberField(label="h^{*}", minimum=0, help_text=minimum)
            if problem.method in ("error", "taylor"):
                fields["d"] = NumberField(
                    label=r"\delta_{L}", strictly_positive=True,
                    help_text=gettext_lazy("Desired local error level of every step."),
                )
            if problem.method == "taylor":
                fields["k"] = forms.TypedChoiceField(
                    label="k", coerce=int, initial="2",
                    choices=[(str(k), str(k)) for k in range(1, MAX_TAYLOR_ORDER + 1)],
                    help_text=gettext_lazy("Order of the Taylor method (k = 1 is Euler's method)."),
                )
            if problem.method in ("error", "taylor"):
                fields["cmp"] = forms.BooleanField(
                    required=False, label=gettext_lazy("Compare with the fixed step, RK45 and DOP853 (SciPy)"),
                    widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
                )
                fields["hu"] = _user_step_field()
                fields.update(_method_fields())
            return

        fields["t0"] = NumberField(label="t_{0}", help_text=gettext_lazy("Initial time."))
        fields["a"] = NumberField(label="a", strictly_positive=True, help_text=gettext_lazy("Length of the interval [t₀, t₀ + a]."))
        fields["b"] = NumberField(label="b", strictly_positive=True, help_text=radius)
        fields["hp"] = NumberField(label="h^{*}", minimum=0, help_text=minimum)
        fields["d"] = NumberField(
            label=r"\delta_{L}", strictly_positive=True,
            help_text=gettext_lazy("Desired local error level of every step."),
        )
        fields["cmp"] = forms.BooleanField(
            required=False, label=gettext_lazy("Compare with the fixed step, RK45 and DOP853 (SciPy)"),
            widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
        )
        fields["hu"] = _user_step_field()
        fields.update(_method_fields())
        for i in range(1, n + 1):
            for j in range(1, n + 1):
                fields[f"a{i}{j}"] = NumberField(label=f"a_{{{i}{j}}}")
        for i in range(1, n + 1):
            fields[f"x{i}1"] = NumberField(label=f"x_{{{i}}}(t_{{0}})")
        if problem.family == "nonlinear":
            variables = symbol_table(n)
            names = ",".join(["t", *STATE_SYMBOL_NAMES[:n]])
            for i in range(n):
                fields[f"fi{i}"] = ExpressionField(
                    label=rf"\varphi_{{{i + 1}}}({names})", variables=variables,
                    preview_prefix=rf"\varphi_{{{i + 1}}} =",
                )

    def full_clean(self):
        if self.is_bound and "m_g" in self.fields and not self.data.get("msel"):
            # no choice made (a link from before the checkboxes, a plain POST): the defaults; a step typed
            # into "your h" is compared as well
            self.data = self.data.copy()
            for name, on in DEFAULT_METHODS.items():
                if on or (name == "m_u" and str(self.data.get("hu", "")).strip()):
                    self.data[name] = "on"
        super().full_clean()

    def clean(self):
        """The step of the user's own: no longer than the interval, and not so small that it needs more than
        ``MAX_USER_STEPS`` steps (the check comes before any computation)."""
        data = super().clean()
        for key, field in self.fields.items():  # what was typed, for the Python code (the parsed form is expanded: 6.0 - 0.3*x)
            if getattr(field, "is_expression", False) and data.get(key) is not None:
                data[f"{key}_text"] = _clean_text(self.data.get(self.add_prefix(key)))
        h, a = data.get("hu"), data.get("a")
        if h is not None and a is not None:
            if h > a:
                self.add_error("hu", _("The step h must not be longer than the interval (a = %(a)s).") % {"a": format(a, ".6g")})
            elif _steps_needed(a, h) > MAX_USER_STEPS:
                self.add_error("hu", _("This h needs %(steps)s steps; at most %(max)s are allowed. Choose a larger h.")
                               % {"steps": f"{_steps_needed(a, h):,}".replace(",", " "), "max": f"{MAX_USER_STEPS:,}".replace(",", " ")})
        return data

    def methods(self) -> list:
        """The bound checkboxes of the methods compared with the strategy."""
        return [self[name] for name, _label in COMPARE_METHODS if name in self.fields]

    def layout(self) -> dict:
        """Bound fields grouped the way the template draws them."""
        p = self.problem
        if p.family == "scalar":
            params = [self[k] for k in ("t0", "x0", "a", "b", "hp")]
            for name in ("d", "k"):
                if name in self.fields:
                    params.append(self[name])
            return {"expressions": [self["f"]], "params": params, "compare": self["cmp"] if "cmp" in self.fields else None,
                    "user_step": self["hu"] if "hu" in self.fields else None,
                    "methods": self.methods()}
        n = p.n
        layout = {
            "params": [self[k] for k in ("t0", "a", "b", "hp", "d")],
            "A": [[self[f"a{i}{j}"] for j in range(1, n + 1)] for i in range(1, n + 1)],
            "X0": [self[f"x{i}1"] for i in range(1, n + 1)],
            "expressions": [],
            "compare": self["cmp"],
            "user_step": self["hu"],
            "methods": self.methods(),
            # how the components are named in the charts and the table: x₁ = x, x₂ = y, ...
            "components": ", ".join(f"x{'₁₂₃₄'[j]} = {STATE_SYMBOL_NAMES[j]}" for j in range(n)),
        }
        if p.family == "nonlinear":
            layout["expressions"] = [self[f"fi{i}"] for i in range(n)]
            layout["variables"] = ", ".join(STATE_SYMBOL_NAMES[:n])
        return layout

    def expression_fields(self) -> dict[str, str]:
        """Field name -> LaTeX prefix for the live preview."""
        return {name: f.preview_prefix for name, f in self.fields.items() if getattr(f, "is_expression", False)}


class RegisterForm(UserCreationForm):
    """Sign-up form. Passwords are confirmed and checked by ``AUTH_PASSWORD_VALIDATORS``."""

    email = forms.EmailField(required=True)

    class Meta(UserCreationForm.Meta):
        model = get_user_model()
        fields = ("username", "first_name", "last_name", "email")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("first_name", "last_name"):
            self.fields[name].required = True  # the site greets users by name
