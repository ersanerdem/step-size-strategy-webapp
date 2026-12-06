"""Colab notebooks that carry the site's "Python code".

Every code cell is produced by ``services.python_code``, the function behind the "Python code" box of
the solver pages, so the notebooks cannot drift away from the site:

* ``notebooks/ornekler.ipynb``: one cell per ready-made example and strategy (built by
  ``scripts/build_examples_notebook.py``; ``tests`` check that the committed file is up to date);
* ``notebooks/bos.ipynb``: an empty notebook the visitor pastes the code of their own problem into;
* a notebook for the problem a visitor entered (the ".ipynb" download).
"""

from __future__ import annotations

from django.utils import translation
from django.utils.translation import gettext as _

from . import services
from .catalog import PROBLEMS, Problem
from .forms import ProblemForm
from .presets import presets_for

COLAB_BASE = "https://colab.research.google.com/github/ersanerdem/step-size-strategy-webapp/blob/main/notebooks/"
EXAMPLES_FILE = "ornekler.ipynb"
BLANK_FILE = "bos.ipynb"
EXAMPLES_URL = COLAB_BASE + EXAMPLES_FILE
BLANK_URL = COLAB_BASE + BLANK_FILE

PIP_INSTALL = "!pip install stepsize-strategies"
NOTEBOOK_LANGUAGE = "tr"


def cell_id(problem: Problem, preset_id: str) -> str:
    """Readable and stable id of an example's cell, e.g. ``taylor-rlc`` or ``nonlinear3-sir``;
    it follows ``#scrollTo=`` in the Colab address. Both solver modes of a page share it."""
    return f"{problem.key}-{preset_id}"


def example_url(problem: Problem, preset_id: str) -> str:
    return f"{EXAMPLES_URL}#scrollTo={cell_id(problem, preset_id)}"


def example_problems() -> list[Problem]:
    """The solver pages that have examples, in the order of the site (one per strategy and size)."""
    return [p for p in PROBLEMS if not p.is_calc and presets_for(p)]


def preset_data(problem: Problem, preset: dict) -> dict:
    """The validated inputs of a preset, as the solver page would post them."""
    form = ProblemForm({name: str(value) for name, value in preset["values"].items()}, problem=problem)
    if not form.is_valid():
        raise ValueError(f"{problem.slug} / {preset['id']}: {form.errors.as_json()}")
    return form.cleaned_data


def code_cell_source(code: str) -> str:
    """The site's code plus the call that draws the result (matplotlib is part of Colab)."""
    return code.rstrip("\n") + "\n\nsol.plot()"


# --------------------------------------------------------------------------- notebook pieces


def _lines(text: str) -> list[str]:
    return text.strip("\n").splitlines(keepends=True)


def markdown_cell(text: str, cid: str) -> dict:
    return {"cell_type": "markdown", "id": cid, "metadata": {"id": cid}, "source": _lines(text)}


def code_cell(text: str, cid: str) -> dict:
    return {"cell_type": "code", "id": cid, "metadata": {"id": cid}, "execution_count": None, "outputs": [],
            "source": _lines(text)}


def notebook(cells: list[dict], name: str) -> dict:
    return {
        "cells": cells,
        "metadata": {"colab": {"name": name, "provenance": []}, "kernelspec": {"display_name": "Python 3",
                     "language": "python", "name": "python3"}, "language_info": {"name": "python"}},
        "nbformat": 4,
        "nbformat_minor": 5,
    }


# --------------------------------------------------------------------------- the notebooks


def examples_notebook() -> dict:
    """``notebooks/ornekler.ipynb``: a heading per strategy, then every example of it."""
    with translation.override(NOTEBOOK_LANGUAGE):
        cells = [
            markdown_cell(
                "# Hazır örnekler: Python kodu\n\n"
                "Sitedeki ([stepsizestrategies.pythonanywhere.com](https://stepsizestrategies.pythonanywhere.com)) "
                "her hazır örneğin \"Python kodu\" kutusu, her strateji için burada bir hücre olarak durur. "
                "Hücreler sitedeki kodla birebir aynıdır; çalıştırınca sitedeki sayıları verir.\n\n"
                "Hata sınırı δ_L olan stratejilerin hücrelerinde, stratejinin altında aynı yöntemin sabit adımlı "
                "karşılaştırması da bulunur: stratejinin en küçük adımıyla (aynı garanti) ve strateji kadar adımla "
                "(`sss.baselines`, paket 0.2.1 ve sonrası).\n\n"
                "Bir hücrenin altındaki `sol.plot()` çizimi çözümü ve adım uzunluklarını gösterir. "
                "Kendi problemini denemek için siteden \"Colab'da dene\" düğmesini kullan.",
                "giris",
            ),
            code_cell(PIP_INSTALL, "kurulum"),
        ]
        for problem in example_problems():
            heading = str(problem.title) + (f" ({problem.size_label})" if problem.size_label else "")
            if problem.method == "taylor":
                heading += " · k = 3"
            cells.append(markdown_cell(f"## {heading}", f"baslik-{problem.key}"))
            for preset in presets_for(problem):
                cid = cell_id(problem, preset["id"])
                cells.append(markdown_cell(f"**{preset['title']}**\n\n{preset['description']}", f"aciklama-{cid}"))
                code = services.python_code(problem, {**preset_data(problem, preset), "m_g": True, "m_s": True, "m_u": False},
                                            legacy=False, compare=True)
                cells.append(code_cell(code_cell_source(code), cid))
    return notebook(cells, EXAMPLES_FILE)


def blank_notebook() -> dict:
    """``notebooks/bos.ipynb``: install the package, then paste the code copied from the site."""
    return notebook(
        [
            code_cell(PIP_INSTALL, "kurulum"),
            code_cell("# Siteden kopyaladığın kodu bu hücreye yapıştır ve çalıştır (Ctrl+V, ardından Shift+Enter).",
                      "kod"),
            markdown_cell(
                "Kod, [stepsizestrategies.pythonanywhere.com](https://stepsizestrategies.pythonanywhere.com) "
                "sitesindeki \"Python kodu\" kutusundan gelir. Sonucu çizmek için koda `sol.plot()` ekleyebilirsin.",
                "not",
            ),
        ],
        BLANK_FILE,
    )


def problem_notebook(problem: Problem, code: str, title: str | None = None) -> dict:
    """A notebook with the code of the problem a visitor entered (the language of the page)."""
    title = title or str(problem.title)
    return notebook(
        [
            markdown_cell(f"# {title}\n\n" + _("Code generated by stepsizestrategies.pythonanywhere.com for the problem "
                                               "you entered."), "baslik"),
            code_cell(PIP_INSTALL, "kurulum"),
            code_cell(code_cell_source(code), "kod"),
        ],
        f"{problem.sim_slug}.ipynb",
    )
