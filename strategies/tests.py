"""Tests. Run with:  python manage.py test"""

import contextlib
import time
import io
import json
import math
import re
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

import numpy as np
import sympy as sp
from django.contrib.auth import get_user_model
from django.conf import settings
from django.test import SimpleTestCase as _SimpleTestCase
from django.test import TestCase as _TestCase
from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from django.utils.html import escape
from django.utils.translation import gettext
from scipy.linalg import expm

import stepsize_strategies as sss

from . import colab, numerics, services
from .catalog import PROBLEMS, PROBLEMS_BY_SLUG
from .forms import ProblemForm
from .presets import presets_for, presets_json
from .safeexpr import ExpressionError, parse_function, parse_number

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class _DefaultLanguage:
    """A request to a /tr/ page leaves Turkish active in the thread (the locale middleware never switches back),
    so the next test would run in Turkish. Every test starts and ends in the default language, in any order."""

    def _pre_setup(self):
        super()._pre_setup()
        translation.activate(settings.LANGUAGE_CODE)

    def _post_teardown(self):
        super()._post_teardown()
        translation.activate(settings.LANGUAGE_CODE)


@override_settings(STEPSIZE_SYMBOLIC=False)  # SymPy's dsolve in a process per request: only SymbolicSolutionTests switch it on
class SimpleTestCase(_DefaultLanguage, _SimpleTestCase):
    pass


@override_settings(STEPSIZE_SYMBOLIC=False)
class TestCase(_DefaultLanguage, _TestCase):
    pass


class SafeExpressionTests(SimpleTestCase):
    def setUp(self):
        self.vars = numerics.symbol_table(1)

    def test_valid_expressions(self):
        for text in ["x*(1-x)", "sin(t)+x^2", "-2*t*x", "exp(-x)/(1+t**2)", "sqrt(x**2+1)", "2*pi*x", "0,5*x"]:
            parse_function(text, self.vars)

    def test_code_injection_is_rejected(self):
        for text in [
            "__import__('os').system('id')",
            "x.__class__",
            "open('/etc/passwd')",
            "eval(1)",
            "lambda: 1",
            "x; import os",
            "9**9**9**9**9",
            "y+1",
        ]:
            with self.assertRaises(ExpressionError, msg=text):
                parse_function(text, self.vars)

    def test_numbers(self):
        self.assertAlmostEqual(parse_number("pi/2"), math.pi / 2)
        self.assertEqual(parse_number("1e-3"), 0.001)
        self.assertEqual(parse_number("0,007"), 0.007)
        for bad in ["", "x", "1/0", "inf", "nan", "1,2,3"]:
            with self.assertRaises(ExpressionError):
                parse_number(bad)

    def test_integer_constants_stay_exact(self):
        expr = parse_function("2*x", self.vars)
        self.assertEqual(str(expr), "2*x")


