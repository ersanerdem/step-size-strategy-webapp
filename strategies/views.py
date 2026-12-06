"""Views. One class-based view serves every solver page."""

from __future__ import annotations

import json
import logging
from urllib.parse import urlencode, urlsplit

import sympy as sp
from django.conf import settings
from django.contrib.auth import login
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.views import View
from django.views.i18n import set_language as django_set_language
from django.views.generic import TemplateView
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import colab, palette, services, usage
from .catalog import PROBLEMS_BY_SLUG, STRATEGIES, STRATEGIES_BY_KEY, Problem, strategy_for
from .exports import rows_to_xlsx
from .forms import ProblemForm, RegisterForm
from .numerics import ComputationError
from .presets import matching_preset, presets_for, presets_json
from .safeexpr import ExpressionError, parse_function

logger = logging.getLogger(__name__)

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _wants_json(request) -> bool:
    return request.headers.get("x-requested-with") == "XMLHttpRequest"


def _form_errors(form) -> dict:
    return {
        "ok": False,
        "errors": {name: [str(e) for e in errors] for name, errors in form.errors.items() if name != "__all__"},
        "non_field_errors": [str(e) for e in form.non_field_errors()],
    }


class ProblemView(View):
    """GET shows the form; POST validates and computes.

    * ``X-Requested-With: XMLHttpRequest`` (sent by the page script) -> JSON result.
    * ``action=download`` -> Excel file (open to everyone; an account is optional).
    * a plain POST (no JavaScript) -> the page with the result embedded.

    Nothing is written to disk and no state is shared between requests.
    """

    problem: Problem | None = None
    template_name = "site/solver.html"

    def get(self, request, *args, **kwargs):
        if request.GET.get("view") == "report":
            return self._report(request)
        form = ProblemForm(problem=self.problem)
        if any(key in form.fields for key in request.GET):  # inputs in the address (not just ?example= or a tracking tag)
            return self._shared(request)
        return self._render(request, form)

    def _compute(self, form, example: dict | None = None):
        """``(result, payload)``, or ``None`` after adding the error to the form."""
        try:
            result, payload = services.run(
                self.problem,
                form.cleaned_data,
                legacy=getattr(settings, "STEPSIZE_LEGACY_NUMERICS", False),
                max_steps=getattr(settings, "STEPSIZE_MAX_STEPS", 5000),
                meanings=(example or {}).get("components") or None,
                exact=(example or {}).get("exact"),
                example=example,
            )
            # named at the top of every printed report (report page and Ctrl+P on the solver page)
            payload["example"] = ({key: example[key] for key in ("title", "description", "story", "variables", "ic_meaning")}
                              if example else None)
            # an unchanged ready-made example has its own cell in notebooks/ornekler.ipynb; any other problem
            # is pasted into the empty notebook (the cell would no longer give the result on the page)
            payload["colab"] = colab.example_url(self.problem, example["id"]) if example else None
            return result, payload
        except ComputationError as exc:
            form.add_error(None, str(exc))
        except Exception:  # unexpected: log it, show a friendly message instead of a 500 page
            logger.exception("Unexpected error in %s", self.problem.slug)
            form.add_error(None, _("The computation failed for these inputs. Please check them and try again."))
        return None

    def _report(self, request):
        """The printable report as a page of its own (``?view=report&<inputs>``).

        The inputs travel in the address, so the report can be reloaded, shared and opened in another
        browser (needed when it was opened in an app's built-in browser that cannot print).
        """
        form = ProblemForm(request.GET, problem=self.problem)
        example = matching_preset(self.problem, request.GET, form.fields)
        computed = self._compute(form, example) if form.is_valid() else None
        if computed is None:
            return self._render(request, form)  # the solver page with the errors
        usage.record("report", self.problem.slug, translation.get_language() or "")
        return self._render(request, form, computed[1], report_view=True, report_example=example)

    def _shared(self, request):
        """The solver page with the inputs of the address (``?<inputs>``, no ``view``) filled in and solved: the
        form and the result always agree, also after a reload, a shared link or the back button from the report
        (the page script keeps the address of the shown result in step with it)."""
        form = ProblemForm(request.GET, problem=self.problem)
        example = matching_preset(self.problem, request.GET, form.fields)
        computed = self._compute(form, example) if form.is_valid() else None
        if computed is None:
            return self._render(request, form)  # the same page with the errors
        usage.record("solve", self.problem.slug, translation.get_language() or "")
        return self._render(request, form, computed[1])

    def post(self, request, *args, **kwargs):
        form = ProblemForm(request.POST, problem=self.problem)
        wants_json = _wants_json(request)
        if not form.is_valid():
            if wants_json:
                return JsonResponse(_form_errors(form))
            return self._render(request, form)

        example = matching_preset(self.problem, request.POST, form.fields)
        if request.POST.get("action") == "notebook":
            return self._notebook(form, example)
        computed = self._compute(form, example)
        if computed is not None:
            result, payload = computed
            language = translation.get_language() or ""
            if request.POST.get("action") == "download":
                usage.record("excel", self.problem.slug, language)
                rows, columns = services.xlsx_table(self.problem, result, (example or {}).get("components"))
                response = HttpResponse(rows_to_xlsx(rows, columns), content_type=XLSX_CONTENT_TYPE)
                response["Content-Disposition"] = f'attachment; filename="{self.problem.sim_slug}.xlsx"'
                return response
            usage.record("solve", self.problem.slug, language)
            if wants_json:
                return JsonResponse(payload)
            return self._render(request, form, payload)

        if wants_json:
            return JsonResponse(_form_errors(form))
        return self._render(request, form)

    def _notebook(self, form, example: dict | None) -> HttpResponse:
        """The code of the entered problem as a ready-to-open notebook (``.ipynb``, plain JSON)."""
        code = services.python_code(self.problem, form.cleaned_data,
                                    legacy=getattr(settings, "STEPSIZE_LEGACY_NUMERICS", False),
                                    compare=bool(form.cleaned_data.get("cmp")))
        notebook = colab.problem_notebook(self.problem, code, example["title"] if example else None)
        usage.record("notebook", self.problem.slug, translation.get_language() or "")
        response = HttpResponse(json.dumps(notebook, ensure_ascii=False, indent=1),
                                content_type="application/x-ipynb+json; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{self.problem.sim_slug}.ipynb"'
        return response

    def _render(self, request, form, result: dict | None = None, *, report_view: bool = False,
                report_example: dict | None = None):
        problem = self.problem
        config = {
            "slug": problem.slug,
            "family": problem.family,
            "previewUrl": reverse("preview"),
            "expressions": form.expression_fields(),
            "presets": presets_json(problem),
            "defaultTab": "table" if problem.is_calc else "charts",
            "result": result,
            "initialPreset": None,
            "reportView": report_view,
            "palette": palette.PALETTE,
            "colabBlank": colab.BLANK_URL,
            "noneLabel": str(_("none")),
        }
        example = request.GET.get("example", "")
        if result is None and example in {p["id"] for p in config["presets"]}:
            config["initialPreset"] = example  # opened from an example card: load and solve it
        text = {
            "pageInfo": _("Page {page} of {pages} · {rows} steps, {points} points"),
            "network": _("Connection problem. Please check your internet connection and try again."),
            "server": _("The server could not complete the request. Please try again."),
            "reportSteps": _("The first {first} and the last {last} of {rows} steps ({points} points). The full table is on the page and in the Excel file."),
            "reportAll": _("All {rows} steps ({points} points)."),
            "colabExample": _("Opens the cell of this example in the examples notebook. Run it to get the numbers above."),
            "colabOwn": _("Copies the code and opens an empty notebook in Colab."),
            "colabCopied": _("Code copied. In Colab paste it into the second cell and run."),
            "png": _("Download as PNG (for slides and documents)"),
            "svg": _("Download as SVG (vector, for papers and theses)"),
        }
        size = f" ({problem.size_label})" if problem.size_label else ""
        context = {
            "strategy": strategy_for(problem),
            "meta_title": f"{problem.title}{size} – "
                          + (_("Online Taylor method solver") if problem.method == "taylor" else _("Online Euler method solver")),
            "meta_description": f"{problem.summary} {_('Free and online, with interactive charts and ready-made examples.')}",
            "problem": problem,
            "form": form,
            "layout": form.layout(),
            "solver_config": config,
            "solver_text": text,
            "report_view": report_view,
            "report_example": report_example,
            # "Back to the solver" from the report: the same inputs, solved again (without ``view=report``)
            "back_url": request.path + ("?" + urlencode([(k, v) for k, v in request.GET.items() if k != "view"])
                                        if report_view else ""),
        }
        return render(request, self.template_name, context)


def example_cards(strategy, limit: int = 4) -> list[dict]:
    """Ready-made examples of a strategy, taken in turn from each of its solver pages."""
    queues = [[(p, preset) for preset in presets_for(p)] for p in strategy.solvers]
    cards = []
    while len(cards) < limit and any(queues):
        for queue in queues:
            if queue and len(cards) < limit:
                problem, preset = queue.pop(0)
                cards.append({
                    "title": preset["title"],
                    "description": preset["description"],
                    "size": problem.size_label,
                    "url": f"{reverse(problem.slug)}?example={preset['id']}",
                })
    return cards


class TheoryView(TemplateView):
    """A theory page: the strategy's text plus key facts and example cards."""

    strategy_key = ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        strategy = STRATEGIES_BY_KEY[self.strategy_key]
        context.update(strategy=strategy, examples=example_cards(strategy))
        return context


class HomeView(TemplateView):
    template_name = "site/index.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["strategies"] = STRATEGIES
        return context


def set_language(request):
    """Django's language switch, reading ``next`` in the language of its own address.

    With ``prefix_default_language=False`` the switch itself (/i18n/setlang/, no prefix) always runs in
    English, so Django could not recognise a Turkish address such as /tr/picard/ and sent the visitor
    back to it unchanged. Activating the language of ``next`` first lets it be translated.
    """
    next_url = request.POST.get("next", request.GET.get("next")) or ""
    current = translation.get_language_from_path(urlsplit(next_url).path) or settings.LANGUAGE_CODE
    with translation.override(current):
        return django_set_language(request)


@require_GET
def preview_view(request):
    """Live LaTeX preview of an expression field: ``?problem=<slug>&field=<name>&expr=...``."""
    problem = PROBLEMS_BY_SLUG.get(request.GET.get("problem", ""))
    if problem is None:
        return JsonResponse({"ok": False, "error": _("Unknown problem.")}, status=404)
    field = ProblemForm(problem=problem).fields.get(request.GET.get("field", ""))
    if field is None or not getattr(field, "is_expression", False):
        return JsonResponse({"ok": False, "error": _("Unknown field.")}, status=404)
    text = request.GET.get("expr", "")
    if not text.strip():
        return JsonResponse({"ok": True, "latex": ""})
    try:
        expr = parse_function(text, field.variables)
    except ExpressionError as exc:
        return JsonResponse({"ok": False, "error": str(exc)})
    return JsonResponse({"ok": True, "latex": sp.latex(expr)})


def register_view(request):
    if request.user.is_authenticated:
        return redirect("index")
    form = RegisterForm(request.POST or None)
    if form.is_valid():
        user = form.save()
        login(request, user)
        return redirect("index")
    return render(request, "site/register.html", {"form": form})


@csrf_exempt  # sent with navigator.sendBeacon (no CSRF header); it can only add one to a known counter
@require_POST
def count_view(request):
    """``POST event=…&page=…``: anonymous usage count (see ``usage.CLIENT_EVENTS``)."""
    event = request.POST.get("event", "")
    if event in usage.CLIENT_EVENTS:
        usage.record(event, request.POST.get("page", ""), translation.get_language() or "")
    return HttpResponse(status=204)