class StrategyTests(SimpleTestCase):
    """The strategies come from the stepsize-strategies package (tested there in full); these
    tests check the site's use of it."""

    def test_euler_reaches_end_of_interval(self):
        sol = sss.picard("x", x0=1, a=1, b=1)  # x' = x, x(0)=1  ->  x(1)=e
        self.assertAlmostEqual(sol.t[-1], 1.0)
        self.assertAlmostEqual(sum(sol.h), 1.0)

    def test_error_method_converges(self):
        sol = sss.error_analysis("x", x0=1, a=1, b=1, delta=1e-6)
        self.assertAlmostEqual(sol.x[-1], math.e, places=2)

    def test_hp_stops_integration(self):
        sol = sss.error_analysis("x", x0=1, a=1, b=1, delta=1e-6, h_min=0.5)
        self.assertTrue(sol.stopped_by_h_min)
        self.assertEqual(sol.steps, 0)

    def test_step_limit_gives_the_site_message(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        data = {"f": parse_function("x", numerics.symbol_table(1)), "t0": 0.0, "x0": 1.0, "a": 1.0, "b": 1.0,
                "hp": 0.0, "d": 1e-12}
        with self.assertRaises(numerics.ComputationError) as ctx:
            services.solve(problem, data, legacy=False, max_steps=50)
        self.assertIn("More than 50 steps", str(ctx.exception))
        self.assertIn("h*", str(ctx.exception))

    def test_linear_local_error_uses_matrix_exponential(self):
        A = [[0.0, 1.0], [-1.0, 0.0]]
        sol = sss.linear_system(A, [1, 0], a=1, b=1, delta=1e-3)
        h = sol.h[0]
        y0 = np.array([[1.0], [0.0]])
        expected = np.linalg.norm(expm(np.array(A) * h) @ y0 - (y0 + h * np.array(A) @ y0))
        self.assertAlmostEqual(sol.local_error[0], expected)
        self.assertAlmostEqual(sol.t[-1], 1.0)

    def test_taylor_local_error_below_bound_and_delta(self):
        flow = lambda t, s, y: (y + s + 1) * np.exp(t - s) - t - 1  # x' = t + x from x(s) = y
        for k in (1, 2, 3, 4):
            sol = sss.taylor("t + x", order=k, x0=1, a=1, b=1, delta=1e-6)
            t, x = sol.t, sol.x
            local = np.abs(flow(t[1:], t[:-1], x[:-1]) - x[1:])
            self.assertAlmostEqual(t[-1], 1.0)
            self.assertTrue(np.all(local <= sol.error_bound * (1 + 1e-9) + 1e-14), k)
            self.assertTrue(np.all(sol.error_bound <= 1e-6 * (1 + 1e-12)), k)
            self.assertEqual(len(sol.error_bound), sol.steps)

    def test_taylor_order_one_is_euler_with_error_step(self):
        euler = sss.error_analysis("x", x0=1, a=1, b=10, delta=1e-4)
        taylor = sss.taylor("x", order=1, x0=1, a=1, b=10, delta=1e-4)
        np.testing.assert_allclose(taylor.h, euler.h)
        np.testing.assert_allclose(taylor.x, euler.x)

    def test_higher_order_needs_fewer_steps(self):
        steps = [sss.taylor("t + x", order=k, x0=1, a=1, b=1, delta=1e-6).steps for k in (1, 2, 3, 4)]
        self.assertEqual(steps, sorted(steps, reverse=True))
        self.assertLess(steps[-1], steps[0] / 10)

    def test_site_rows_match_the_package(self):
        problem = next(p for p in PROBLEMS if p.slug == "taylorcl")
        data = {"f": parse_function("x*(1-x)", numerics.symbol_table(1)), "t0": 0.0, "x0": 0.1, "a": 2.0,
                "b": 1.0, "hp": 0.0, "d": 1e-5, "k": 3}
        result = services.solve(problem, data, legacy=False, max_steps=5000)
        sol = sss.taylor("x*(1-x)", order=3, x0=0.1, a=2, b=1, delta=1e-5)
        np.testing.assert_array_equal(result.x, sol.x)
        np.testing.assert_array_equal([row["Bi"] for row in result.rows], sol.error_bound)
        self.assertEqual(list(result.rows[0]), ["ite", "hi", "ti", "xi", "Bi", "lim"])

    def test_realised_local_errors_match_exact_solution(self):
        f = lambda t, x: -2 * t * x
        flow = lambda t, s, y: y * np.exp(-(t**2 - s**2))
        for method in numerics.REFERENCE_METHODS:
            run = numerics.solve_reference(method, f, t0=0, x0=1, a=2, delta=1e-6)
            self.assertTrue(run.success)
            self.assertAlmostEqual(run.t[-1], 2.0)
            self.assertEqual(len(run.h), len(run.t) - 1)
            t, x = np.array(run.t), np.array(run.x)
            exact = np.abs(flow(t[1:], t[:-1], x[:-1]) - x[1:])
            np.testing.assert_allclose(numerics.realised_local_errors(f, t, x), exact, atol=1e-13)

    def test_realised_local_errors_of_a_linear_system(self):
        A = np.array([[0.0, 1.0], [-4.0, -0.5]])
        sol = sss.linear_system(A, [1, 0], a=2, b=1, delta=1e-3)
        errors = numerics.realised_local_errors_system(lambda tt, Z: A @ Z, sol.t, sol.x.T)
        np.testing.assert_allclose(errors, sol.local_error, rtol=1e-6, atol=1e-14)  # expm gives the exact step


# every method of the comparison ticked (the default: same guarantee, same number of steps and RK45)
ALL_METHODS = {"msel": "1", "m_g": "on", "m_s": "on", "m_u": "on", "m_r": "on", "m_d": "on"}


def sample_data(problem):
    if problem.family == "scalar":
        return {"f": "t+x", "t0": "0", "x0": "1", "a": "1", "b": "1", "hp": "0,001", "d": "0.01", "k": "2"}
    data = {"hp": "0.0001", "t0": "0", "a": "1", "b": "1", "d": "0.01"}
    n = problem.n
    for i in range(1, n + 1):
        data[f"x{i}1"] = "1"
        for j in range(1, n + 1):
            data[f"a{i}{j}"] = "-1" if i == j else "0.1"
    if problem.family == "nonlinear":
        for i in range(n):
            data[f"fi{i}"] = "0.1*x*t"
    return data


class PageTests(TestCase):
    def test_information_pages(self):
        for name in ["index", "about", "picard", "hatanalizi", "pihata", "taylor", "rkdp", "sisalgo1", "nonsisalgo1", "login", "register_view"]:
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)

    def test_home_intro_text_with_its_three_links(self):
        html = self.client.get(reverse("index")).content.decode()
        self.assertIn("with step size strategies that choose every step in advance, from a bound — and see every step.", html)
        self.assertIn("choose the step size in advance, so that the local error of every step stays below a tolerance δ_L you set.", html)
        self.assertIn("compared with RK45, DOP853 and the same method at a fixed step; when the exact solution is known, it is drawn as a dotted line on top of the numerical one, with the global error below it.", html)
        self.assertIn("A local error below δ_L does not make the global error small", html)
        self.assertIn('<a href="https://pypi.org/project/stepsize-strategies/" target="_blank" rel="noopener">Python package</a>', html)
        self.assertIn('stepsize_strategies_demo.ipynb" target="_blank" rel="noopener">Google Colab</a>', html)
        self.assertIn(f'<a href="{reverse("hatanalizicl")}?example=logistic">PDF report</a>', html)
        self.assertIn("Open in Colab", html)  # the badge stays
        tr = self.client.get("/tr/").content.decode()
        self.assertIn("Adımların her birini önceden, bir sınırdan seçen adım genişliği stratejileriyle adi diferansiyel denklemleri ve sistemleri çözün; her adımı görün.", tr)
        self.assertIn("her adımın yerel hatası sizin seçtiğiniz δ_L toleransının altında kalacak şekilde önceden belirler.", tr)
        self.assertIn("kesin çözüm biliniyorsa sayısal çözümün üzerinde noktalı çizgiyle çizilir, altında da global hata gösterilir.", tr)
        self.assertIn("Python paketiyle</a> tekrarlayın", tr)
        self.assertIn("PDF rapor</a> olarak kaydedin.", tr)
        self.assertIn("Ersan ERDEM", tr)

    def test_favicon_redirect(self):
        response = self.client.get("/favicon.ico")
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response["Location"].endswith("site/img/favicon.ico"))

    def test_every_solver_page_get_plain_post_and_ajax(self):
        for problem in PROBLEMS:
            url = reverse(problem.slug)
            self.assertEqual(self.client.get(url).status_code, 200, problem.slug)

            response = self.client.post(url, sample_data(problem))  # no JavaScript
            self.assertEqual(response.status_code, 200, problem.slug)
            self.assertFalse(response.context["form"].errors, (problem.slug, response.context["form"].errors))
            self.assertTrue(response.context["solver_config"]["result"]["rows"], problem.slug)

            payload = self.client.post(url, sample_data(problem), **AJAX).json()
            self.assertTrue(payload["ok"], (problem.slug, payload))
            self.assertTrue(payload["rows"] and payload["charts"] and payload["summary"], problem.slug)
            json.dumps(payload, allow_nan=False)  # strict JSON (no NaN / Infinity)

    def test_taylor_page(self):
        data = {**sample_data(PROBLEMS[0]), "f": "x*(1-x)", "x0": "0.1", "a": "2", "d": "1e-5", "k": "3"}
        payload = self.client.post(reverse("taylorcl"), data, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        self.assertEqual([c["key"] for c in payload["columns"]], ["ite", "hi", "ti", "xi", "Bi", "lim"])
        self.assertIn("localerror", [c["id"] for c in payload["charts"]])
        self.assertTrue(all(row[4] <= 1e-5 * (1 + 1e-12) for row in payload["rows"][:-1]))  # the end point has no bound
        for _i, _h, t, x, _bound, _lim in payload["rows"]:  # exact solution 1 / (1 + 9 e^{-t})
            self.assertAlmostEqual(x, 1 / (1 + 9 * math.exp(-t)), places=4)
        bad = self.client.post(reverse("taylorcl"), {**data, "k": "9"}, **AJAX).json()
        self.assertFalse(bad["ok"])
        self.assertIn("k", bad["errors"])
        page = self.client.get(reverse("taylorcl"))
        self.assertContains(page, '<option value="2" selected>')
        self.assertContains(page, "Online Taylor method solver")
        self.assertContains(self.client.get("/tr/taylor/"), "Taylor")

    def test_comparison_with_scipy(self):
        data = {**sample_data(PROBLEMS[0]), "f": "-2*t*x", "a": "2", "b": "1", "hp": "0", "d": "1e-4", "k": "3", "cmp": "on", **ALL_METHODS}
        for slug in ("taylorcl", "hatanalizicl"):
            payload = self.client.post(reverse(slug), data, **AJAX).json()
            self.assertTrue(payload["ok"], payload)
            table = payload["comparison"]
            self.assertEqual([row[0] for row in table["rows"]][3:], ["RK45", "DOP853"])
            self.assertEqual(table["rows"][0][4], "0", slug)  # the strategy never exceeds delta
            self.assertEqual(table["rows"][1][4], "0", slug)  # nor the fixed step that has its guarantee
            charts = {c["id"]: c for c in payload["charts"]}
            self.assertEqual(list(charts), ["solution", "stepsize", "localerror"])
            # RK45 and DOP853: a continuous curve and, over it, the step points; the strategy is drawn last
            self.assertEqual([t["series"] for t in charts["solution"]["traces"]],
                             ["fixed_guarantee", "fixed_steps", "rk45", "rk45", "dop853", "dop853", "strategy"])
            self.assertEqual([t["series"] for t in charts["stepsize"]["traces"]],
                             ["fixed_guarantee", "fixed_steps", "rk45", "dop853", "strategy"])
            self.assertEqual(charts["localerror"]["hline"], {"y": 1, "label": "δ_L"})
            self.assertEqual(charts["localerror"]["traces"][-1]["series"], "strategy")
            json.dumps(payload, allow_nan=False)
        plain = self.client.post(reverse("taylorcl"), {**data, "cmp": ""}, **AJAX).json()
        self.assertNotIn("comparison", plain)
        picard = self.client.post(reverse("picardcl"), data, **AJAX).json()  # no tolerance, no comparison
        self.assertTrue(picard["ok"])
        self.assertNotIn("comparison", picard)
        self.assertContains(self.client.get(reverse("taylorcl")), 'name="cmp"')
        self.assertNotContains(self.client.get(reverse("picardcl")), 'name="cmp"')
        self.assertContains(self.client.get("/tr/rkdp/"), "Dormand")

    def test_comparison_for_systems(self):
        for problem in [p for p in PROBLEMS if not p.is_calc and p.family != "scalar"]:
            data = {**sample_data(problem), "cmp": "on", **ALL_METHODS}
            payload = self.client.post(reverse(problem.slug), data, **AJAX).json()
            self.assertTrue(payload["ok"], (problem.slug, payload))
            table = payload["comparison"]
            self.assertEqual(len(table["rows"]), 5, problem.slug)
            self.assertEqual(table["rows"][0][4], "0", problem.slug)  # the strategy never exceeds delta
            self.assertEqual(table["rows"][1][4], "0", problem.slug)  # nor the fixed step that has its guarantee
            self.assertEqual([c["id"] for c in payload["charts"]], ["norm", "phase", "stepsize", "localerror"])
            json.dumps(payload, allow_nan=False)
        self.assertContains(self.client.get(reverse("sisalgocl1")), 'name="cmp"')

    def test_invalid_input(self):
        url = reverse("picardcl")
        data = {**sample_data(PROBLEMS[0]), "f": "__import__('os')", "a": "-1"}
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("f", response.context["form"].errors)
        payload = self.client.post(url, data, **AJAX).json()
        self.assertFalse(payload["ok"])
        self.assertIn("f", payload["errors"])
        self.assertIn("a", payload["errors"])

    def test_computation_error_is_reported(self):
        data = {**sample_data(PROBLEMS[0]), "f": "1/(x-1)", "x0": "1"}
        payload = self.client.post(reverse("picardcl"), data, **AJAX).json()
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["non_field_errors"])

    def test_preview(self):
        url = reverse("preview")
        ok = self.client.get(url, {"problem": "picardcl", "field": "f", "expr": "x^2 - 2*x"}).json()
        self.assertTrue(ok["ok"])
        self.assertIn("x^{2}", ok["latex"])
        bad = self.client.get(url, {"problem": "picardcl", "field": "f", "expr": "x +* 2"}).json()
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["error"])
        phi = self.client.get(url, {"problem": "nonsisalgocl2", "field": "fi1", "expr": "x*y*z"}).json()
        self.assertTrue(phi["ok"])
        self.assertEqual(self.client.get(url, {"problem": "nope", "field": "f", "expr": "x"}).status_code, 404)
        self.assertEqual(self.client.get(url, {"problem": "picardcl", "field": "t0", "expr": "1"}).status_code, 404)

    def test_excel_download_is_open_to_everyone(self):
        problem = next(p for p in PROBLEMS if p.slug == "picardclf")
        data = {**sample_data(problem), "action": "download"}
        response = self.client.post(reverse(problem.slug), data)  # not logged in
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"PK"))  # .xlsx is a zip file
        page = self.client.get(reverse(problem.slug))
        self.assertContains(page, 'value="download"')
        self.assertContains(page, 'id="csv-button"')
        self.assertNotContains(page, "to download results as Excel")

    def test_register_login_logout(self):
        response = self.client.post(
            reverse("register_view"),
            {
                "username": "ayse",
                "first_name": "Ayşe",
                "last_name": "Yılmaz",
                "email": "ayse@example.com",
                "password1": "Very-Strong-123",
                "password2": "Very-Strong-123",
            },
        )
        self.assertRedirects(response, reverse("index"))
        self.assertContains(self.client.get(reverse("index")), "Ayşe")
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)  # GET logout not allowed
        self.assertRedirects(self.client.post(reverse("logout")), reverse("login"), fetch_redirect_response=False)

    def test_register_requires_first_and_last_name(self):
        data = {
            "username": "mehmet",
            "first_name": "",
            "last_name": " ",
            "email": "mehmet@example.com",
            "password1": "Very-Strong-123",
            "password2": "Very-Strong-123",
        }
        response = self.client.post(reverse("register_view"), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("first_name", response.context["form"].errors)
        self.assertIn("last_name", response.context["form"].errors)
        self.assertFalse(get_user_model().objects.filter(username="mehmet").exists())

    def test_example_link_preloads_preset(self):
        problem = next(p for p in PROBLEMS if p.slug == "picardcl")
        preset_id = presets_for(problem)[0]["id"]
        url = reverse("picardcl")
        response = self.client.get(url, {"example": preset_id})
        self.assertEqual(response.context["solver_config"]["initialPreset"], preset_id)
        response = self.client.get(url, {"example": "no-such-example"})
        self.assertIsNone(response.context["solver_config"]["initialPreset"])

    def test_theory_pages_link_to_examples(self):
        for name in ["picard", "hatanalizi", "pihata", "taylor", "sisalgo1", "nonsisalgo1"]:
            response = self.client.get(reverse(name))
            self.assertTrue(response.context["examples"], name)
            self.assertContains(response, "?example=", msg_prefix=name)
            self.assertContains(response, 'class="formula-card is-main', msg_prefix=name)

    def test_sidebar_marks_current_page(self):
        # The table view of a solver highlights its chart view in the menu.
        response = self.client.get(reverse("picardclf"))
        self.assertContains(response, f'href="{reverse("picardcl")}" aria-current="page"')
        self.assertContains(response, 'aria-current="page"', count=2)  # sidebar link + breadcrumb

    def test_about_page_shows_thesis_and_article(self):
        response = self.client.get(reverse("about"))
        self.assertContains(response, "site/docs/ersan-erdem-thesis-2019.pdf")
        self.assertContains(response, "konuralpjournalmath/article/618922")
        self.assertContains(self.client.get("/tr/about/"), "Adım Genişliği Stratejileri İçin Web Uygulaması")
        for event in ("ICMME-2017", "ICMME-2019", "ICMME-2021"):
            self.assertContains(response, event)
        self.assertContains(response, "ali.osman.cibikdiken@karatay.edu.tr")
        tr_about = self.client.get("/tr/about/")
        self.assertContains(tr_about, "KTO Karatay Üniversitesi")
        self.assertContains(tr_about, "Şu an: Doç. Dr., Necmettin Erbakan Üniversitesi")
        self.assertContains(response, "Currently: PhD student")
        self.assertContains(tr_about, "Şu an: Doktora öğrencisi")
        self.assertContains(response, "10.5281/zenodo.24655631")

    def test_css_and_js_carry_a_version(self):
        # Browsers must not keep an old site.css after an update.
        self.assertContains(self.client.get(reverse("picard")), "site/css/site.css?v=")
        self.assertContains(self.client.get(reverse("hatanalizicl")), "site/js/solver.js?v=")

    def test_home_lists_all_strategies(self):
        response = self.client.get(reverse("index"))
        self.assertContains(response, "strategy-card", count=6)
        self.assertContains(response, r"h_{i}=\min\left\{a,\frac{b}{M_{i}}\right\}")

    def test_language_addresses(self):
        # English at the root (old addresses unchanged), Turkish under /tr/.
        self.assertContains(self.client.get("/"), "Start solving")
        self.assertContains(self.client.get("/picardcl/"), "Online Euler method solver")
        self.assertContains(self.client.get("/tr/"), "Çözmeye başla")
        self.assertContains(self.client.get("/tr/picard/"), "Aşağıdaki Cauchy problemini")
        self.assertContains(self.client.get("/tr/picardcl/"), '<html lang="tr"')
        with translation.override("tr"):
            self.assertEqual(reverse("picardcl"), "/tr/picardcl/")
            self.assertEqual(reverse("preview"), "/tr/api/preview/")
        payload = self.client.post("/tr/picardcl/", {**sample_data(PROBLEMS[0]), "a": "0"}, **AJAX).json()
        self.assertIn("0'dan büyük olmalı.", payload["errors"]["a"])
        bad = self.client.get("/tr/api/preview/", {"problem": "picardcl", "field": "f", "expr": "y"}).json()
        self.assertIn("Bilinmeyen ad", bad["error"])

    def test_language_switch_translates_the_address(self):
        response = self.client.post(reverse("set_language"), {"language": "tr", "next": "/hatanalizicl/"})
        self.assertRedirects(response, "/tr/hatanalizicl/", fetch_redirect_response=False)
        response = self.client.post(reverse("set_language"), {"language": "en", "next": "/tr/hatanalizicl/"})
        self.assertRedirects(response, "/hatanalizicl/", fetch_redirect_response=False)


@override_settings(SITE_URL="https://stepsizestrategies.example")
class SeoTests(TestCase):
    def test_head_tags(self):
        html = self.client.get("/hatanalizicl/").content.decode()
        self.assertIn('<link rel="canonical" href="https://stepsizestrategies.example/hatanalizicl/">', html)
        self.assertIn('hreflang="tr" href="https://stepsizestrategies.example/tr/hatanalizicl/"', html)
        self.assertIn('hreflang="x-default" href="https://stepsizestrategies.example/hatanalizicl/"', html)
        self.assertIn('property="og:image" content="https://stepsizestrategies.example/static/site/img/og-image.png"', html)
        self.assertIn("Online Euler method solver", html)
        self.assertNotIn('name="robots"', html)

    def test_table_view_points_to_chart_view(self):
        html = self.client.get("/tr/hatanaliziclf/").content.decode()
        self.assertIn('<link rel="canonical" href="https://stepsizestrategies.example/tr/hatanalizicl/">', html)

    def test_login_and_register_are_noindex(self):
        for url in ("/login/", "/register/", "/tr/login/"):
            self.assertContains(self.client.get(url), '<meta name="robots" content="noindex, follow">')

    def test_structured_data_is_valid_json(self):
        for url, kind in (("/", "WebApplication"), ("/tr/", "WebApplication"), ("/picard/", "TechArticle"), ("/tr/sisalgo1/", "TechArticle")):
            html = self.client.get(url).content.decode()
            blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
            self.assertEqual(len(blocks), 1, url)
            data = json.loads(blocks[0])
            items = data.get("@graph", [data])
            self.assertIn(kind, [item["@type"] for item in items], url)
            for item in items:
                self.assertTrue(item["url"].startswith("https://stepsizestrategies.example/"), url)
            if kind == "WebApplication":  # the home page also names the site for search results
                site = next(item for item in items if item["@type"] == "WebSite")
                self.assertEqual(site["name"], "Step Size Strategies")
                self.assertEqual(site["url"], "https://stepsizestrategies.example/")

    def test_home_title_starts_with_the_site_name(self):
        for url in ("/", "/tr/"):
            html = self.client.get(url).content.decode()
            title = re.search(r"<title>(.*?)</title>", html, re.S).group(1)
            self.assertTrue(title.startswith("Step Size Strategies:"), title)
            self.assertNotIn("· Step Size Strategies", title)
        # other pages keep the site name at the end
        self.assertContains(self.client.get("/picard/"), "Picard Theorem · Step Size Strategies</title>")

    def test_verification_tags(self):
        with self.settings(GOOGLE_SITE_VERIFICATION="abc123", YANDEX_VERIFICATION="y42"):
            html = self.client.get("/").content.decode()
        self.assertIn('<meta name="google-site-verification" content="abc123">', html)
        self.assertIn('<meta name="yandex-verification" content="y42">', html)
        self.assertNotIn("msvalidate.01", html)

    def test_sitemap(self):
        response = self.client.get("/sitemap.xml")
        self.assertEqual(response.status_code, 200)
        xml = response.content.decode()
        for path in ("/", "/tr/", "/picardcl/", "/tr/nonsisalgocl3/", "/tr/about/"):
            self.assertIn(f"<loc>https://testserver{path}</loc>", xml)
        self.assertNotIn("clf", xml)  # table views are duplicates of the chart views
        self.assertNotIn("/login/", xml)
        self.assertIn('hreflang="tr"', xml)
        self.assertIn('hreflang="x-default"', xml)

    def test_robots(self):
        response = self.client.get("/robots.txt")
        self.assertEqual(response["Content-Type"], "text/plain; charset=utf-8")
        text = response.content.decode()
        self.assertIn("Disallow: /admin/", text)
        self.assertIn("Sitemap: https://stepsizestrategies.example/sitemap.xml", text)


class PythonCodeTests(TestCase):
    """The "Python code" box: running it with the package gives exactly the numbers on the page."""

    def _run(self, code):
        scope = {}
        exec(compile(code, "<python code>", "exec"), scope)  # our own generated code, no user text is executed
        return scope["sol"]

    def _check(self, problem, values, label):
        values = {**values, "cmp": "on", **ALL_METHODS} if services.supports_comparison(problem) else values
        payload = self.client.post(reverse(problem.slug), values, **AJAX).json()
        self.assertTrue(payload["ok"], (label, payload))
        self.assertIn("pip install stepsize-strategies", payload["python"])
        scope = {}
        exec(compile(payload["python"].replace("print(", "(lambda *a: None)("), "<python code>", "exec"), scope)
        sol = scope["sol"]
        if "comparison" in payload:  # the box holds the same two fixed-step runs as the table
            rows = payload["comparison"]["rows"]
            self.assertIn("baselines", payload["python"], label)
            self.assertEqual(len(scope["same_guarantee"].h), int(rows[1][1]), label)
            self.assertEqual(len(scope["same_steps"].h), int(rows[2][1]), label)
        else:
            self.assertNotIn("baselines", payload["python"], label)
        keys = [c["key"] for c in payload["columns"]]
        rows = payload["rows"]
        self.assertEqual(sol.steps, len(rows) - 1, label)  # N steps, N + 1 points
        np.testing.assert_array_equal(sol.h, [row[keys.index("hi")] for row in rows[:-1]], err_msg=label)
        if problem.family == "scalar":
            np.testing.assert_array_equal(sol.x, [row[keys.index("xi")] for row in rows], err_msg=label)
        else:
            for j in range(problem.n):
                column = keys.index(f"x{j + 1}ti")
                np.testing.assert_array_equal(sol.x[:, j], [row[column] for row in rows], err_msg=label)

    def test_code_reproduces_every_example(self):
        for problem in [p for p in PROBLEMS if not p.is_calc]:
            self._check(problem, sample_data(problem), problem.slug)
            for preset in presets_for(problem):
                self._check(problem, preset["values"], f"{problem.slug}/{preset['id']}")

    def test_code_box_on_the_page(self):
        page = self.client.get(reverse("hatanalizicl"))
        self.assertContains(page, 'id="result-python"')
        self.assertContains(self.client.get("/tr/hatanalizicl/"), "Python kodu")


class ReportAndCitationTests(TestCase):
    def test_report_data_in_the_result(self):
        problem = next(p for p in PROBLEMS if p.slug == "taylorcl")
        payload = self.client.post(reverse(problem.slug), sample_data(problem), **AJAX).json()
        report = payload["report"]
        self.assertEqual(report["problem"], "x'(t) = t + x")  # the equation; its conditions are a line of their own
        self.assertIn(r"t \in [0,\, 1]", report["conditions"])
        self.assertIn("x(0) = 1", report["conditions"])
        self.assertEqual([p[0] for p in report["params"]], ["a", "b", "h^{*}", r"\delta_{L}", "k"])
        system = next(p for p in PROBLEMS if p.slug == "nonsisalgocl1")
        report = self.client.post(reverse(system.slug), sample_data(system), **AJAX).json()["report"]
        self.assertIn(r"\varphi = \begin{pmatrix}", report["problem"])
        self.assertIn("X(0) = ", report["conditions"])
        self.assertNotIn("X(0) = ", report["problem"])
        page = self.client.get(reverse("taylorcl"))
        self.assertContains(page, 'id="report-button"')
        self.assertContains(page, 'class="report-only report-head"')
        self.assertContains(self.client.get("/tr/taylorcl/"), "Rapor (PDF)")

    def test_citation_box(self):
        response = self.client.get(reverse("about"))
        self.assertContains(response, 'id="cite"')
        self.assertContains(response, "@article{erdem2019web,")
        self.assertContains(response, "pages   = {475--485}")
        self.assertContains(response, "@software{erdem2026stepsize,")
        self.assertContains(response, "doi       = {10.5281/zenodo.24655631}")
        self.assertContains(response, 'data-copy-target="#cite-article-1"')
        self.assertContains(self.client.get("/tr/about/"), "Nasıl atıf yapılır?")

    def test_colab_badges_open_the_demo_notebook(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        url = ("https://colab.research.google.com/github/ersanerdem/step-size-strategy-webapp"
               "/blob/main/notebooks/stepsize_strategies_demo.ipynb")
        for page in (reverse("index"), reverse("about"), "/tr/", "/tr/about/"):
            self.assertContains(self.client.get(page), url)
        self.assertContains(self.client.get(reverse("about")), 'alt="Open in Colab"')
        self.assertIn(url, (root / "README.md").read_text("utf-8"))
        notebook = json.loads((root / "notebooks" / "stepsize_strategies_demo.ipynb").read_text("utf-8"))
        code = [c for c in notebook["cells"] if c["cell_type"] == "code"]
        self.assertIn("pip install stepsize-strategies", "".join(code[0]["source"]))  # Colab lacks the package
        images = [o for c in code for o in c["outputs"] if "image/png" in o.get("data", {})]
        self.assertGreaterEqual(len(images), 7)  # saved with its charts
        self.assertFalse([o for c in code for o in c["outputs"] if o["output_type"] == "error"])

    def test_home_shows_only_the_author(self):
        html = self.client.get(reverse("index")).content.decode()
        self.assertIn('rgba(255,255,255,.7);">Ersan ERDEM</p>', html)
        self.assertNotIn("Ersan ERDEM · Gülnur", html)


class UsageCountTests(TestCase):
    def tearDown(self):
        translation.activate("en")  # a /tr/ request leaves Turkish active for later reverse() calls

    def test_solve_and_download_are_counted(self):
        from .models import UsageCount
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        url = reverse(problem.slug)
        self.client.post(url, sample_data(problem), **AJAX)
        self.client.post("/tr" + url, sample_data(problem), **AJAX)
        self.client.post(url, {**sample_data(problem), "action": "download"})
        counts = {(c.event, c.language): c.count for c in UsageCount.objects.filter(page=problem.slug)}
        self.assertEqual(counts, {("solve", "en"): 1, ("solve", "tr"): 1, ("excel", "en"): 1})

    def test_count_endpoint(self):
        from .models import UsageCount
        url = reverse("count")
        for _ in range(2):
            self.assertEqual(self.client.post(url, {"event": "svg", "page": "taylorcl"}).status_code, 204)
        self.client.post(url, {"event": "cite", "page": "article"})
        self.client.post(url, {"event": "solve", "page": "taylorcl"})  # server-side only
        self.client.post(url, {"event": "svg", "page": "no-such-page"})
        self.client.post(url, {"event": "evil", "page": "taylorcl"})
        self.assertEqual(self.client.get(url).status_code, 405)
        rows = {(c.event, c.page): c.count for c in UsageCount.objects.all()}
        self.assertEqual(rows, {("svg", "taylorcl"): 2, ("cite", "article"): 1})

    def test_count_url_and_goatcounter(self):
        html = self.client.get("/tr/").content.decode()
        self.assertIn('data-count-url="/tr/api/count/"', html)
        self.assertNotIn("goatcounter", html)
        with self.settings(GOATCOUNTER_CODE="stepsizestrategies"):
            html = self.client.get("/").content.decode()
        self.assertIn('data-goatcounter="https://stepsizestrategies.goatcounter.com/count"', html)
        with self.settings(GOATCOUNTER_CODE='x" onload="alert(1)'):
            self.assertNotIn("goatcounter", self.client.get("/").content.decode())

    def test_admin_lists_counts(self):
        get_user_model().objects.create_superuser("admin", "admin@example.com", "S3cure-pass-123")
        self.client.login(username="admin", password="S3cure-pass-123")
        self.assertEqual(self.client.get("/admin/strategies/usagecount/").status_code, 200)


class ReportPageTests(TestCase):
    def tearDown(self):
        translation.activate("en")

    def report_url(self, problem, prefix=""):
        from urllib.parse import urlencode
        return prefix + reverse(problem.slug) + "?" + urlencode({**sample_data(problem), "view": "report"})

    def test_report_page_shows_the_result(self):
        from .models import UsageCount
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        response = self.client.get(self.report_url(problem))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("report-view", html)
        self.assertIn('id="report-print" disabled', html)  # enabled by the script once everything is drawn
        self.assertIn('id="report-inapp"', html)
        self.assertIn('content="noindex, follow"', html)
        config = json.loads(re.search(r'id="solver-config" type="application/json">(.*?)</script>', html).group(1))
        self.assertTrue(config["reportView"])
        self.assertTrue(config["result"]["ok"])
        self.assertEqual(UsageCount.objects.get(event="report", page=problem.slug).count, 1)

    def test_report_page_in_turkish(self):
        problem = next(p for p in PROBLEMS if p.slug == "taylorcl")
        html = self.client.get(self.report_url(problem, "/tr")).content.decode()
        self.assertIn("Yazdır / PDF olarak kaydet", html)
        self.assertIn("Raporu kaydetmek için sayfayı tarayıcıda açın (⋮ → Tarayıcıda aç).", html)

    def test_report_names_the_example_for_every_preset(self):
        from urllib.parse import urlencode
        for problem in PROBLEMS:
            for preset in presets_for(problem):
                url = "/tr" + reverse(problem.slug) + "?" + urlencode({**preset["values"], "view": "report"})
                with self.subTest(problem=problem.slug, preset=preset["id"]):
                    html = self.client.get(url).content.decode()
                    self.assertIn("report-toolbar", html)
                    translation.activate("tr")
                    self.assertIn(escape(str(preset["title"])), html)
                    translation.activate("en")

    def test_report_names_the_example_with_only_the_pages_inputs(self):
        """The browser sends only the page's inputs: no δ_L on the Picard pages, though the shared
        scalar examples have one."""
        from urllib.parse import urlencode
        from .forms import ProblemForm
        for problem in PROBLEMS:
            fields = ProblemForm(problem=problem).fields
            for preset in presets_for(problem):
                sent = {name: value for name, value in preset["values"].items() if name in fields}
                url = reverse(problem.slug) + "?" + urlencode({**sent, "view": "report"})
                with self.subTest(problem=problem.slug, preset=preset["id"]):
                    html = self.client.get(url).content.decode()
                    self.assertIn("report-toolbar", html)
                    self.assertNotIn('<div id="report-example" class="d-none">', html)
                    self.assertIn(escape(str(preset["title"])), html)

    def test_same_number_written_differently_is_still_the_example(self):
        from urllib.parse import urlencode
        problem = next(p for p in PROBLEMS if p.slug == "picardcl")
        preset = next(p for p in presets_for(problem) if p["id"] == "rc")
        values = {**preset["values"], "hp": "1e-5"}
        del values["d"]
        html = self.client.get(reverse(problem.slug) + "?" + urlencode({**values, "view": "report"})).content.decode()
        self.assertIn("RC circuit", html.split('id="report-example"')[1].split("</div>")[0])

    def test_changed_values_are_not_called_an_example(self):
        from urllib.parse import urlencode
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        values = {**presets_for(problem)[1]["values"], "x0": "0.2"}
        html = self.client.get(reverse(problem.slug) + "?" + urlencode({**values, "view": "report"})).content.decode()
        self.assertIn("report-toolbar", html)
        self.assertIn('<div id="report-example" class="d-none">', html)
        self.assertNotIn("Logistic", html.split('id="report-example"')[1].split("</div>")[0])

    def test_invalid_report_inputs_show_the_solver_with_errors(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        response = self.client.get(reverse(problem.slug) + "?view=report&f=x%2B&a=-1")
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn("report-toolbar", html)
        self.assertIn("is-invalid", html)

    def test_solver_page_is_not_a_report(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        html = self.client.get(reverse(problem.slug)).content.decode()
        self.assertNotIn("report-toolbar", html)
        self.assertNotIn("noindex", html)


class ComponentNameTests(TestCase):
    def tearDown(self):
        translation.activate("en")

    def lotka(self):
        problem = next(p for p in PROBLEMS if p.slug == "nonsisalgocl1")
        return problem, next(p for p in presets_for(problem) if p["id"] == "lotka")

    def test_every_system_example_names_all_components(self):
        for problem in PROBLEMS:
            if problem.family == "scalar":
                continue
            for preset in presets_for(problem):
                with self.subTest(problem=problem.slug, preset=preset["id"]):
                    self.assertEqual(len(preset["components"]), problem.n)

    def test_example_components_in_charts_and_table(self):
        problem, preset = self.lotka()
        payload = self.client.post("/tr" + reverse(problem.slug), preset["values"], **AJAX).json()
        components = next(c for c in payload["charts"] if c["id"] == "components")
        self.assertEqual([t["name"] for t in components["traces"]], ["x₁ (x) · av", "x₂ (y) · avcı"])
        columns = {c["key"]: c for c in payload["columns"]}
        self.assertEqual(columns["x1ti"]["note"], "av")
        self.assertEqual(columns["x2ti"]["plain"], "x2(t_i) (y: avcı)")
        self.assertIn(r"\ (y)", columns["x2ti"]["latex"])

    def test_solve_names_the_example_for_the_printed_page(self):
        problem = next(p for p in PROBLEMS if p.slug == "taylorcl")
        preset = next(p for p in presets_for(problem) if p["id"] == "rc")
        payload = self.client.post("/tr" + reverse(problem.slug), preset["values"], **AJAX).json()
        translation.activate("tr")
        self.assertEqual(payload["example"]["title"], str(preset["title"]))
        translation.activate("en")
        changed = self.client.post(reverse(problem.slug), {**preset["values"], "x0": "1"}, **AJAX).json()
        self.assertIsNone(changed["example"])

    def test_changed_values_keep_only_the_symbols(self):
        problem, preset = self.lotka()
        payload = self.client.post(reverse(problem.slug), {**preset["values"], "x11": "3"}, **AJAX).json()
        components = next(c for c in payload["charts"] if c["id"] == "components")
        self.assertEqual([t["name"] for t in components["traces"]], ["x₁ (x)", "x₂ (y)"])
        self.assertEqual({c["key"]: c["note"] for c in payload["columns"]}["x1ti"], "")

    def test_excel_headers_name_the_components(self):
        import io
        from openpyxl import load_workbook
        problem = next(p for p in PROBLEMS if p.slug == "nonsisalgocl3")
        preset = presets_for(problem)[0]
        response = self.client.post(reverse(problem.slug), {**preset["values"], "action": "download"})
        sheet = load_workbook(io.BytesIO(response.content)).active
        headers = [cell.value for cell in sheet[1]]
        self.assertIn("x1(t_i) (x: susceptible)", headers)
        self.assertIn("x4(t_i) (w: recovered)", headers)

    def test_system_page_explains_the_names(self):
        problem = next(p for p in PROBLEMS if p.slug == "sisalgocl3")
        html = self.client.get("/tr" + reverse(problem.slug)).content.decode()
        self.assertIn("Grafik ve tablodaki adlar", html)
        self.assertIn("x₁ = x, x₂ = y, x₃ = z, x₄ = w", html)


class FixedStepComparisonTests(TestCase):
    """The comparison table next to the fixed-step version of the method (same guarantee, same number of steps)."""

    FRAME_EN = ("The safe fixed step was taken from the strategy's own smallest step; without the strategy, "
                "which fixed step guarantees δ_L cannot be known in advance.")
    FRAME_TR = ("Güvenli sabit adım, stratejinin kendi en küçük adımından hesaplandı; strateji olmadan hangi sabit "
                "adımın δ_L'yı garanti ettiği önceden bilinemez.")

    def tearDown(self):
        translation.activate("en")

    def compare(self, problem, values):
        payload = self.client.post(reverse(problem.slug), {**values, "cmp": "on", **ALL_METHODS}, **AJAX).json()
        self.assertTrue(payload["ok"], (problem.slug, payload))
        return payload["comparison"]

    def test_every_example_gets_the_two_fixed_step_rows(self):
        counted = 0
        for problem in [p for p in PROBLEMS if not p.is_calc and services.supports_comparison(p)]:
            for preset in presets_for(problem):
                label = f"{problem.slug}/{preset['id']}"
                table = self.compare(problem, preset["values"])
                method = f"Taylor k = {preset['values']['k']}" if problem.method == "taylor" else "Euler"
                rows = table["rows"]
                names = [r[0] for r in rows]
                self.assertRegex(names[1], r"^Fixed step – same guarantee \(h = [0-9.e-]+\)$", label)
                self.assertRegex(names[2], r"^Fixed step – same step count \(h = [0-9.e-]+\)$", label)
                self.assertEqual([names[0], *names[3:]], [rows[0][0], "RK45", "DOP853"], label)
                self.assertEqual(rows[1][4], "0", label)  # with the strategy's smallest step the bound holds everywhere
                self.assertEqual(rows[2][1], rows[0][1], label)  # as many steps as the strategy took
                self.assertEqual(table["highlight"], [[2, 4]], label)  # the steps above δ_L of the second row are stressed
                self.assertEqual(table["series"], ["strategy", "fixed_guarantee", "fixed_steps", "rk45", "dop853"], label)
                self.assertEqual(table["methods"], ["m_g", "m_s", "m_r", "m_d"], label)
                self.assertTrue(table["summary"].endswith(self.FRAME_EN), label)
                counted += 1
        self.assertEqual(counted, 23)  # every example of a strategy that has a tolerance δ_L

    def test_numbers_of_the_examples_in_the_papers(self):
        logistic = self.compare(next(p for p in PROBLEMS if p.slug == "hatanalizicl"),
                                next(x for x in presets_for(next(p for p in PROBLEMS if p.slug == "hatanalizicl"))
                                     if x["id"] == "logistic")["values"])
        self.assertEqual([logistic["rows"][i][1] for i in (0, 1, 2)], ["366", "437", "366"])
        problem = next(p for p in PROBLEMS if p.slug == "nonsisalgocl1")
        pendulum = self.compare(problem, next(x for x in presets_for(problem) if x["id"] == "pendulum")["values"])
        self.assertEqual([pendulum["rows"][i][1] for i in (0, 1, 2)], ["775", "868", "775"])
        self.assertIn("(10.7% fewer)", pendulum["summary"])

    def test_charts_mark_what_is_above_delta(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        values = next(x for x in presets_for(problem) if x["id"] == "decay")["values"]  # the same steps exceed δ_L here
        payload = self.client.post(reverse(problem.slug), {**values, "cmp": "on", **ALL_METHODS}, **AJAX).json()
        charts = {c["id"]: c for c in payload["charts"]}
        fixed = [t for t in charts["stepsize"]["traces"] if t["series"] in ("fixed_guarantee", "fixed_steps")]
        self.assertEqual([len(t["x"]) for t in fixed], [2, 2])  # a fixed step: one horizontal line
        self.assertTrue(all(t["y"][0] == t["y"][1] for t in fixed))
        self.assertEqual([t["series"] for t in fixed], ["fixed_guarantee", "fixed_steps"])
        red = [t for t in charts["localerror"]["traces"] if t.get("flag") == "exceed"]
        self.assertEqual(len(red), 1)
        self.assertEqual(len(red[0]["x"]), int(payload["comparison"]["rows"][2][4]) + sum(
            int(payload["comparison"]["rows"][i][4]) for i in (0, 1, 3, 4)))
        self.assertTrue(all(v > 1 for v in red[0]["y"]))
        self.assertEqual(set(red[0]["text"]), {payload["comparison"]["rows"][2][0]})
        solution = {t["name"]: t for t in charts["solution"]["traces"]}
        thin = [solution[r[0]] for r in payload["comparison"]["rows"][1:3]]  # the fixed steps are in the solution chart too
        self.assertTrue(all(t["thin"] and t["mode"] == "lines" for t in thin))
        self.assertEqual([t["series"] for t in thin], ["fixed_guarantee", "fixed_steps"])

    def runs(self, strategy, fixed, same, above_same=0, above_fixed=0):
        def run(steps, above, slot):
            return {"fixed": slot != 0, "h": [0.1] * steps, "ratio": [2.0] * above + [0.5] * (steps - above), "slot": slot, "h_fixed": 0.027}
        return [run(strategy, 0, 0), run(fixed, above_fixed, 3), run(same, above_same, 4)]

    def test_summary_sentence_is_honest(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        data = {"k": 2}
        fewer = services.fixed_step_summary(problem, data, self.runs(5, 6, 5))
        self.assertIn("Fixed-step Euler would give the same guarantee with h = 0.0270 in 6 steps; the strategy took 5 steps (16.7% fewer).", fewer)
        self.assertIn("With the same number of steps, the local error of the fixed step did not exceed δ_L either.", fewer)
        self.assertNotIn("exceeded", fewer)  # it does not say "exceeded" when nothing was
        self.assertTrue(fewer.endswith(self.FRAME_EN))
        more = services.fixed_step_summary(problem, data, self.runs(12, 10, 12))
        self.assertIn("the strategy took 12 steps (20.0% more)", more)  # more steps than the fixed step: said as well
        same = services.fixed_step_summary(problem, data, self.runs(10, 10, 10))
        self.assertIn("(the same number)", same)
        one = services.fixed_step_summary(problem, data, self.runs(5, 6, 5, above_same=1))
        self.assertIn("exceeded δ_L in 1 step.", one)
        many = services.fixed_step_summary(problem, data, self.runs(5, 6, 5, above_same=3))
        self.assertIn("exceeded δ_L in 3 steps.", many)
        self.assertNotIn("either", many)
        broken = services.fixed_step_summary(problem, data, self.runs(5, 6, 5, above_fixed=2))
        self.assertIn("exceeds δ_L in 2 of them", broken)  # the smallest step did not hold the bound: not called a guarantee
        self.assertNotIn("would give", broken)

    def test_summary_no_longer_repeats_the_users_step(self):
        """The sentence about the user's own h is in the lesson box now, not under the table."""
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        mine = {**self.runs(5, 6, 5)[0], "slot": 5, "h": [0.05] * 20, "h_fixed": 0.05, "ratio": [2.0] * 12 + [0.5] * 8}
        text = services.fixed_step_summary(problem, {}, [*self.runs(5, 6, 5), mine])
        self.assertNotIn("With your chosen", text)
        self.assertTrue(text.endswith(self.FRAME_EN))

    def test_summary_sentence_in_turkish(self):
        problem = next(p for p in PROBLEMS if p.slug == "taylorcl")
        with translation.override("tr"):
            text = services.fixed_step_summary(problem, {"k": 3}, self.runs(5, 6, 5, above_same=3))
            none = services.fixed_step_summary(problem, {"k": 3}, self.runs(5, 6, 5))
        self.assertIn("Aynı garantiyi sabit adımlı Taylor (k = 3) h = 0,0270 ile 6 adımda sağlardı; strateji 5 adım attı (%16,7 daha az).", text)
        self.assertIn("Aynı adım sayısıyla sabit adımda 3 adımda yerel hata δ_L'yı aştı.", text)
        self.assertTrue(text.endswith(self.FRAME_TR))
        self.assertIn("Aynı adım sayısıyla sabit adımda da δ_L aşılmadı.", none)
        self.assertNotIn("aştı", none)

    def test_a_fixed_step_that_needs_too_many_steps_is_left_out_and_named(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        values = {"f": "t+x", "t0": "0", "x0": "1", "a": "1", "b": "1", "hp": "0", "d": "1e-3", "cmp": "on", **ALL_METHODS}
        with mock.patch.object(services, "FIXED_MAX_STEPS", 10):
            payload = self.client.post(reverse(problem.slug), values, **AJAX).json()
        table = payload["comparison"]
        self.assertEqual([r[0] for r in table["rows"]][1:], ["RK45", "DOP853"])
        self.assertEqual(len([n for n in table["notes"] if n.startswith("Fixed step")]), 2)
        self.assertEqual(table["summary"], "")  # no fixed step could be made: nothing to say about it


class UserStepTests(TestCase):
    """The optional fixed step of the user's own in the comparison."""

    problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")

    def tearDown(self):
        translation.activate("en")

    def values(self, **extra):
        preset = next(x for x in presets_for(self.problem) if x["id"] == "decay")["values"]
        return {**preset, "cmp": "on", **ALL_METHODS, **extra}

    def post(self, **extra):
        return self.client.post(reverse(self.problem.slug), self.values(**extra), **AJAX).json()

    def test_empty_step_changes_nothing(self):
        without, empty = self.post(), self.post(hu="")
        for payload in (without, empty):
            self.assertEqual(len(payload["comparison"]["rows"]), 5)
        self.assertEqual([r[:3] for r in without["comparison"]["rows"]], [r[:3] for r in empty["comparison"]["rows"]])
        self.assertEqual(without["comparison"]["summary"], empty["comparison"]["summary"])
        self.assertEqual(without["python"], empty["python"])
        self.assertNotIn("h_user", empty["python"])

    def test_decay_with_h_005_and_h_001(self):
        for h, steps in (("0.05", 200), ("0.01", 1000)):
            payload = self.post(hu=h)
            table = payload["comparison"]
            rows = table["rows"]
            self.assertEqual(len(rows), 6)
            self.assertEqual(rows[3][0], "Fixed step – your h")
            self.assertEqual(rows[3][1], str(steps))
            self.assertEqual(table["series"], ["strategy", "fixed_guarantee", "fixed_steps", "fixed_user", "rk45", "dop853"])
            self.assertEqual(table["methods"], ["m_g", "m_s", "m_u", "m_r", "m_d"])
            self.assertNotIn("With your chosen", table["summary"])
            self.assertTrue(table["summary"].endswith(FixedStepComparisonTests.FRAME_EN))
            charts = {c["id"]: c for c in payload["charts"]}
            user = [t for t in charts["stepsize"]["traces"] if t["series"] == "fixed_user"][0]
            self.assertEqual(user["y"], [float(h)] * 2)
            self.assertIn(user["name"], [t["name"] for t in charts["solution"]["traces"]])
            self.assertIn("h_user = " + h, payload["python"])
            self.assertIn("your_step = sss.baselines.euler(", payload["python"])
            self.assertTrue(payload["python"].startswith(self.post()["python"].split("\n# Fixed-step comparison")[0]))

    def test_the_limit_itself_is_accepted(self):
        limit = 100_000
        for steps in (limit, limit + 1):
            payload = self.post(hu=repr(10 / steps))  # a = 10: rounding noise may make it a hair over the limit
            self.assertEqual(payload["ok"], steps == limit, steps)
            if payload["ok"]:
                self.assertEqual(payload["comparison"]["rows"][3][1], str(limit))
                self.assertEqual(payload["comparison"]["notes"], [])

    def test_users_step_is_in_the_python_code_for_taylor_and_systems(self):
        taylor = next(p for p in PROBLEMS if p.slug == "taylorcl")
        values = {**next(x for x in presets_for(taylor))["values"], "cmp": "on", **ALL_METHODS, "hu": "0.1"}
        code = self.client.post(reverse("taylorcl"), values, **AJAX).json()["python"]
        self.assertIn("your_step = sss.baselines.taylor(", code)
        system = next(p for p in PROBLEMS if p.slug == "nonsisalgocl1")
        values = {**next(x for x in presets_for(system))["values"], "cmp": "on", **ALL_METHODS, "hu": "0.01"}
        payload = self.client.post(reverse(system.slug), values, **AJAX).json()
        self.assertEqual(len(payload["comparison"]["rows"]), 6)
        self.assertIn("your_step = sss.baselines.euler(A=A, phi=phi, x0=x0,", payload["python"])

    def test_wrong_steps_are_refused_under_the_field(self):
        cases = {"0": "Must be greater than 0.", "-0.1": "Must be greater than 0.",
                 "abc": None, "50": "must not be longer than the interval", "1e-9": "at most 100 000 are allowed"}
        for value, message in cases.items():
            payload = self.post(hu=value)
            self.assertFalse(payload["ok"], value)
            self.assertIn("hu", payload["errors"], value)
            if message:
                self.assertIn(message, payload["errors"]["hu"][0], value)
        self.assertEqual(self.post(hu="0,05")["comparison"]["rows"][3][1], "200")  # a decimal comma is fine

    def test_step_travels_in_the_report_address_and_the_form(self):
        page = self.client.get(reverse(self.problem.slug), {**self.values(hu="0.05"), "view": "report"})
        self.assertContains(page, 'value="0.05"')
        self.assertContains(page, "your h = 0.0500")
        html = self.client.get(reverse(self.problem.slug)).content.decode()
        self.assertIn("Your fixed step h (optional)", html)
        with translation.override("tr"):
            tr = self.client.get(reverse(self.problem.slug)).content.decode()
        self.assertIn("Kendi sabit adımın h (isteğe bağlı)", tr)


class MethodSelectionTests(TestCase):
    """Which methods of the comparison are shown: the strategy always, the rest as ticked."""

    problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")

    def tearDown(self):
        translation.activate("en")

    def values(self, **extra):
        preset = next(x for x in presets_for(self.problem) if x["id"] == "decay")["values"]
        return {**preset, "cmp": "on", **extra}

    def post(self, **extra):
        payload = self.client.post(reverse(self.problem.slug), self.values(**extra), **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        return payload

    def names(self, payload):
        return [r[0].split(" (")[0] for r in payload["comparison"]["rows"]]

    def test_default_is_the_fixed_step_with_the_same_guarantee_and_rk45(self):
        payload = self.post()  # no choice made: an old link, a plain post
        self.assertEqual(self.names(payload), ["Error analysis", "Fixed step – same guarantee", "Fixed step – same step count", "RK45"])
        self.assertIn("same guarantee", payload["comparison"]["rows"][1][0])
        self.assertTrue(payload["comparison"]["summary"].endswith(FixedStepComparisonTests.FRAME_EN))
        self.assertIn("With the same number of steps", payload["comparison"]["summary"])

    def test_only_the_ticked_methods_are_shown_everywhere(self):
        payload = self.post(msel="1", m_s="on", m_d="on")
        table = payload["comparison"]
        self.assertEqual(self.names(payload), ["Error analysis", "Fixed step – same step count", "DOP853"])
        self.assertEqual(table["series"], ["strategy", "fixed_steps", "dop853"])
        self.assertEqual(table["methods"], ["m_s", "m_d"])
        self.assertEqual(table["highlight"], [[1, 4]])
        self.assertIn("same step count", table["rows"][1][0])
        self.assertIn("With the same number of steps", table["summary"])
        self.assertNotIn("same guarantee", table["summary"])
        self.assertNotIn("safe fixed step", table["summary"])  # there is no safe fixed step in the table
        shown = {t["series"] for c in payload["charts"] for t in c["traces"] if t.get("flag") != "exceed"}
        self.assertEqual(shown, {"strategy", "dop853", "fixed_steps", "exact"})  # the example has a closed-form solution
        self.assertIn("same_steps = ", payload["python"])
        self.assertNotIn("same_guarantee", payload["python"])
        self.assertNotIn("h_safe", payload["python"])

    def test_nothing_ticked_shows_only_the_strategy_and_no_sentence(self):
        payload = self.post(msel="1")
        table = payload["comparison"]
        self.assertEqual(len(table["rows"]), 1)
        self.assertEqual(table["summary"], "")
        self.assertEqual(table["series"], ["strategy"])
        self.assertEqual(table["methods"], [])
        self.assertEqual({t["series"] for c in payload["charts"] for t in c["traces"]}, {"strategy", "exact"})
        self.assertNotIn("Fixed-step comparison", payload["python"])
        self.assertEqual(payload["python"], self.client.post(reverse(self.problem.slug), self.values(cmp=""), **AJAX).json()["python"])

    def test_users_own_step_needs_both_the_tick_and_a_step(self):
        self.assertEqual(len(self.post(msel="1", m_u="on")["comparison"]["rows"]), 1)  # ticked, no step: nothing
        self.assertEqual(len(self.post(msel="1", hu="0.05")["comparison"]["rows"]), 1)  # a step, not ticked: nothing
        both = self.post(msel="1", m_u="on", hu="0.05")
        self.assertEqual(len(both["comparison"]["rows"]), 2)
        self.assertIn("h_user = 0.05", both["python"])
        self.assertEqual(len(self.post(hu="0.05")["comparison"]["rows"]), 5)  # no choice made: the step is compared too

    def test_choice_travels_in_the_address_of_the_report(self):
        report = self.client.get(reverse(self.problem.slug), {**self.values(msel="1", m_s="on"), "view": "report"})
        self.assertEqual(self.names({"comparison": {"rows": []}}), [])
        html = report.content.decode()
        self.assertIn("same number of steps", html)
        self.assertNotIn("same guarantee, h", html)
        for name in ("m_g", "m_s", "m_u", "m_r", "m_d"):
            self.assertIn(f'name="{name}"', html)
        self.assertRegex(html, r'name="m_s"[^>]*checked')
        self.assertNotRegex(html, r'name="m_r"[^>]*checked')
        self.assertIn('name="msel"', html)

    def test_page_offers_the_five_methods_with_the_defaults_ticked(self):
        html = self.client.get(reverse(self.problem.slug)).content.decode()
        self.assertRegex(html, r'name="m_g"[^>]*checked')
        self.assertRegex(html, r'name="m_r"[^>]*checked')
        self.assertRegex(html, r'name="m_s"[^>]*checked')
        self.assertNotRegex(html, r'name="m_d"[^>]*checked')
        self.assertRegex(html, r'name="m_u"[^>]*disabled')  # until a step is entered
        for label in ("Fixed step (same guarantee)", "Fixed step (same number of steps)", "Fixed step (my own h)", "DOP853"):
            self.assertIn(label, html)
        with translation.override("tr"):
            tr = self.client.get(reverse(self.problem.slug)).content.decode()
        self.assertIn("Sabit adım (aynı garanti)", tr)
        self.assertIn("Sabit adım (kendi h&#x27;m)", tr)


class ReportComparisonLayoutTests(TestCase):
    """The printed comparison: short headings (explained under the table), a labelled parameter line."""

    def setUp(self):
        self.problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        self.values = {**next(x for x in presets_for(self.problem) if x["id"] == "logistic")["values"], "cmp": "on"}

    def tearDown(self):
        translation.activate("en")

    def test_headings_are_short_and_the_note_explains_them(self):
        table = self.client.post(reverse("hatanalizicl"), self.values, **AJAX).json()["comparison"]
        self.assertEqual(table["columns"], ["Method", "Steps", "Evaluations", "Max. LE / δ_L", "Steps > δ_L", "Time",
                                            "Final error"])  # the logistic example has an exact solution
        self.assertIn("Max. LE / δ_L: the largest local error of a step, divided by δ_L.", table["note"])
        self.assertIn("Steps > δ_L: steps whose local error is above δ_L.", table["note"])
        tr = self.client.post("/tr/hatanalizicl/", self.values, **AJAX).json()["comparison"]
        self.assertEqual(tr["columns"], ["Yöntem", "Adım sayısı", "Değerlendirme", "En büyük YH / δ_L", "δ_L'yı aşan", "Süre",
                                         "Son hata"])
        self.assertIn("δ_L'yı aşan: yerel hatası δ_L'dan büyük olan adım sayısı.", tr["note"])

    def test_parameters_are_a_table_with_four_columns(self):
        for prefix, headers in (("", ("Symbol", "Value", "Meaning", "In this model")), ("/tr", None)):
            page = self.client.get(f"{prefix}/hatanalizicl/?" + urlencode({**self.values, "view": "report"}))
            self.assertContains(page, 'id="report-param-table"')
            if headers:
                for header in headers:
                    self.assertContains(page, f"<th>{header}</th>", html=False) if header != "In this model" else self.assertContains(page, "In this model")

    def test_steps_table_is_6_plus_6_for_one_equation(self):
        js = (Path(__file__).resolve().parent / "static" / "site" / "js" / "solver.js").read_text("utf-8")
        self.assertIn('var REPORT_STEPS = config.family === "scalar" ? 6 : 8;', js)
        page = self.client.get("/hatanalizicl/?" + urlencode({**self.values, "view": "report"}))
        config = json.loads(re.search(r'id="solver-config" type="application/json">(.*?)</script>', page.content.decode()).group(1))
        self.assertEqual(config["family"], "scalar")

    def test_comparison_names_stay_on_one_line_in_the_report(self):
        css = (Path(__file__).resolve().parent / "static" / "site" / "css" / "site.css").read_text("utf-8")
        printed = css[css.rindex("Comparison table in the report"):]
        self.assertIn(".compare-table th, .compare-table td { white-space: nowrap;", printed)
        self.assertIn(".report-view .compare-table th, .report-view .compare-table td { white-space: nowrap;", printed)


class TaylorOrderNoteTests(TestCase):
    """The site computes the orders 1-4 and says where orders 5-8 are."""

    NOTE_EN = "This site computes orders 1–4. For orders 5–8, use the stepsize-strategies Python package."
    NOTE_TR = "Bu sitede 1–4. mertebeler hesaplanır. 5–8. mertebeler için stepsize-strategies Python paketini kullanın."

    def setUp(self):
        translation.activate("en")

    def tearDown(self):
        translation.activate("en")

    def test_note_under_the_order_field_with_the_colab_link(self):
        for prefix, note, link in (("", self.NOTE_EN, "Try in Colab"), ("/tr", self.NOTE_TR, "Colab'da dene")):
            page = self.client.get(prefix + reverse("taylorcl"))
            html = page.content.decode()
            self.assertContains(page, note)
            order = html.index('name="k"')
            self.assertLess(order, html.index('id="taylor-order-note"'))  # right after the fields
            self.assertIn(colab.BLANK_URL, html[html.index('id="taylor-order-note"'):])
            self.assertIn(link, html[html.index('id="taylor-order-note"'):html.index('name="cmp"')])

    def test_only_the_taylor_solver_has_it_and_the_orders_stay_1_to_4(self):
        self.assertNotContains(self.client.get(reverse("hatanalizicl")), "taylor-order-note")
        self.assertNotContains(self.client.get(reverse("sisalgocl1")), "taylor-order-note")
        html = self.client.get(reverse("taylorcl")).content.decode()
        options = re.findall(r'<option value="(\d+)"', html)
        self.assertEqual(options, ["1", "2", "3", "4"])

    def test_theory_page_says_it_in_one_sentence(self):
        english = reverse("taylor")
        translation.activate("en")
        self.assertContains(self.client.get(english), "This site computes orders 1–4; for orders 5–8, use the")
        translation.activate("en")
        self.assertContains(self.client.get("/tr" + english),
                            "Bu sitede 1–4. mertebeler hesaplanır; 5–8. mertebeler için")


class PresetTests(TestCase):
    """Every ready-made example must solve without errors on its page."""

    def test_every_preset_solves(self):
        for problem in [p for p in PROBLEMS if not p.is_calc]:
            presets = presets_for(problem)
            self.assertTrue(presets, problem.slug)
            for preset in presets:
                payload = self.client.post(reverse(problem.slug), preset["values"], **AJAX).json()
                self.assertTrue(payload.get("ok"), (problem.slug, preset["id"], payload))
                if problem.method != "pi":  # the combined strategy may legitimately stop early
                    self.assertIsNone(payload["notice"], (problem.slug, preset["id"], payload["notice"]))


class PresetStoryTests(TestCase):
    """#8: every example is a model with a story, and the report explains it."""

    FIELDS = ("story", "ic_meaning")

    def all_presets(self):
        return [(p, preset) for p in PROBLEMS if not p.is_calc for preset in presets_json(p)]

    def test_every_preset_has_the_new_fields_in_both_languages(self):
        for language in ("en", "tr"):
            with translation.override(language):
                for problem, preset in self.all_presets():
                    where = (language, problem.slug, preset["id"])
                    for key in self.FIELDS:
                        self.assertTrue(preset[key].strip(), where + (key,))
                    self.assertGreaterEqual(len(preset["variables"]), 2, where)
                    for variable in preset["variables"]:
                        self.assertTrue(variable["symbol"] and variable["meaning"] and variable["unit"], where)
                    self.assertEqual(set(preset["param_meaning"]), {"a", "b", "d"}, where)
                    self.assertTrue(all(preset["param_meaning"].values()), where)
        with translation.override("tr"):  # translated, not left in English
            preset = next(p for p in presets_json(PROBLEMS_BY_SLUG["hatanalizicl"]) if p["id"] == "rc")
            self.assertNotIn("capacitor", preset["story"])
            self.assertIn("kondansat", preset["story"].lower())

    def test_report_has_model_parameter_table_and_first_step(self):
        problem = PROBLEMS_BY_SLUG["hatanalizicl"]
        preset = next(p for p in presets_json(problem) if p["id"] == "rc")
        payload = self.client.post(reverse(problem.slug), preset["values"], **AJAX).json()
        self.assertEqual(payload["example"]["story"], preset["story"])
        report = payload["report"]
        self.assertEqual(report["model"]["ic_meaning"], preset["ic_meaning"])
        symbols = [row["symbol"] for row in report["param_table"]]
        self.assertEqual(symbols, ["t_{0}", "a", "b", "h^{*}", r"\delta_{L}"])
        self.assertTrue(all(row["meaning"] and row["model"] for row in report["param_table"]))
        self.assertIn("377 steps", report["interpretation"])
        page = self.client.get(reverse(problem.slug)).content.decode()
        for marker in ('id="report-example"', 'id="report-param-table"', 'id="report-first-step"'):
            self.assertIn(marker, page)

    def test_first_step_box_matches_the_numbers_of_the_run(self):
        problem = PROBLEMS_BY_SLUG["hatanalizicl"]
        preset = next(p for p in presets_json(problem) if p["id"] == "rc")
        form = ProblemForm(preset["values"], problem=problem)
        self.assertTrue(form.is_valid())
        result, payload = services.run(problem, form.cleaned_data, legacy=False, max_steps=5000, example=preset)
        lines = payload["report"]["first_step"]["lines"]
        h0 = result.h[0]
        self.assertIn(services._tex(h0), lines[-1])  # the h0 of the box is the first step of the solution ...
        self.assertAlmostEqual(payload["rows"][0][1], h0)  # ... and the h0 of the table
        m0 = 2 * form.cleaned_data["d"] / h0 ** 2
        self.assertIn(services._tex(m0), lines[1])
        self.assertAlmostEqual(h0, math.sqrt(2 * 0.001 / m0))
        self.assertAlmostEqual(h0, 0.02878, places=5)

    def test_own_problem_has_no_model_but_a_parameter_table(self):
        problem = PROBLEMS_BY_SLUG["hatanalizicl"]
        values = dict(next(p for p in presets_json(problem) if p["id"] == "rc")["values"], b="2")
        report = self.client.post(reverse(problem.slug), values, **AJAX).json()["report"]
        self.assertNotIn("model", report)
        self.assertTrue(all(row["meaning"] and not row["model"] for row in report["param_table"]))

    def test_interface_uses_delta_l_not_delta(self):
        bare = re.compile("δ(?!_L)")
        for slug in ("hatanalizicl", "taylorcl", "sisalgocl1", "nonsisalgocl1"):
            for language in ("en", "tr"):
                with translation.override(language):
                    html = self.client.get(reverse(slug), HTTP_ACCEPT_LANGUAGE=language).content.decode()
                    self.assertIsNone(bare.search(html), (slug, language, bare.search(html) and html[bare.search(html).start() - 40:bare.search(html).start() + 20]))
        source = (Path(__file__).resolve().parent / "static/site/js/solver.js").read_text("utf-8")
        self.assertIsNone(bare.search(source))


NOTEBOOKS = Path(__file__).resolve().parent.parent / "notebooks"


def _code_cells(notebook: dict) -> list[tuple[str, str]]:
    return [(c["metadata"]["id"], "".join(c["source"])) for c in notebook["cells"] if c["cell_type"] == "code"]


class ColabNotebookTests(TestCase):
    """notebooks/ornekler.ipynb and the "Colab" button of the "Python code" box."""

    @classmethod
    def examples(cls):
        return [(p, preset) for p in colab.example_problems() for preset in presets_for(p)]

    def test_committed_examples_notebook_is_up_to_date(self):
        # python scripts/build_examples_notebook.py rewrites it from the site's own code generator
        committed = json.loads((NOTEBOOKS / "ornekler.ipynb").read_text("utf-8"))
        self.assertEqual(_code_cells(committed), _code_cells(colab.examples_notebook()))

    def test_every_strategy_and_example_has_a_cell(self):
        ids = [cid for cid, _src in _code_cells(colab.examples_notebook())]
        self.assertEqual(ids[0], "kurulum")
        self.assertEqual(len(ids), len(set(ids)))
        expected = [colab.cell_id(p, preset["id"]) for p, preset in self.examples()]
        self.assertEqual(ids[1:], expected)
        self.assertEqual(len(expected), 33)
        self.assertIn("taylor-logistic", expected)
        self.assertIn("nonlinear3-sir", expected)

    def test_a_cell_gives_the_numbers_of_the_site(self):
        cells = dict(_code_cells(colab.examples_notebook()))
        self.assertEqual(cells["kurulum"], "!pip install stepsize-strategies")
        for problem, preset in self.examples():
            with self.subTest(cell=colab.cell_id(problem, preset["id"])):
                source = cells[colab.cell_id(problem, preset["id"])]
                self.assertTrue(source.endswith("\n\nsol.plot()"))
                site = services.python_code(problem, colab.preset_data(problem, preset), legacy=False)
                self.assertTrue(source.startswith(site.rstrip("\n")))  # the box of the site, word for word
                scope = {}
                with contextlib.redirect_stdout(io.StringIO()):
                    exec(source.removesuffix("sol.plot()"), scope)  # matplotlib is not needed for the numbers
                shown = services.solve(problem, colab.preset_data(problem, preset), legacy=False, max_steps=5000)
                sol = scope["sol"]
                self.assertEqual(len(sol.h), len(shown.h))
                last = shown.x[-1] if problem.family == "scalar" else [c[-1] for c in shown.comps]
                np.testing.assert_allclose(sol.x[-1], last, rtol=1e-12)

    def test_example_result_points_to_its_cell_and_a_changed_one_does_not(self):
        problem = next(p for p in PROBLEMS if p.slug == "taylorcl")
        preset = presets_for(problem)[1]
        data = dict(preset["values"])
        payload = self.client.post(reverse(problem.slug), data, **AJAX).json()
        self.assertEqual(payload["colab"], colab.EXAMPLES_URL + "#scrollTo=taylor-logistic")
        data["a"] = "7"
        self.assertIsNone(self.client.post(reverse(problem.slug), data, **AJAX).json()["colab"])

    def test_blank_notebook(self):
        committed = json.loads((NOTEBOOKS / "bos.ipynb").read_text("utf-8"))
        self.assertEqual(_code_cells(committed), _code_cells(colab.blank_notebook()))
        cells = _code_cells(committed)
        self.assertEqual(cells[0][1], "!pip install stepsize-strategies")
        self.assertEqual(len(cells), 2)  # the second cell is the one the visitor pastes into

    def test_notebook_download_holds_the_entered_problem(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        data = {**sample_data(problem), "f": "cos(t) - 3*x", "action": "notebook"}
        response = self.client.post(reverse(problem.slug), data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/x-ipynb+json", response["Content-Type"])
        self.assertIn("hatanalizicl.ipynb", response["Content-Disposition"])
        notebook = json.loads(response.content)
        self.assertEqual(notebook["nbformat"], 4)
        source = "".join(notebook["cells"][-1]["source"])
        self.assertIn('"cos(t) - 3*x"', source)  # the formula as it was typed
        self.assertTrue(source.endswith("sol.plot()"))
        self.assertEqual("".join(notebook["cells"][1]["source"]), "!pip install stepsize-strategies")
        compile(source.removesuffix("sol.plot()"), "<notebook>", "exec")
        # an invalid problem gives the page with the error, not a notebook
        bad = self.client.post(reverse(problem.slug), {**data, "f": "__import__('os')"})
        self.assertNotIn("ipynb", bad.get("Content-Disposition", ""))

    def test_solver_page_has_the_colab_button(self):
        page = self.client.get(reverse("hatanalizicl"))
        self.assertContains(page, 'id="colab-open"')
        self.assertContains(page, 'name="action" value="notebook"')
        self.assertContains(page, colab.BLANK_URL)
        tr = self.client.get("/tr/hatanalizicl/")
        self.assertContains(tr, "Colab'da dene")
        self.assertContains(tr, ".ipynb indir")
        self.assertContains(tr, "colabCopied")  # the note travels in the JSON of the page (ASCII-escaped)
        with translation.override("tr"):
            self.assertIn("ikinci hücreye yapıştırıp çalıştır", gettext("Code copied. In Colab paste it into the second cell and run."))


class PrintFrameTests(TestCase):
    """The printed report must not carry the browser's header and footer (address, date, page number)."""

    def test_print_css_removes_the_browser_header_and_footer(self):
        from pathlib import Path
        css = (Path(__file__).resolve().parent / "static" / "site" / "css" / "site.css").read_text("utf-8")
        printed = css[css.index("@media print"):]
        self.assertIn("@page { size: A4; margin: 0; }", printed)  # Chrome and Edge print no header/footer then
        self.assertIn("padding: 15mm 15mm !important", css)  # the margin moved to the report
        self.assertIn("position: fixed", css[css.index(".report-foot"):])  # the site's own footer, on every page

    def test_report_has_the_site_footer_and_the_print_hint(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        query = urlencode(sample_data(problem))
        page = self.client.get(f"/hatanalizicl/?view=report&{query}")
        self.assertContains(page, 'class="report-only report-foot"')
        self.assertContains(page, "stepsizestrategies.pythonanywhere.com")
        self.assertNotContains(page, "Cite:")  # the footer has no citation: "How to cite" is right above it
        self.assertNotContains(page, "report-site")  # no address line above the title
        self.assertContains(page, 'id="report-url" hidden')  # kept for the "Copy the link" button, never printed
        self.assertContains(page, "turn off “Headers and footers”")
        tr = self.client.get(f"/tr/hatanalizicl/?view=report&{query}")
        self.assertContains(tr, "Üstbilgi ve altbilgi")



class DenseCurveTests(TestCase):
    """RK45 and DOP853 are drawn as continuous curves (SciPy's dense output), their step points as markers."""

    def post(self, slug, **extra):
        problem = next(p for p in PROBLEMS if p.slug == slug)
        data = {**sample_data(problem), "cmp": "on", "msel": "1", "m_r": "on", "m_d": "on", **extra}
        if problem.family == "scalar":
            data.update({"f": "-2*t*x", "x0": "1", "a": "2", "hp": "0", "d": "1e-4"})
        payload = self.client.post(reverse(slug), data, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        return {c["id"]: c for c in payload["charts"]}

    def check(self, chart, name):
        traces = [t for t in chart["traces"] if t["name"] == name]
        curve = [t for t in traces if t["mode"] == "lines"][0]
        points = [t for t in traces if t["mode"] == "markers"][0]
        self.assertEqual(len(curve["x"]), numerics.DENSE_POINTS)  # a tight grid, not the few step points
        self.assertEqual(len(curve["y"]), numerics.DENSE_POINTS)
        self.assertTrue(curve["thin"])
        self.assertLess(len(points["x"]), 60)  # the step points of the run
        self.assertIs(points["showlegend"], False)  # one legend entry for the curve and its points
        self.assertEqual(points["legendgroup"], curve["legendgroup"])
        self.assertEqual(points["series"], curve["series"])
        return curve, points

    def test_scalar_solution_chart(self):
        charts = self.post("hatanalizicl")
        for name in ("RK45", "DOP853"):
            curve, points = self.check(charts["solution"], name)
            self.assertAlmostEqual(curve["y"][0], 1.0)
            self.assertAlmostEqual(curve["x"][-1], 2.0)
            self.assertAlmostEqual(curve["y"][-1], math.exp(-4), places=3)  # the curve follows x = exp(-t^2)
            self.assertEqual(points["x"][0], 0.0)
        # the step size chart is unchanged: one trace per run, the steps themselves
        self.assertEqual([t["name"] for t in charts["stepsize"]["traces"]].count("RK45"), 1)

    def test_system_norm_and_phase_charts(self):
        charts = self.post("sisalgocl1")
        for chart_id in ("norm", "phase"):
            for name in ("RK45", "DOP853"):
                self.check(charts[chart_id], name)

    def test_dense_output_adds_no_evaluations(self):
        f = lambda t, x: -2 * t * x
        run = numerics.solve_reference("RK45", f, t0=0, x0=1, a=2, delta=1e-4)
        self.assertEqual(len(run.dense_t), numerics.DENSE_POINTS)
        calls = []
        numerics.solve_reference("RK45", lambda t, x: calls.append(1) or -2 * t * x, t0=0, x0=1, a=2, delta=1e-4)
        self.assertEqual(run.nfev, len(calls))  # drawing the curve evaluates nothing more
        self.assertEqual((run.dense_t[0], run.dense_t[-1]), (run.t[0], run.t[-1]))


class PaletteTests(TestCase):
    """One palette for every chart, the report and the comparison table (strategies/palette.json)."""

    @staticmethod
    def rgb(colour):
        return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))

    @classmethod
    def contrast(cls, a, b):
        def luminance(c):
            f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            r, g, bl = (f(v) for v in cls.rgb(c))
            return 0.2126 * r + 0.7152 * g + 0.0722 * bl
        hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
        return (hi + 0.05) / (lo + 0.05)

    @classmethod
    def hue(cls, colour):
        import colorsys
        h, s, _v = colorsys.rgb_to_hsv(*cls.rgb(colour))
        return None if s < 0.2 else h * 360  # a grey has no hue

    @staticmethod
    def gap(a, b):
        d = abs(a - b) % 360
        return min(d, 360 - d)

    def test_the_agreed_styles(self):
        from . import palette
        s = palette.SERIES
        light = {"strategy": "#0057B8", "fixed_guarantee": "#B84A00", "fixed_steps": "#6B7A00", "fixed_user": "#00875A",
                 "rk45": "#C8106E", "dop853": "#6A3DB8", "exact": "#1A1A1A"}
        dark = {"strategy": "#5AA9FF", "fixed_guarantee": "#FF8C42", "fixed_steps": "#C8D94A", "fixed_user": "#3EDB9B",
                "rk45": "#FF5FA2", "dop853": "#B98CFF", "exact": "#F2F2F2"}
        self.assertEqual({k: s[k]["light"] for k in light}, light)
        self.assertEqual({k: s[k]["dark"] for k in dark}, dark)
        self.assertEqual(s["strategy"]["dash"], "solid")
        self.assertEqual(s["exact"]["dash"], "3px,5px")  # dotted
        self.assertEqual((s["fixed_steps"]["dash"], s["fixed_steps"]["marker"]), ("12px,4px,3px,4px", "triangle-down"))
        self.assertEqual((s["fixed_user"]["dash"], s["fixed_user"]["marker"]), ("16px,6px", "x"))
        self.assertEqual(s["rk45"]["dash"], "6px,3px,2px,3px")
        self.assertEqual(s["fixed_guarantee"]["dash"], "10px,6px")
        self.assertEqual(s["dop853"]["dash"], "6px,4px")
        self.assertEqual((s["rk45"]["marker"], s["dop853"]["marker"], s["strategy"]["marker"]), ("triangle-up", "diamond", "circle"))
        self.assertIsNone(s["exact"]["marker"])
        for name, style in s.items():
            self.assertEqual(style["width"], 3, name)
        self.assertEqual(palette.PALETTE["chart"]["marker_size"], 7)
        self.assertNotIn("band", palette.PALETTE)  # the solution chart has no ± δ_L band
        self.assertEqual({k: palette.PALETTE["delta"][k] for k in ("light", "dark", "dash", "width", "label")},
                         {"light": "#1A1A1A", "dark": "#F2F2F2", "dash": "dash", "width": 2, "label": "δ_L"})
        grid = palette.PALETTE["chart"]["grid"]
        self.assertEqual((grid["light"], grid["dark"], grid["width"]), ("#d0d0d0", "#3a4656", 1))
        self.assertEqual(palette.PALETTE["chart"]["report"], {"font": "#1a1a1a", "grid": "#c8c8c8"})

    def test_every_line_has_4_5_to_1_contrast_in_both_themes(self):
        from . import palette
        surface = palette.PALETTE["surface"]
        lines = {**palette.SERIES, "delta": palette.PALETTE["delta"], "alert": palette.PALETTE["alert"],
                 "font": palette.PALETTE["chart"]["font"]}
        for name, style in lines.items():
            for theme in ("light", "dark"):
                self.assertGreaterEqual(self.contrast(style[theme], surface[theme]), 4.5, (name, theme, style[theme]))
        self.assertGreaterEqual(self.contrast(palette.PALETTE["chart"]["report"]["font"], surface["light"]), 4.5)

    def test_series_of_a_chart_differ_in_hue_or_in_line_style_and_marker(self):
        from . import palette
        groups = (("strategy", "fixed_guarantee", "fixed_steps", "fixed_user", "rk45", "dop853", "exact"),  # the comparison
                  ("x1", "x2", "x3", "x4"))  # the components of a system
        for group in groups:
            for theme in ("light", "dark"):
                for i, first in enumerate(group):
                    for second in group[i + 1:]:
                        a, b = palette.SERIES[first], palette.SERIES[second]
                        self.assertNotEqual((a[theme], a["dash"], a["marker"]), (b[theme], b["dash"], b["marker"]), (theme, first, second))
                        if self.hue(a[theme]) is not None and self.hue(b[theme]) is not None:  # coloured series: 40 degrees apart
                            self.assertGreaterEqual(self.gap(self.hue(a[theme]), self.hue(b[theme])), 40, (theme, first, second))
                        else:  # the grey exact line differs in line style and marker
                            self.assertNotEqual((a["dash"], a["marker"]), (b["dash"], b["marker"]), (theme, first, second))
        for name, style in palette.SERIES.items():  # a colour keeps its hue between the themes (a grey has none)
            if self.hue(style["light"]) is not None:
                self.assertLess(self.gap(self.hue(style["light"]), self.hue(style["dark"])), 8, name)

    def test_the_page_gets_the_palette_from_its_config_and_writes_no_colour_itself(self):
        from . import palette
        page = self.client.get(reverse("hatanalizicl"))
        self.assertEqual(page.context["solver_config"]["palette"], palette.PALETTE)
        self.assertContains(page, "#0057B8")  # in the JSON config, once
        script = (Path(__file__).parent / "static/site/js/solver.js").read_text(encoding="utf-8")
        import re
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b", script), [])  # the script only reads the palette: no hex colour at all

    def test_every_trace_names_a_palette_series_and_the_strategy_comes_last(self):
        from . import palette
        for slug in ("hatanalizicl", "taylorcl", "sisalgocl1", "nonsisalgocl1"):
            problem = next(p for p in PROBLEMS if p.slug == slug)
            data = {**sample_data(problem), "cmp": "on", "msel": "1", **{k: "on" for k in ("m_g", "m_s", "m_u", "m_r", "m_d")}, "hu": "0.05"}
            payload = self.client.post(reverse(slug), data, **AJAX).json()
            self.assertTrue(payload["ok"], payload)
            for chart in payload["charts"]:
                series = [t["series"] for t in chart["traces"] if "series" in t]
                self.assertTrue(set(series) <= set(palette.SERIES), (slug, chart["id"]))
                body = [x for x in series if x != "exact"]
                self.assertEqual(body[-1], "strategy", (slug, chart["id"]))  # drawn over every method
                if "exact" in series:
                    self.assertEqual(series[-1], "exact", (slug, chart["id"]))  # the dotted exact line on top of all
                self.assertEqual(series.count("strategy"), 1)
            table = payload["comparison"]
            self.assertTrue(set(table["series"]) <= set(palette.SERIES))
            self.assertEqual(len(table["series"]), len(table["rows"]))
            ratio = next(c for c in payload["charts"] if c["id"] == "localerror")
            self.assertEqual(ratio["hline"]["label"], "δ_L")  # the reference line has its own legend entry

    def test_the_legend_keeps_the_strategy_first(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        data = {**sample_data(problem), "cmp": "on", "msel": "1", "m_g": "on", "m_r": "on"}
        charts = {c["id"]: c for c in self.client.post(reverse(problem.slug), data, **AJAX).json()["charts"]}
        by_rank = sorted(charts["stepsize"]["traces"], key=lambda t: t["legendrank"])
        self.assertEqual([t["series"] for t in by_rank], ["strategy", "fixed_guarantee", "rk45"])

    def test_components_of_a_system_use_the_component_colours(self):
        problem = next(p for p in PROBLEMS if p.slug == "sisalgocl2")
        payload = self.client.post(reverse(problem.slug), sample_data(problem), **AJAX).json()
        charts = {c["id"]: c for c in payload["charts"]}
        self.assertEqual([t["series"] for t in charts["components"]["traces"]], ["x1", "x2", "x3"])


class MethodBoxesFollowTheResultTests(TestCase):
    """"Methods to compare" always agrees with the rows of the table (and the address that brought them)."""

    RICCATI = {"f": "t**2+x**2", "t0": "0", "x0": "0", "a": "1", "b": "1", "hp": "0.00001", "d": "0.001"}

    def values(self, **extra):
        return {**self.RICCATI, "cmp": "on", "msel": "1", "hu": "0.05", "m_u": "on", "m_r": "on", **extra}

    def boxes(self, response):
        html = response.content.decode()
        found = {}
        for name in ("m_g", "m_s", "m_u", "m_r", "m_d"):
            tag = re.search(rf'<input[^>]*name="{name}"[^>]*>', html).group(0)
            found[name] = (" checked" in tag or "checked>" in tag or "checked " in tag, "disabled" in tag)
        return found

    def test_the_table_lists_the_methods_it_has(self):
        payload = self.client.post(reverse("hatanalizicl"), self.values(), **AJAX).json()
        table = payload["comparison"]
        self.assertEqual([r[0][:20] for r in table["rows"]], ["Error analysis (Eule", "Fixed step – your h", "RK45"])
        self.assertEqual(table["methods"], ["m_u", "m_r"])

    def test_a_method_left_out_for_too_many_steps_is_not_listed(self):
        with mock.patch.object(services, "FIXED_MAX_STEPS", 10):
            payload = self.client.post(reverse("hatanalizicl"), self.values(m_g="on", m_s="on"), **AJAX).json()
        self.assertEqual(payload["comparison"]["methods"], ["m_u", "m_r"])  # m_g and m_s have a note, not a row

    def test_the_address_of_a_result_brings_back_form_and_result(self):
        """Riccati + error analysis + h = 0.05 + only RK45: with 'my own h' in the table its box is ticked."""
        query = urlencode(self.values())
        response = self.client.get(reverse("hatanalizicl") + "?" + query)
        self.assertEqual(response.status_code, 200)
        config = response.context["solver_config"]
        self.assertIsNotNone(config["result"])  # solved: the table is there
        self.assertEqual(config["result"]["comparison"]["methods"], ["m_u", "m_r"])
        self.assertEqual(self.boxes(response), {"m_g": (False, False), "m_s": (False, False), "m_u": (True, False),
                                                "m_r": (True, False), "m_d": (False, False)})
        self.assertContains(response, 'value="0.05"')

    def test_the_report_goes_back_to_the_solver_with_the_same_inputs(self):
        query = urlencode({**self.values(), "view": "report"})
        response = self.client.get(reverse("hatanalizicl") + "?" + query)
        back = re.search(r'href="([^"]*)" id="report-back"', response.content.decode()).group(1)
        self.assertNotIn("view=report", back)
        self.assertIn("hu=0.05", back)
        again = self.client.get(back.replace("&amp;", "&"))
        self.assertIsNotNone(again.context["solver_config"]["result"])
        self.assertTrue(self.boxes(again)["m_u"][0])

    def test_without_inputs_or_with_other_parameters_the_page_is_the_empty_form(self):
        for suffix in ("", "?example=riccati", "?utm_source=mail&fbclid=1"):
            response = self.client.get(reverse("hatanalizicl") + suffix)
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.context["solver_config"]["result"], suffix)
            self.assertNotContains(response, "invalid-feedback d-block")

    def test_wrong_inputs_in_the_address_show_the_errors(self):
        response = self.client.get(reverse("hatanalizicl") + "?" + urlencode({**self.values(), "d": "-1"}))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["solver_config"]["result"])

    def test_the_script_sets_the_boxes_from_the_table_and_keeps_the_address(self):
        script = (Path(__file__).parent / "static/site/js/solver.js").read_text(encoding="utf-8")
        self.assertIn("syncMethodBoxes(table.methods)", script)
        self.assertIn("replaceState", script)


class ReportLayoutTests(TestCase):
    """The report on a phone: nothing widens the page; headings stay on one line; the formula is complete."""

    CSS = (Path(__file__).parent / "static/site/css/site.css").read_text(encoding="utf-8")

    def test_the_report_never_scrolls_sideways(self):
        css = self.CSS
        self.assertRegex(css, r"\.report-view \{ overflow-x: hidden; \}")  # the safety net
        self.assertRegex(css, r"\.report-view \.report-steps-box \{[^}]*overflow-x: auto")  # the wide table scrolls in its box
        self.assertRegex(css, r'mjx-container\[display="true"\] \{[^}]*max-width: 100%; overflow-x: auto')  # and so does a formula
        printed = css[css.rindex("@media print"):]
        self.assertIn("overflow: visible", printed)  # printing fits the formulas instead (the page script scales them)

    def test_the_problem_is_two_lines(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        payload = self.client.post(reverse(problem.slug), {**sample_data(problem), "f": "cos(t)-x", "x0": "0", "a": "10"}, **AJAX).json()
        report = payload["report"]
        self.assertEqual(report["problem"], "x'(t) = - x + \\cos{\\left(t \\right)}")
        self.assertTrue(report["conditions"].startswith("x(0) = 0"))
        script = (Path(__file__).parent / "static/site/js/solver.js").read_text(encoding="utf-8")
        self.assertIn("report.conditions", script)

    def test_comparison_headings_do_not_break(self):
        self.assertRegex(self.CSS, r"\.compare-table thead th \{ white-space: nowrap; \}")
        for language, heading in (("en", "Steps > δ_L"), ("tr", "δ_L'yı aşan")):
            with translation.override(language):
                self.assertEqual(gettext("Steps > δ_L"), heading)

    def test_the_formula_of_picard_and_error_analysis_is_complete(self):
        """The report shows h = min{a, b0/M} and also what b0 is, as the calculation uses it."""
        query = urlencode({"f": "cos(t)-x", "t0": "0", "x0": "0", "a": "10", "b": "1", "hp": "0.00001", "view": "report"})
        page = self.client.get(reverse("pihatacl") + "?" + query).content.decode()
        self.assertIn(r"h_{i}=\min\left\{a,\frac{b_{0i-1}}{M_{i}}\right\}", page)
        self.assertIn(r"b_{0\,i-1}=\min\left\{b_{0\,i-2},\,b_{i-1}\right\},\quad b_{0\,0}=b", page)
        self.assertIn(r"b_{i-1}=\frac{1}{2}\,T_{i-1}\,h_{i-1}^{2}", page)
        other = self.client.get(reverse("picardcl") + "?" + query).content.decode()
        self.assertNotIn(r"b_{0\,i-2}", other)  # the other strategies have no extra definitions

    def test_that_formula_is_what_the_package_computes(self):
        """h_i = min{a, b0/M} with b0 shrinking as b_{0 i-1} = min{b_{0 i-2}, T h^2 / 2}: first radius b, then smaller."""
        sol = sss.picard_error("cos(t)-x", x0=0, a=10, b=1, h_min=1e-5)
        h = sol.h
        self.assertLess(h[1], h[0])  # the radius b_0 shrank after the first step
        self.assertTrue(sol.stopped_by_h_min)  # h < h* stopped it, as the RC example shows
        self.assertLess(sol.t[-1], 10)


class PicardErrorExamplesTests(TestCase):
    """Picard + error analysis: the search radius shrinks like h², so its examples differ from the others'."""

    SLUG = "pihatacl"
    STOP_NOTE_EN = ("In this strategy the search radius shrinks like h², so the step size can collapse quadratically. "
                    "A larger b lets the integration go further.")
    STOP_NOTE_TR = ("Bu stratejide arama yarıçapı h² mertebesinde küçülür; bu yüzden adım genişliği karesel hızla çökebilir. "
                    "Daha büyük b ile integrasyon daha ileri gider.")

    def problem(self, slug=None):
        return next(p for p in PROBLEMS if p.slug == (slug or self.SLUG))

    def test_the_list_of_this_strategy(self):
        examples = {p["id"]: p for p in presets_for(self.problem())}
        self.assertEqual(list(examples), ["paper", "logistic", "riccati", "rc"])  # cooling and decay left out
        self.assertEqual([examples[k]["values"]["b"] for k in examples], ["5", "1", "2", "1"])  # riccati b = 2, the test problem b = 5
        self.assertIn("stops early on purpose", str(examples["rc"]["description"]))

    def test_the_other_strategies_keep_their_examples(self):
        for slug in ("picardcl", "hatanalizicl", "taylorcl"):
            examples = {p["id"]: p["values"]["b"] for p in presets_for(self.problem(slug))}
            self.assertEqual(examples, {"paper": "1", "logistic": "1", "cooling": "10", "decay": "10", "riccati": "1", "rc": "1"}, slug)

    def test_only_the_rc_example_stops_early(self):
        for preset in presets_for(self.problem()):
            v = preset["values"]
            sol = sss.picard_error(v["f"], x0=float(v["x0"]), t0=float(v["t0"]), a=float(v["a"]), b=float(v["b"]),
                                   h_min=float(v["hp"]))
            self.assertEqual(sol.stopped_by_h_min, preset["id"] == "rc", preset["id"])  # the others reach t0 + a
            if preset["id"] == "rc":
                self.assertAlmostEqual(sol.t[-1], 0.6875, places=3)  # 4 steps, as before
            else:
                self.assertAlmostEqual(sol.t[-1], float(v["t0"]) + float(v["a"]), places=9, msg=preset["id"])
            notice = self.client.post(reverse(self.SLUG), v, **AJAX).json()["notice"]
            self.assertEqual(notice is not None, preset["id"] == "rc", preset["id"])

    def test_the_description_does_not_claim_a_paper(self):
        for problem in (self.problem(), self.problem("taylorcl")):
            self.assertNotIn("original papers", str(presets_for(problem)[0]["description"]))

    def test_the_stop_note_only_on_this_strategy(self):
        rc = next(p for p in presets_for(self.problem()) if p["id"] == "rc")["values"]
        en = self.client.post(reverse(self.SLUG), rc, **AJAX).json()["notice"]
        self.assertEqual(en, "The integration stopped because the step size became smaller than h*. " + self.STOP_NOTE_EN)
        tr = self.client.post("/tr" + reverse(self.SLUG), rc, **AJAX).json()["notice"]
        self.assertTrue(tr.endswith(self.STOP_NOTE_TR), tr)
        translation.activate("en")
        other = {"f": "t+x", "t0": "0", "x0": "1", "a": "1", "b": "1", "hp": "0.5", "d": "0.001"}  # a large h* stops it too
        notice = self.client.post(reverse("hatanalizicl"), other, **AJAX).json()["notice"]
        self.assertEqual(notice, "The integration stopped because the step size became smaller than h*.")

    def test_the_shown_formula_is_the_calculated_one(self):
        """h_i = min{a, b0_{i-1} / M_i} and b0_{i-1} = min{b0_{i-2}, b_{i-1}}: the radius only shrinks, and the step
        is never above a (checked on the Riccati example with b = 2, which reaches t = a in three steps)."""
        sol = sss.picard_error("t**2+x**2", x0=0, a=1, b=2, h_min=1e-5)
        self.assertEqual(len(sol.h), 3)
        self.assertAlmostEqual(sum(sol.h), 1.0, places=9)
        self.assertTrue(all(h <= 1 for h in sol.h))
        self.assertLess(sol.h[1], sol.h[0])  # b0 shrank after the first step


class LessonBoxTests(TestCase):
    """The lesson sentences at the top of a result (and of the PDF report): made from the numbers of the result."""

    def tearDown(self):
        translation.activate("en")

    def lesson(self, slug, preset_id, prefix="", **extra):
        problem = next(p for p in PROBLEMS if p.slug == slug)
        values = next(x for x in presets_for(problem) if x["id"] == preset_id)["values"]
        payload = self.client.post(prefix + reverse(slug), {**values, **extra}, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        translation.activate("en")
        return payload["lesson"], payload

    def cmp(self, **extra):
        return {"cmp": "on", **extra}

    def test_decay_reached_the_end_and_names_the_peak(self):
        lesson, payload = self.lesson("hatanalizicl", "decay")
        self.assertEqual(len(lesson), 3)  # the second: the final error against the exact solution (decay has one)
        lesson = lesson[:1]
        self.assertRegex(lesson[0], r"^The strategy reached the end in \d+ steps; the local error did not exceed δ_L in any step "
                                    r"\(largest: \d+\.\d+% of δ_L\)\.$")
        steps = int(next(i["value"] for i in payload["summary"] if i["label"] == "Steps"))
        self.assertIn(f"in {steps} steps;", lesson[0])

    def test_the_number_is_the_one_of_the_comparison_table(self):
        lesson, payload = self.lesson("hatanalizicl", "decay", **self.cmp(msel="1", m_s="on"))
        peak = float(payload["comparison"]["rows"][0][3])
        self.assertIn(f"{services._share(peak)}% of δ_L", lesson[0])
        self.assertNotIn("lesson_inputs", payload["comparison"])

    def test_turkish_has_the_decimal_comma(self):
        tr, _payload = self.lesson("hatanalizicl", "decay", prefix="/tr")
        translation.activate("tr")
        self.assertRegex(tr[0], r"^Strateji \d+ adımda sona ulaştı; hiçbir adımda yerel hata δ_L'yı aşmadı "
                                r"\(en büyük: δ_L'nın %\d+,\d+ kadarı\)\.$")

    def test_riccati_with_the_users_own_h(self):
        lesson, payload = self.lesson("hatanalizicl", "riccati", **self.cmp(msel="1", m_u="on", m_s="on", m_g="on", hu="0.05"))
        self.assertEqual(len(lesson), 3)  # the last: the limiting terms (#9); the user's h wins over the same number of steps and the same guarantee
        n = len(payload["comparison"]["rows"])
        mine = next(r for r in payload["comparison"]["rows"] if "your h" in r[0])
        steps, above = int(mine[1]), int(mine[4])
        expected = (f"With your h = 0.0500, δ_L was exceeded in {above} of {steps} steps." if above
                    else f"With your h = 0.0500, δ_L was never exceeded in the {steps} steps.")
        self.assertEqual(lesson[1], expected)
        tr, _p = self.lesson("hatanalizicl", "riccati", prefix="/tr", **self.cmp(msel="1", m_u="on", hu="0.05"))
        translation.activate("tr")
        self.assertIn(f"Senin h = 0,0500 ile {steps} adımın {above} tanesinde δ_L aşıldı." if above
                      else f"Senin h = 0,0500 ile {steps} adımda δ_L hiç aşılmadı.", tr[1])
        self.assertGreater(n, 1)

    def test_order_same_steps_then_same_guarantee(self):
        lesson, payload = self.lesson("hatanalizicl", "decay", **self.cmp(msel="1", m_s="on", m_g="on"))
        rows = payload["comparison"]["rows"]
        same = next(r for r in rows if "same step count" in r[0])
        self.assertTrue(lesson[1].startswith(f"With the same number of equal steps ({same[1]}), δ_L was "), lesson[1])
        only_guarantee, payload = self.lesson("hatanalizicl", "decay", **self.cmp(msel="1", m_g="on"))
        safe = next(r for r in payload["comparison"]["rows"] if "same guarantee" in r[0])
        self.assertEqual(only_guarantee[1], f"Giving the same guarantee with a fixed step takes {safe[1]} steps; "
                                            "that h can only be known after the strategy has run.")
        tr, _p = self.lesson("hatanalizicl", "decay", prefix="/tr", **self.cmp(msel="1", m_g="on"))
        translation.activate("tr")
        self.assertEqual(tr[1], f"Aynı garantiyi sabit adımla sağlamak {safe[1]} adım gerektirir; "
                                "bu h ancak strateji çalıştıktan sonra bilinebilir.")

    def test_rk_sentence_only_when_delta_was_exceeded(self):
        lesson, payload = self.lesson("hatanalizicl", "decay", **self.cmp(msel="1", m_r="on", m_d="on"))
        for name in ("RK45", "DOP853"):
            row = next(r for r in payload["comparison"]["rows"] if r[0] == name)
            self.assertEqual(any(name in s and "target, not a bound" in s for s in lesson), int(row[4]) > 0, name)

    def test_rk_sentence_text(self):
        runs = [{"slot": services.SLOT_RK45, "name": "RK45", "ratio": [0.5, 2.0, 3.0], "h": [1, 1, 1]},
                {"slot": services.SLOT_DOP853, "name": "DOP853", "ratio": [0.5], "h": [1]}]
        self.assertEqual(services.comparison_sentences(runs), ["For RK45, δ_L is a target, not a bound; it exceeded it in 2 steps."])
        with translation.override("tr"):
            self.assertEqual(services.comparison_sentences(runs), ["RK45 için δ_L bir sınır değil hedeftir; 2 adımda aştı."])
        self.assertEqual(services.comparison_sentences(runs[1:]), [])

    def test_rc_stops_early_with_its_reason_and_the_reached_t(self):
        lesson, payload = self.lesson("pihatacl", "rc")
        self.assertEqual(payload["notice"], lesson[0])
        self.assertTrue(lesson[0].startswith("The integration stopped because the step size became smaller than h*."))
        self.assertEqual(lesson[1], "It reached t = 0.687507 of 10 in 4 steps.")  # no δ_L in this strategy: no local error sentence
        self.assertNotIn("local error", " ".join(lesson))
        tr, _p = self.lesson("pihatacl", "rc", prefix="/tr")
        translation.activate("tr")
        self.assertEqual(tr[1], "4 adımda t = 0,687507 / 10 değerine ulaştı.")

    def test_picard_only_has_no_local_error_sentence(self):
        lesson, payload = self.lesson("picardcl", "decay")
        steps = len(payload["rows"]) - 1
        self.assertEqual(lesson[0], f"The strategy reached the end (t = 10) in {steps} steps.")
        self.assertEqual(len(lesson), 2)  # and which term limited the steps (#9)
        tr, _p = self.lesson("picardcl", "decay", prefix="/tr")
        translation.activate("tr")
        self.assertEqual(tr[0], f"Strateji {steps} adımda sona (t = 10) ulaştı.")

    def test_page_has_the_box_and_the_old_sentence_is_gone(self):
        html = self.client.get(reverse("hatanalizicl")).content.decode()
        self.assertIn('id="result-lesson"', html)
        _lesson, payload = self.lesson("hatanalizicl", "decay", **self.cmp(msel="1", m_u="on", hu="0.05"))
        self.assertNotIn("With your chosen", payload["comparison"]["summary"])

    def test_system_has_a_lesson_too(self):
        lesson, _payload = self.lesson("sisalgocl1", "oscillator")
        self.assertRegex(lesson[0], r"^The strategy reached the end in \d+ steps; the local error did not exceed δ_L")


class ExactSolutionTests(TestCase):
    """The closed-form solution of ready-made examples: checked against SciPy, drawn, measured, and named in the lesson."""

    WITH_EXACT = {"paper", "logistic", "cooling", "decay", "rc", "oscillator", "spring", "rlc", "chain", "third", "twomass"}
    WITHOUT = {"riccati", "pendulum", "lotka", "vanderpol", "sir", "seir"}

    def tearDown(self):
        translation.activate("en")

    @staticmethod
    def examples():
        seen = {}
        for problem in PROBLEMS:
            if problem.is_calc:
                continue
            for preset in presets_for(problem):
                seen.setdefault((problem.family, problem.n, preset["id"]), (problem, preset))
        return seen.values()

    def test_which_examples_have_one(self):
        ids = {(p["id"], bool(p.get("exact"))) for _p, p in self.examples()}
        self.assertEqual({i for i, has in ids if has}, self.WITH_EXACT)
        self.assertEqual({i for i, has in ids if not has}, self.WITHOUT)

    def test_every_exact_solution_matches_solve_ivp(self):
        from scipy.integrate import solve_ivp
        for problem, preset in self.examples():
            if not preset.get("exact"):
                continue
            form = ProblemForm(preset["values"], problem=problem)
            self.assertTrue(form.is_valid(), form.errors)
            data = form.cleaned_data
            fn = services.exact_function(problem, data, preset["exact"])
            t0, t1 = data["t0"], data["t0"] + data["a"]
            if problem.family == "scalar":
                f = sp.lambdify((services._T, services._X), data["f"], modules="numpy")
                rhs, y0 = (lambda t, y: [f(t, y[0])]), [data["x0"]]
            else:
                n = problem.n
                A = np.array([[data[f"a{i}{j}"] for j in range(1, n + 1)] for i in range(1, n + 1)], dtype=float)
                rhs, y0 = (lambda t, y: A @ y), [data[f"x{i}1"] for i in range(1, n + 1)]
            grid = np.linspace(t0, t1, 41)
            ref = solve_ivp(rhs, (t0, t1), y0, t_eval=grid, rtol=1e-12, atol=1e-12, method="DOP853")
            self.assertTrue(ref.success)
            np.testing.assert_allclose(fn(grid), ref.y, rtol=1e-8, atol=1e-9, err_msg=preset["id"])

    def post(self, problem, preset, prefix="", **extra):
        values = {**preset["values"], **extra}
        payload = self.client.post(prefix + reverse(problem.slug), values, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        return payload

    def problem(self, slug):
        return next(p for p in PROBLEMS if p.slug == slug)

    def preset(self, problem, pid):
        return next(x for x in presets_for(problem) if x["id"] == pid)

    def test_line_column_and_sentence_for_decay(self):
        problem = self.problem("hatanalizicl")
        payload = self.post(problem, self.preset(problem, "decay"), cmp="on", msel="1", m_s="on", m_u="on", m_r="on", hu="0.05")
        solution = next(c for c in payload["charts"] if c["id"] == "solution")
        exact = [t for t in solution["traces"] if t.get("series") == "exact"]
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0]["name"], "Exact solution")
        self.assertEqual(solution["traces"][-1]["series"], "exact")  # drawn last: on top of the strategy curve
        self.assertEqual(solution["traces"][-2]["series"], "strategy")
        self.assertAlmostEqual(exact[0]["y"][0], 100.0)
        self.assertAlmostEqual(exact[0]["y"][-1], 100 * math.exp(-5), places=6)
        table = payload["comparison"]
        self.assertEqual(table["columns"][-1], "Final error")
        self.assertEqual(len(table["columns"]), 7)
        self.assertTrue(all(len(r) == 7 for r in table["rows"]))
        strategy = float(table["rows"][0][-1])
        self.assertGreater(strategy, 0.01)  # the lesson: every local error is below δ_L = 0.01, the final error is not
        sentence = payload["lesson"][-1]
        self.assertRegex(sentence, r"^Final error against the exact solution: strategy [\d.e+-]+, your h [\d.e+-]+\. "
                                   r"The local error guarantee does not mean the final error is below δ_L too\.$")
        self.assertIn(f"strategy {float(table['rows'][0][-1]):.3g}", sentence)

    def test_turkish(self):
        problem = self.problem("hatanalizicl")
        payload = self.post(problem, self.preset(problem, "decay"), prefix="/tr")
        self.assertEqual(payload["lesson"][-1][:33], "Kesin çözüme göre son hata: strat")
        self.assertRegex(payload["lesson"][-1], r"^Kesin çözüme göre son hata: strateji \d,\d+e-\d+\. Yerel hata garantisi, "
                                                r"son hatanın da δ_L'dan küçük olacağı anlamına gelmez\.$|strateji [\d,e+-]+\. Yerel")
        names = [t["name"] for c in payload["charts"] for t in c["traces"]]
        self.assertIn("Kesin çözüm", names)
        translation.activate("en")
        data = {**self.preset(problem, "decay")["values"], "cmp": "on", "msel": "1", "m_s": "on"}
        table = self.client.post("/tr" + reverse(problem.slug), data, **AJAX).json()["comparison"]
        self.assertEqual(table["columns"][-1], "Son hata")

    def test_no_exact_no_column_no_line_no_sentence(self):
        problem = self.problem("hatanalizicl")
        payload = self.post(problem, self.preset(problem, "riccati"), cmp="on", msel="1", m_s="on")
        self.assertEqual(len(payload["comparison"]["columns"]), 6)
        self.assertNotIn("exact", [t.get("series") for c in payload["charts"] for t in c["traces"]])
        self.assertFalse(any("exact solution" in s for s in payload["lesson"]))

    def test_a_changed_example_is_the_users_own_problem(self):
        problem = self.problem("hatanalizicl")
        preset = self.preset(problem, "decay")
        payload = self.post(problem, preset, x0="90")
        self.assertNotIn("exact", [t.get("series") for c in payload["charts"] for t in c["traces"]])
        self.assertFalse(any("exact solution" in s for s in payload["lesson"]))

    def test_rc_taylor_and_picard(self):
        taylor = self.problem("taylorcl")
        payload = self.post(taylor, self.preset(taylor, "rc"))
        self.assertIn("exact", [t.get("series") for c in payload["charts"] for t in c["traces"]])
        self.assertTrue(payload["lesson"][-1].startswith("Final error against the exact solution: strategy "))
        picard = self.problem("picardcl")  # no δ_L: the line yes, the sentence no
        payload = self.post(picard, self.preset(picard, "rc"))
        self.assertIn("exact", [t.get("series") for c in payload["charts"] for t in c["traces"]])
        self.assertFalse(any("exact solution" in s for s in payload["lesson"]))
        pi = self.problem("pihatacl")
        payload = self.post(pi, self.preset(pi, "paper"))
        self.assertFalse(any("exact solution" in s for s in payload["lesson"]))

    def test_global_error_chart_below_the_local_error_chart(self):
        problem = self.problem("hatanalizicl")
        payload = self.post(problem, self.preset(problem, "decay"), cmp="on", msel="1", m_s="on", m_u="on", m_r="on", hu="0.05")
        ids = [c["id"] for c in payload["charts"]]
        self.assertEqual(ids[ids.index("localerror") + 1], "globalerror")  # directly below
        chart = payload["charts"][ids.index("globalerror")]
        self.assertEqual(chart["title"], "Global error |xᵢ − x(tᵢ)|")
        self.assertEqual(chart["yaxis"]["type"], "log")
        runs = {t["series"] for t in chart["traces"]}
        self.assertEqual(runs, {t["series"] for t in next(c for c in payload["charts"] if c["id"] == "localerror")["traces"]
                                if "series" in t})  # every method of the comparison, in its own palette series
        self.assertEqual(chart["traces"][-1]["series"], "strategy")
        self.assertTrue(any(v for v in chart["traces"][-1]["y"] if v))
        self.assertEqual(len(chart["traces"][-1]["y"]), len(chart["traces"][-1]["x"]))  # one value per step, at t₁ … tₙ

    def test_global_error_chart_of_a_single_run_and_of_a_system(self):
        problem = self.problem("hatanalizicl")
        ids = [c["id"] for c in self.post(problem, self.preset(problem, "decay"))["charts"]]
        self.assertEqual(ids, ["solution", "stepsize", "globalerror"])
        system = self.problem("sisalgocl1")
        payload = self.post(system, self.preset(system, "oscillator"), cmp="on", msel="1", m_s="on", m_r="on")
        chart = next(c for c in payload["charts"] if c["id"] == "globalerror")
        self.assertEqual(chart["title"], "Global error ‖Xᵢ − X(tᵢ)‖∞")
        single = [c["id"] for c in self.post(system, self.preset(system, "oscillator"))["charts"]]
        self.assertEqual(single[single.index("localerror") + 1], "globalerror")

    def test_no_global_error_chart_without_an_exact_solution(self):
        problem = self.problem("hatanalizicl")
        payload = self.client.post(reverse(problem.slug), {**sample_data(problem), "cmp": "on", "msel": "1", "m_s": "on", "m_r": "on"}, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        self.assertNotIn("globalerror", [c["id"] for c in payload["charts"]])

    def test_linear_system_uses_the_norm(self):
        problem = self.problem("sisalgocl1")
        payload = self.post(problem, self.preset(problem, "oscillator"), cmp="on", msel="1", m_s="on", m_r="on")
        table = payload["comparison"]
        self.assertEqual(table["columns"][-1], "Final error")
        norm = next(c for c in payload["charts"] if c["id"] == "norm")
        exact = next(t for t in norm["traces"] if t.get("series") == "exact")
        self.assertAlmostEqual(exact["y"][0], 1.0)  # |(cos 0, -sin 0)|
        self.assertAlmostEqual(exact["y"][-1], 1.0, places=6)  # the oscillator keeps its norm
        phase = next(c for c in payload["charts"] if c["id"] == "phase")
        self.assertIn("exact", [t.get("series") for t in phase["traces"]])
        self.assertTrue(payload["lesson"][-1].startswith("Final error against the exact solution"))

    def test_nonlinear_examples_show_nothing(self):
        problem = self.problem("nonsisalgocl1")
        payload = self.post(problem, self.preset(problem, "lotka"), cmp="on", msel="1", m_s="on")
        self.assertEqual(len(payload["comparison"]["columns"]), 6)
        self.assertNotIn("exact", [t.get("series") for c in payload["charts"] for t in c["traces"]])


class ExactBandTests(TestCase):
    """The exact solution as a dotted line on top (no band), the global error chart with δ_L, and the Excel columns."""

    BASE = {"t0": "0", "x0": "1", "a": "1", "b": "1", "hp": "0.00001", "d": "0.001", "f": "t*x"}

    def setUp(self):
        from . import symbolic
        self.symbolic = symbolic
        symbolic._cache.clear()
        for name, value in (("TIMEOUT", 120), ("INTEGRAL_GRACE", 30)):  # a slow machine; the limit itself is tested below
            patch = mock.patch.object(symbolic, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(symbolic._cache.clear)
        self.addCleanup(translation.activate, "en")

    def post(self, prefix="", slug="hatanalizicl", **extra):
        translation.activate("en")
        payload = self.client.post(prefix + reverse(slug), {**self.BASE, **extra}, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        return payload

    @staticmethod
    def chart(payload, chart_id):
        return next(c for c in payload["charts"] if c["id"] == chart_id)

    @staticmethod
    def preset(slug, pid):
        problem = next(p for p in PROBLEMS if p.slug == slug)
        return problem, next(x for x in presets_for(problem) if x["id"] == pid)

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_t_times_x_exact_line_and_one_global_error_per_step(self):
        payload = self.post()
        self.assertEqual(payload["exact_box"]["latex"], r"x{\left(t \right)} = e^{\frac{t^{2}}{2}}")
        solution = self.chart(payload, "solution")
        line = next(t for t in solution["traces"] if t.get("series") == "exact")
        self.assertEqual(len(line["x"]), 400)  # a dense grid, not only the step points
        self.assertAlmostEqual(line["y"][-1], math.exp(0.5), places=9)
        self.assertFalse({t.get("flag") for t in solution["traces"]} & {"band", "band_lower"})  # no ± δ_L band
        self.assertEqual([t["series"] for t in solution["traces"]][-2:], ["strategy", "exact"])  # the exact line on top
        error = self.chart(payload, "globalerror")
        self.assertEqual(error["hline"], {"y": 0.001, "label": "δ_L"})
        self.assertEqual(error["note"], "The strategy bounds the local error by δ_L; the global error can accumulate.")
        self.assertEqual(error["yaxis"]["type"], "log")
        steps = len(payload["rows"]) - 1  # the last row is the end point t_N = T
        self.assertEqual(len(error["traces"][0]["y"]), steps)  # one value per step
        self.assertEqual(len(error["traces"][0]["x"]), steps)
        self.assertNotIn("exact_note", payload)

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_the_comparison_has_the_exact_line_and_fixed_step_is_a_second_series(self):
        payload = self.post(cmp="on", msel="1", m_s="on", m_r="on")
        solution = self.chart(payload, "solution")
        self.assertNotIn("band", [t.get("flag") for t in solution["traces"]])
        self.assertEqual(solution["traces"][-1]["series"], "exact")
        error = self.chart(payload, "globalerror")
        self.assertGreaterEqual(len({t["series"] for t in error["traces"]}), 3)  # strategy, fixed step, RK45
        self.assertEqual(error["hline"]["y"], 0.001)

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_turkish_legend_and_sentences(self):
        payload = self.post(prefix="/tr")
        exact = next(t for t in self.chart(payload, "solution")["traces"] if t.get("series") == "exact")
        self.assertEqual(exact["name"], "Kesin çözüm")
        self.assertEqual(self.chart(payload, "globalerror")["note"], "Strateji yerel hatayı δ_L ile sınırlar; global hata birikebilir.")
        none = self.post(prefix="/tr", f="t**2+x**2", x0="0")
        self.assertEqual(none["exact_note"], "Kesin çözüm bulunamadı; karşılaştırma gösterilmiyor.")

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_riccati_has_no_band_no_global_error_and_a_note(self):
        payload = self.post(f="t**2+x**2", x0="0")
        self.assertEqual(payload["exact_note"], "No exact solution was found; the comparison is not shown.")
        self.assertEqual(payload["charts"][0]["note"], payload["exact_note"])  # under the first chart
        flags = {t.get("flag") for c in payload["charts"] for t in c["traces"]}
        self.assertFalse(flags & {"band", "band_lower"})
        self.assertNotIn("exact", [t.get("series") for c in payload["charts"] for t in c["traces"]])
        self.assertNotIn("globalerror", [c["id"] for c in payload["charts"]])

    def test_without_a_symbolic_attempt_there_is_no_band_either(self):  # STEPSIZE_SYMBOLIC is off in the tests
        payload = self.post()
        self.assertNotIn("globalerror", [c["id"] for c in payload["charts"]])
        self.assertIn("exact_note", payload)

    def test_a_system_has_no_band_and_the_exact_norm_is_a_line(self):
        problem, preset = self.preset("sisalgocl1", "spring")
        delta = float(preset["values"]["d"])
        payload = self.client.post(reverse(problem.slug), preset["values"], **AJAX).json()
        components = self.chart(payload, "components")
        self.assertEqual([t["series"] for t in components["traces"]], ["x1", "x2"])  # no band traces
        norm = self.chart(payload, "norm")
        self.assertFalse({t.get("flag") for t in norm["traces"]} & {"band", "band_lower"})
        self.assertEqual(norm["traces"][-1]["series"], "exact")  # the exact norm is a dotted line, on top
        error = self.chart(payload, "globalerror")
        self.assertEqual(error["title"], "Global error ‖Xᵢ − X(tᵢ)‖∞")
        self.assertEqual(error["hline"]["y"], delta)
        # the maximum norm of the components, at t₁ … tₙ
        values = ProblemForm(preset["values"], problem=problem)
        self.assertTrue(values.is_valid())
        result, _payload = services.run(problem, values.cleaned_data, legacy=False, max_steps=5000, meanings=preset["components"],
                                        exact=preset["exact"])
        exact = np.asarray(result.exact_fn(np.asarray(result.t[1:])))
        expected = np.max(np.abs(np.asarray(result.comps)[:, 1:] - exact), axis=0)
        drawn = [v for v in error["traces"][0]["y"]]
        self.assertEqual(len(drawn), len(result.rows))
        for got, want in zip(drawn, expected):
            if got is not None:
                self.assertAlmostEqual(got, want, places=12)

    def test_the_norm_chart_of_a_system_without_an_exact_solution_has_no_band(self):
        problem, preset = self.preset("nonsisalgocl1", "lotka")
        payload = self.client.post(reverse(problem.slug), preset["values"], **AJAX).json()
        self.assertFalse({t.get("flag") for c in payload["charts"] for t in c["traces"]} & {"band", "band_lower"})
        self.assertNotIn("globalerror", [c["id"] for c in payload["charts"]])
        self.assertIn("exact_note", payload)

    @staticmethod
    def sheet(response):
        from openpyxl import load_workbook
        return list(load_workbook(io.BytesIO(response.content)).active.values)

    def test_excel_has_y_exact_and_global_error(self):
        problem, preset = self.preset("hatanalizicl", "decay")
        response = self.client.post(reverse(problem.slug), {**preset["values"], "action": "download"})
        rows = self.sheet(response)
        header, body = rows[0], rows[1:]
        self.assertEqual(header[-2:], ("y_exact", "global_error"))
        payload = self.client.post(reverse(problem.slug), preset["values"], **AJAX).json()
        self.assertEqual(len(body), len(payload["rows"]))  # one value per row
        for row in body[:20]:
            self.assertAlmostEqual(row[-2], 100 * math.exp(-0.5 * row[2]), places=9)  # y(tᵢ) of the row
            self.assertAlmostEqual(row[-1], abs(row[3] - row[-2]), places=9)
        self.assertEqual((body[0][-2], body[0][-1]), (100.0, 0.0))

    def test_excel_of_a_system_has_a_column_per_component_and_one_error(self):
        problem, preset = self.preset("sisalgocl1", "spring")
        header = self.sheet(self.client.post(reverse(problem.slug), {**preset["values"], "action": "download"}))[0]
        self.assertEqual(header[-3:], ("y_exact_1", "y_exact_2", "global_error"))

    def _solve(self, slug, pid, **extra):
        problem, preset = self.preset(slug, pid)
        translation.activate("en")
        payload = self.client.post(reverse(problem.slug), {**preset["values"], **extra}, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        return payload

    def test_rc_table_has_exact_and_error_columns_and_the_final_error_matches(self):
        payload = self._solve("hatanalizicl", "rc", cmp="on")
        plain = [c["plain"] for c in payload["columns"]]
        self.assertEqual(plain[-2:], ["x(t_i)", "|x_i-x(t_i)|"])
        self.assertTrue(payload["columns"][-1]["sci"])
        keys = [c["key"] for c in payload["columns"]]
        for row in payload["rows"]:
            self.assertEqual(row[-1], abs(row[keys.index("xi")] - row[-2]))
        self.assertEqual(payload["comparison"]["columns"][6], "Final error")
        self.assertIn("|x(T) − x_exact(T)|", payload["comparison"]["note"])
        self.assertEqual(payload["comparison"]["rows"][0][0].count("(h ="), 0)

    def test_table_ends_with_the_point_t_N_equal_T(self):  # #7
        payload = self._solve("hatanalizicl", "rc", cmp="on")
        keys = [c["key"] for c in payload["columns"]]
        rows = payload["rows"]
        steps = int(next(i["value"] for i in payload["summary"] if "step" in i["label"].lower()).replace(" ", "").replace(",", ""))
        self.assertEqual(len(rows), steps + 1)  # N steps, N + 1 points
        last = rows[-1]
        self.assertEqual(last[keys.index("ite")], steps)
        self.assertIsNone(last[keys.index("hi")])  # "—" on the page, empty in the CSV
        final_x = next(i["value"] for i in payload["summary"] if i["label"] == "Final voltage")
        self.assertEqual(format(last[keys.index("xi")], ".6g") + " V", final_x)  # with its unit (#9)
        self.assertAlmostEqual(last[-1], float(payload["comparison"]["rows"][0][6]), delta=1e-3 * last[-1])  # same as "Final error"

    def test_system_table_has_the_end_point_row_too(self):  # #7
        payload = self._solve("sisalgocl1", "spring")
        keys = [c["key"] for c in payload["columns"]]
        self.assertIsNone(payload["rows"][-1][keys.index("hi")])
        self.assertIsNotNone(payload["rows"][-1][keys.index("x1ti")])
        self.assertEqual(payload["rows"][-1][0], len(payload["rows"]) - 1)

    def test_t_times_x_columns_equal_the_csv_rows(self):
        problem, preset = self.preset("hatanalizicl", "decay")
        payload = self._solve("hatanalizicl", "decay")
        self.assertEqual(len(payload["columns"]), len(payload["rows"][0]))  # the CSV is made of exactly these
        for row in payload["rows"][:20]:
            self.assertAlmostEqual(row[-2], 100 * math.exp(-0.5 * row[2]), places=9)

    def test_riccati_table_has_no_exact_columns(self):
        payload = self._solve("hatanalizicl", "riccati")
        self.assertEqual([c["key"] for c in payload["columns"]], ["ite", "hi", "ti", "xi", "lim"])

    def test_two_component_system_has_component_columns_and_one_error(self):
        payload = self._solve("sisalgocl1", "spring")
        plain = [c["plain"] for c in payload["columns"]]
        self.assertEqual([p for p in plain if "exact" in p], ["x1_exact(t_i)", "x2_exact(t_i)"])
        self.assertEqual(plain[-1], "||X_i-X(t_i)||_inf")
        self.assertEqual(len([c for c in payload["columns"] if c.get("sci")]), 1)

    def test_report_template_has_the_columns_and_scroll_wrappers(self):
        js = (Path(__file__).parent / "static/site/js/solver.js").read_text(encoding="utf-8")
        self.assertIn("column.sci", js.replace("(state.columns[index] || {}).sci", "column.sci"))
        html = (Path(__file__).parent / "templates/site/solver.html").read_text(encoding="utf-8")
        self.assertEqual(html.count("table-responsive"), 3)

    def test_excel_has_no_new_columns_without_an_exact_solution(self):
        problem, preset = self.preset("hatanalizicl", "riccati")
        header = self.sheet(self.client.post(reverse(problem.slug), {**preset["values"], "action": "download"}))[0]
        self.assertFalse({"y_exact", "global_error"} & set(header))


class SymbolicSetupTests(TestCase):
    """Time limit from the settings, the cache key, the start-up work, the examples and the benchmark command."""

    def setUp(self):
        from . import symbolic
        self.symbolic = symbolic
        symbolic._cache.clear()
        self.addCleanup(symbolic._cache.clear)

    def test_the_limit_comes_from_settings_and_the_environment(self):
        from django.apps import apps
        with override_settings(SYMBOLIC_TIMEOUT=7.5), mock.patch.object(self.symbolic, "TIMEOUT", 3.0):
            apps.get_app_config("strategies").ready()
            self.assertEqual(self.symbolic.TIMEOUT, 7.5)
        self.assertEqual(settings.SYMBOLIC_TIMEOUT, 3.0)  # the default
        source = (Path(settings.BASE_DIR) / "stepsizestrategies" / "settings.py").read_text(encoding="utf-8")
        self.assertIn('SYMBOLIC_TIMEOUT = float(env("SYMBOLIC_TIMEOUT", "3"))', source)

    def test_the_cache_key_does_not_depend_on_the_spelling(self):
        n = self.symbolic.normalise
        self.assertEqual(n("t*x"), n("x * t"))
        self.assertEqual(n("2*x*(1-x)"), n("2*x*(1 - x)"))
        self.assertEqual(n("x**2 - t"), n("x^2 - t"))
        self.assertEqual(n("0.5*x"), n("x/2"))
        self.assertNotEqual(n("t*x"), n("t*x + 1"))

    def test_a_second_ask_never_reaches_sympy_not_even_for_not_found(self):
        calls = []
        real = self.symbolic._run_process
        def counting(*args):
            calls.append(args)
            return real(*args)
        with mock.patch.object(self.symbolic, "_run_process", counting):
            first = self.symbolic.solve("t**2+x**2", 0, 0, 1)
            again = self.symbolic.solve("x**2 + t**2", 0, 0, 1)  # the same equation, spelled differently
            other = self.symbolic.solve("t**2+x**2", 0, 1, 1)  # another initial condition
        self.assertEqual(first.status, "none")
        self.assertIs(first, again)
        self.assertEqual(len(calls), 2)
        self.assertIsNot(first, other)

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_ready_made_examples_never_reach_sympy(self):
        from .presets import scalar_example_equations
        equations = scalar_example_equations()
        self.assertTrue(equations)
        self.symbolic.warm_up(equations)  # what start-up does
        for slug in ("hatanalizicl", "taylorcl", "picardcl"):
            problem = next(p for p in PROBLEMS if p.slug == slug)
            for preset in presets_for(problem):
                if not preset.get("exact"):
                    continue
                with mock.patch.object(self.symbolic, "solve", side_effect=AssertionError("dsolve")),                         mock.patch.object(self.symbolic, "_hints", side_effect=AssertionError("classify_ode")),                         mock.patch("sympy.classify_ode", side_effect=AssertionError("classify_ode")):
                    payload = self.client.post(reverse(slug), preset["values"], **AJAX).json()
                self.assertTrue(payload["ok"], (slug, preset["id"], payload))
                self.assertIn("exact", [t.get("series") for c in payload["charts"] for t in c["traces"]], (slug, preset["id"]))

    def test_warm_up_never_raises(self):
        with mock.patch.object(self.symbolic, "_compute", side_effect=RuntimeError("x")):
            self.symbolic.warm_up(["t*x"])

    def test_the_benchmark_command_prints_a_row_per_problem(self):
        from django.core.management import call_command
        out = io.StringIO()
        with mock.patch.object(self.symbolic, "_run_process", return_value=self.symbolic.Symbolic(reason="not_found")):
            call_command("symbolic_bench", "--timeout", "2", stdout=out)
        text = out.getvalue()
        self.assertIn("time limit: 2 s", text)
        self.assertIn("t^2 + x^2 (Riccati)", text)
        self.assertEqual(text.count("none (not_found)"), len(__import__("strategies.management.commands.symbolic_bench", fromlist=["CASES"]).CASES))
        self.assertNotIn("NOT cached", text)


class SymbolicTimeLimitTests(TestCase):
    """The real time limit (not patched): a Riccati equation must come back at once as "not found"."""

    def setUp(self):
        from . import symbolic
        self.symbolic = symbolic
        symbolic._cache.clear()
        self.addCleanup(symbolic._cache.clear)

    def test_the_limit_is_a_few_seconds(self):
        self.assertLessEqual(self.symbolic.TIMEOUT, 5)

    def test_riccati_is_not_found_within_the_limit(self):
        for f in ("t**2+x**2", "x**2-t"):
            found = self.symbolic.solve(f, 0, 0, 1)
            self.assertEqual(found.status, "none", f)
            self.assertIn(found.reason, ("not_found", "timeout", "invalid"), f)
            self.assertLessEqual(found.compute_seconds, self.symbolic.TIMEOUT + 0.5, f)  # the clock starts when the process is ready

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_the_answer_for_riccati_has_no_exact_chart_and_does_not_hang(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        data = {"t0": "0", "x0": "0", "a": "1", "b": "1", "hp": "0.00001", "d": "0.001", "f": "t**2+x**2"}
        started = time.monotonic()
        payload = self.client.post(reverse(problem.slug), data, **AJAX).json()
        elapsed = time.monotonic() - started
        self.assertTrue(payload["ok"], payload)
        self.assertNotIn("globalerror", [c["id"] for c in payload["charts"]])
        self.assertLess(elapsed, self.symbolic.START_LIMIT)  # never waits for dsolve beyond the limit (the process start is extra)
        self.assertIn("exact_note", payload)


class SymbolicSolutionTests(TestCase):
    """A closed-form solution of a scalar equation found with SymPy (in a process of its own, with a time limit)."""

    BASE = {"t0": "0", "x0": "1", "a": "1", "b": "1", "hp": "0.00001", "d": "0.001"}

    def setUp(self):
        from . import symbolic
        self.symbolic = symbolic
        symbolic._cache.clear()
        patch = mock.patch.object(symbolic, "TIMEOUT", 120)  # a real dsolve on a slow or busy machine: the limit itself is tested below
        patch.start()
        self.addCleanup(patch.stop)
        grace = mock.patch.object(symbolic, "INTEGRAL_GRACE", 30)
        grace.start()
        self.addCleanup(grace.stop)

    def tearDown(self):
        self.symbolic._cache.clear()

    def post(self, f, prefix="", slug="hatanalizicl", **extra):
        values = {**self.BASE, "f": f, **extra}
        translation.activate("en")  # a request to /tr/ leaves Turkish active
        payload = self.client.post(prefix + reverse(slug), values, **AJAX).json()
        self.assertTrue(payload["ok"], payload)
        return payload

    @staticmethod
    def series(payload):
        return [t.get("series") for c in payload["charts"] for t in c["traces"]]

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_logistic_with_r_2_is_explicit_and_drawn(self):
        values = next(x for x in presets_for(next(p for p in PROBLEMS if p.slug == "hatanalizicl")) if x["id"] == "logistic")["values"]
        payload = self.client.post(reverse("hatanalizicl"), {**values, "f": "2*x*(1-x)", "cmp": "on", "msel": "1", "m_s": "on"},
                                   **AJAX).json()
        box = payload["exact_box"]
        self.assertEqual((box["title"], box["type"], box["label"], box["message"]), ("Exact solution", "Separable", None, None))
        self.assertIn(r"e^{- 2 t}", box["latex"])
        self.assertIn("exact", self.series(payload))
        self.assertEqual(payload["comparison"]["columns"][-1], "Final error")
        self.assertTrue(payload["lesson"][-1].startswith("Final error against the exact solution"))
        self.assertLess(float(payload["comparison"]["rows"][0][-1]), 0.05)

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_separable_and_linear(self):
        sep = self.post("t*x")
        self.assertEqual((sep["exact_box"]["type"], sep["exact_box"]["latex"]), ("Separable", r"x{\left(t \right)} = e^{\frac{t^{2}}{2}}"))
        lin = self.post("x+t")
        self.assertEqual(lin["exact_box"]["type"], "First-order linear")  # "1st_exact" comes first in SymPy's list; the linear type is named
        self.assertIn("exact", self.series(lin))
        found = self.symbolic.solve("x+t", 0, 1, 1)
        self.assertIn(r"\int", found.integral_latex)  # the form with the integral left unevaluated is kept (not shown)

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_an_implicit_solution_has_a_formula_and_a_label_only(self):
        payload = self.post("(t+x)/(t-x)", t0="1", x0="0.5", a="0.1", b="0.1", cmp="on", msel="1", m_s="on")
        box = payload["exact_box"]
        self.assertEqual((box["type"], box["label"]), ("Homogeneous", "Closed-form (implicit) solution"))
        self.assertIn("atan", box["latex"])
        self.assertNotIn("exact", self.series(payload))
        self.assertEqual(len(payload["comparison"]["columns"]), 6)  # no final-error column
        self.assertFalse(any("exact solution" in s for s in payload["lesson"]))

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_riccati_has_no_closed_form_and_says_so(self):
        payload = self.post("t**2+x**2", x0="0")
        box = payload["exact_box"]
        self.assertEqual(box["message"], "No closed-form solution was found. Most real problems are like this, which is why "
                                         "numerical methods and a reliable step choice are needed.")
        self.assertIsNone(box["latex"])
        self.assertNotIn("exact", self.series(payload))
        tr = self.post("t**2+x**2", prefix="/tr", x0="0")["exact_box"]
        self.assertEqual(tr["message"], "Bu denklemin kapalı biçimde çözümü bulunamadı. Gerçek problemlerin çoğu böyledir; "
                                        "bu yüzden sayısal yöntemler ve güvenilir adım seçimi gerekir.")
        self.assertEqual(tr["title"], "Kesin çözüm")

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_turkish_type_and_label(self):
        self.assertEqual(self.post("t*x", prefix="/tr")["exact_box"]["type"], "Ayrılabilir")
        self.assertEqual(self.post("x+t", prefix="/tr")["exact_box"]["type"], "Birinci mertebeden lineer")
        imp = self.post("(t+x)/(t-x)", prefix="/tr", t0="1", x0="0.5", a="0.1", b="0.1")["exact_box"]
        self.assertEqual((imp["type"], imp["label"]), ("Homojen", "Kapalı (örtük) çözüm"))

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_a_ready_made_example_keeps_its_own_formula_and_never_runs_sympy(self):
        problem = next(p for p in PROBLEMS if p.slug == "hatanalizicl")
        decay = next(x for x in presets_for(problem) if x["id"] == "decay")["values"]
        with mock.patch.object(self.symbolic, "solve", side_effect=AssertionError("dsolve must not run")):
            payload = self.client.post(reverse("hatanalizicl"), decay, **AJAX).json()
        box = payload["exact_box"]
        self.assertEqual(box["type"], "Separable")
        self.assertIn("100 e^{- 0.5 t}", box["latex"])
        self.assertIn("exact", self.series(payload))

    @override_settings(STEPSIZE_SYMBOLIC=True)
    def test_systems_get_no_symbolic_attempt(self):
        problem = next(p for p in PROBLEMS if p.slug == "nonsisalgocl1")
        with mock.patch.object(self.symbolic, "solve", side_effect=AssertionError("systems have none")):
            payload = self.client.post(reverse(problem.slug), sample_data(problem), **AJAX).json()
        self.assertIsNone(payload["exact_box"])
        linear = next(p for p in PROBLEMS if p.slug == "sisalgocl1")
        oscillator = next(x for x in presets_for(linear) if x["id"] == "oscillator")["values"]
        with mock.patch.object(self.symbolic, "solve", side_effect=AssertionError("systems have none")):
            payload = self.client.post(reverse(linear.slug), oscillator, **AJAX).json()
        self.assertIsNone(payload["exact_box"])  # expm still draws the line
        self.assertIn("exact", self.series(payload))

    def test_off_switch(self):
        with mock.patch.object(self.symbolic, "solve", side_effect=AssertionError("switched off")):
            payload = self.post("t*x")  # STEPSIZE_SYMBOLIC is False in the tests unless a test turns it on
        self.assertIsNone(payload["exact_box"])

    def test_not_implemented_and_other_errors_end_as_not_found(self):
        class Pipe:
            def __init__(self):
                self.sent = []

            def send(self, message):
                self.sent.append(message)

            def close(self):
                pass

        for error in (NotImplementedError("no"), ValueError("bad"), TypeError("odd"), RecursionError("deep")):
            pipe = Pipe()
            with mock.patch.object(self.symbolic, "_compute", side_effect=error):
                self.symbolic._worker(pipe, "t*x", 0, 1, 1)
            kinds = [m[0] for m in pipe.sent]
            self.assertEqual(kinds[:2], ["ready", "result"], error)
            self.assertEqual(pipe.sent[1][1][:2], ("none", "not_found"), error)

    def test_a_time_limit_ends_the_process_and_gives_no_solution(self):
        started = time.monotonic()
        found = self.symbolic.solve("2*x*(1-x)", 0, 0.1, 3, timeout=0.05)  # far too short for dsolve
        self.assertEqual((found.status, found.reason), ("none", "timeout"))
        self.assertLess(time.monotonic() - started, 60)  # the loading of the process is not counted, dsolve was cut off
        self.assertIs(self.symbolic.solve("2*x*(1-x)", 0, 0.1, 3), found)  # cached, also the failure

    def test_the_result_is_cached_by_f_t0_x0_a(self):
        calls = []
        real = self.symbolic._run_process
        def counting(*args):
            calls.append(args)
            return real(*args)
        with mock.patch.object(self.symbolic, "_run_process", counting):
            first = self.symbolic.solve("t*x", 0, 1, 1)
            again = self.symbolic.solve("t*x", 0, 1, 1)
            other = self.symbolic.solve("t*x", 0, 2, 1)
        self.assertIs(first, again)
        self.assertEqual(len(calls), 2)
        self.assertEqual(other.status, "explicit")

    def test_a_solution_that_fails_the_numerical_check_is_not_shown(self):
        eq = self.symbolic._equation("t*x")
        t = self.symbolic._T
        self.assertTrue(self.symbolic._valid_explicit(eq, sp.exp(t**2 / 2), 0, 1, 1))
        self.assertFalse(self.symbolic._valid_explicit(eq, sp.exp(t**2 / 2) + 0.01, 0, 1, 1))  # not a solution
        self.assertFalse(self.symbolic._valid_explicit(eq, sp.exp(t**2 / 2) * sp.sqrt(t - 0.5), 0, 1, 1))  # not real on the interval
        # x' = x^2, x(0) = 1: the solution 1/(1 - t) blows up at t = 1, inside [0, 1.5]
        blow = self.symbolic._equation("x**2")
        self.assertFalse(self.symbolic._valid_explicit(blow, 1 / (1 - t), 0, 1, 1.5))

    def test_the_types(self):
        for f, key in (("t*x", "separable"), ("x+t", "linear"), ("x+t*x**3", "bernoulli"), ("(t+x)/(t-x)", "homogeneous"),
                       ("t**2+x**2", "riccati")):
            self.assertEqual(self.symbolic.classify(f), key, f)


class CodeHasNoSiteLimitsTests(TestCase):
    """The Python code a user copies never carries the site's own step limits (max_steps=...)."""

    def test_python_code_of_every_comparison_and_the_notebooks(self):
        for slug in ("hatanalizicl", "taylorcl", "sisalgocl1", "nonsisalgocl1"):
            problem = next(p for p in PROBLEMS if p.slug == slug)
            data = {**sample_data(problem), "cmp": "on", "msel": "1", "hu": "0.05",
                    **{k: "on" for k in ("m_g", "m_s", "m_u", "m_r", "m_d")}}
            payload = self.client.post(reverse(slug), data, **AJAX).json()
            self.assertTrue(payload["ok"], payload)
            self.assertIn("your_step = ", payload["python"])
            self.assertIn("same_guarantee = ", payload["python"])
            self.assertNotIn("max_steps", payload["python"], slug)
            self.assertNotIn("100001", payload["python"], slug)
        for name in ("ornekler.ipynb", "bos.ipynb"):
            text = (Path(__file__).resolve().parent.parent / "notebooks" / name).read_text(encoding="utf-8")
            self.assertNotIn("max_steps", text, name)


class ActiveTermTests(TestCase):
    """#9: the report says which term of the formula limits each step, in the units of the model."""

    @staticmethod
    def run_preset(slug, preset_id):
        problem = PROBLEMS_BY_SLUG[slug]
        preset = next(p for p in presets_json(problem) if p["id"] == preset_id)
        form = ProblemForm(preset["values"], problem=problem)
        assert form.is_valid(), form.errors
        result, payload = services.run(problem, form.cleaned_data, legacy=False, max_steps=5000, example=preset,
                                       exact=preset.get("exact"))
        return problem, preset, result, payload

    def test_the_active_term_of_the_first_step_box_is_h0_in_every_strategy(self):
        for problem in [p for p in PROBLEMS if not p.is_calc]:
            for preset in presets_json(problem):
                _problem, _preset, result, payload = self.run_preset(problem.slug, preset["id"])
                if not result.rows:
                    continue
                box = payload["report"]["first_step"]
                active = [t for t in box["terms"] if t["active"]]
                where = (problem.slug, preset["id"])
                self.assertEqual(len(active), 1, where)
                self.assertAlmostEqual(active[0]["value"], result.h[0], delta=1e-9 * result.h[0], msg=where)
                self.assertAlmostEqual(box["h0"], result.h[0])
                self.assertEqual(min(t["value"] for t in box["terms"]), active[0]["value"], where)

    def test_cooling_is_limited_by_b_in_the_first_six_steps(self):
        _problem, _preset, result, payload = self.run_preset("taylorcl", "cooling")
        self.assertEqual(result.limits[:6], ["b"] * 6)
        self.assertEqual(result.limits[-1], "T")  # the last step is cut off to land on T
        column = [c["key"] for c in payload["columns"]].index("lim")
        labels = [row[column] for row in payload["rows"]]
        self.assertEqual(labels[:6], ["b"] * 6)
        self.assertIsNone(labels[-1])  # the end point t_N = T has no step
        self.assertIn("The first 6 steps were limited by b", " ".join(payload["lesson"]))
        self.assertIn("the last step was shortened to reach T", " ".join(payload["lesson"]))

    def test_the_active_term_is_in_the_csv_and_excel_columns(self):
        problem, _preset, result, _payload = self.run_preset("taylorcl", "cooling")
        rows, columns = services.xlsx_table(problem, result)
        self.assertIn("lim", [key for key, _plain, _latex in columns])
        self.assertEqual(rows[0]["lim"], "b")

    def test_the_step_chart_marks_the_points_by_the_active_term(self):
        _problem, _preset, _result, payload = self.run_preset("taylorcl", "cooling")
        chart = next(c for c in payload["charts"] if c["id"] == "stepsize")
        self.assertEqual({t["series"] for t in chart["traces"]}, {"limit_b", "limit_delta", "limit_T"})
        from . import palette
        self.assertTrue(set(t["series"] for t in chart["traces"]) <= set(palette.SERIES))

    def test_units_are_in_the_report_the_boxes_and_the_axes(self):
        _problem, _preset, _result, payload = self.run_preset("taylorcl", "cooling")
        report = payload["report"]
        self.assertEqual(dict(report["params"])["h^{*}"], r"10^{-5}\ \text{min}")
        values = {row["symbol"]: row["value"] for row in report["param_table"]}
        self.assertEqual((values["a"], values["b"], values[r"\delta_{L}"]),
                         (r"15\ \text{min}", r"10\ \text{°C}", r"0.01\ \text{°C}"))
        summary = {item["label"]: item["value"] for item in payload["summary"]}
        self.assertEqual(summary["Final temperature"], "20.771 °C")
        self.assertTrue(summary["Smallest step"].endswith(" min"))
        charts = {c["id"]: c for c in payload["charts"]}
        self.assertEqual(charts["solution"]["xaxis"]["title"], "t (min)")
        self.assertEqual(charts["solution"]["yaxis"]["title"], "x: temperature of the body (°C)")
        self.assertEqual(charts["solution"]["traces"][0]["name"], "Taylor (k = 3)")
        self.assertRegex(" ".join(payload["lesson"]), r"0[.,]0066 °C")

    def test_the_local_error_charts_have_the_dashed_delta_line(self):
        _problem, _preset, _result, payload = self.run_preset("taylorcl", "cooling")
        chart = next(c for c in payload["charts"] if c["id"] == "localerror")
        self.assertEqual(chart["hline"], {"y": 0.01, "label": "δ_L"})

    def test_the_model_form_the_variables_and_the_python_code_of_cooling(self):
        problem, preset, _result, payload = self.run_preset("picardcl", "cooling")
        self.assertEqual(preset["values"]["f"], "0.3*(20 - x)")
        self.assertIn("k_{c}", payload["report"]["problem"])
        self.assertIn("6.0 - 0.3 x", payload["report"]["problem"])
        self.assertIn('"0.3*(20 - x)"', payload["python"])
        symbols = [v["symbol"] for v in preset["variables"]]
        self.assertEqual(symbols, ["t", "x", "T_a = 20", "k_c = 0.3"])
        k = next(row for row in self.run_preset("taylorcl", "cooling")[3]["report"]["param_table"] if row["symbol"] == "k")
        self.assertEqual(k["model"], "Taylor method of order 3; the local error is O(h⁴).")

    def test_b_is_the_half_height_of_the_rectangle_around_the_current_point(self):
        _problem, _preset, _result, payload = self.run_preset("taylorcl", "cooling")
        row = next(r for r in payload["report"]["param_table"] if r["symbol"] == "b")
        self.assertIn("R_i = {|t − t_i| ≤ a, |x − x_i| ≤ b}", row["meaning"])
        self.assertEqual(row["model"], "The temperature may change by at most 10 °C in one step.")
        for problem in [p for p in PROBLEMS if not p.is_calc]:
            for preset in presets_json(problem):
                self.assertIn("one step", preset["param_meaning"]["b"], (problem.slug, preset["id"]))

    def test_summary_and_lesson_do_not_break_across_pages(self):
        css = (Path(__file__).parent / "static/site/css/site.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.summary-grid, \.lesson-box \{ break-inside: avoid; \}")
