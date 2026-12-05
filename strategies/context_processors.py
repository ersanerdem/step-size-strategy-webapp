"""Data shared by every page (navigation menus, publications, citations)."""

import hashlib
from functools import cache
from pathlib import Path

from django.utils.translation import gettext_lazy as _

from .catalog import PROBLEMS_BY_SLUG, STRATEGY_BY_THEORY, sidebar_menu

PUBLICATIONS = [  # (title, source, link, authors, year); titles as listed on the original site
    ("A new variable step size algorithm for Cauchy problem", "ScienceDirect",
     "https://doi.org/10.1016/j.amc.2006.06.035",
     "G. Çelik Kızılkan, K. Aydın", 2006),
    ("Step Size Strategies Based on Error Analysis", "DergiPark",
     "https://dergipark.org.tr/en/download/article-file/214950",
     "G. Çelik Kızılkan, K. Aydın", 2005),
    ("Step Size Strategy for The Numerical Integration of Systems of The Linear Systems", "DergiPark",
     "https://dergipark.org.tr/en/pub/sdufeffd/article/134731",
     "G. Çelik Kızılkan, K. Aydın", 2011),
    ("Step Size Strategy for The Numerical Integration of Systems of Differential Equations", "ScienceDirect",
     "https://doi.org/10.1016/j.cam.2011.06.032",
     "G. Çelik Kızılkan, K. Aydın", 2012),
    ("Analysis with Variable Step Size Strategy of Some SIR Epidemic Models", "DergiPark",
     "https://dergipark.org.tr/en/pub/karaelmasfen/article/805968",
     "G. Çelik Kızılkan, A. Duman, K. Aydın", 2016),
    ("The Analysis of The Effect of The Norms in The Step Size Selection for The Numerical Integration", "DergiPark",
     "https://dergipark.org.tr/en/pub/konuralpjournalmath/article/402641",
     "G. Çelik Kızılkan, A. Duman, K. Aydın", 2016),
]

CONFERENCES = [  # newest first
    {
        "event": "ICMME-2021",
        "title": "Analysis of Covid-19 Epidemic in Turkey Using Generalized SEIR Model",
        "place": _("Gazi University, Ankara, September 2021"),
        "authors": "Ersan ERDEM, Gülnur ÇELİK KIZILKAN",
    },
    {
        "event": "ICMME-2019",
        "title": "An Advanced Interactive Web Interface for Step Size Strategies",
        "place": _("Selçuk University, Konya, July 2019"),
        "authors": "Ersan ERDEM, Gülnur ÇELİK KIZILKAN, Ali Osman ÇIBIKDİKEN",
    },
    {
        "event": "ICMME-2017",
        "title": "Creating a Web Interface for Step Size Strategies",
        "place": _("Harran University, Şanlıurfa, May 11–13, 2017"),
        "authors": "Ersan ERDEM, Gülnur ÇELİK KIZILKAN, Ali Osman ÇIBIKDİKEN",
    },
]

TEAM = [
    {
        "name": "Ersan ERDEM",
        "role": _("Master's student (2017), Necmettin Erbakan University, Institute of Science, Department of Mathematics, Konya"),
        "current": _("Currently: PhD student, Necmettin Erbakan University, Institute of Science, Department of Applied Mathematics, Konya"),
        "email": "ersanerdem.ee@gmail.com",
        "photo": "site/img/team/ersan-erdem.jpg",
    },
    {
        "name": "Gülnur ÇELİK KIZILKAN",
        "role": _("Assistant Professor (2017), Necmettin Erbakan University, Faculty of Science, Department of Mathematics and Computer Science, Konya"),
        "current": _("Currently: Associate Professor, Necmettin Erbakan University, Konya"),
        "email": "gckizilkan@erbakan.edu.tr",
        "photo": "",
    },
    {
        "name": "Ali Osman ÇIBIKDİKEN",
        "role": _("Assistant Professor (2017), Necmettin Erbakan University, Faculty of Engineering and Architecture, Department of Computer Engineering, Konya"),
        "current": _("Currently: Assistant Professor, KTO Karatay University, Konya"),
        "email": "ali.osman.cibikdiken@karatay.edu.tr",
        "photo": "graphics/images/aliosman_cibikdiken.jpeg",
    },
]


ARTICLE_URL = "https://dergipark.org.tr/en/pub/konuralpjournalmath/article/618922"
PACKAGE_DOI = "10.5281/zenodo.24655631"

# "How to cite" on the About page. The article has no DOI (DergiPark lists none), so its
# citation points to the DergiPark page; the package has a Zenodo DOI.
CITATIONS = [
    {
        "key": "article",
        "label": _("Journal article (Konuralp Journal of Mathematics, 2019)"),
        "formats": [
            ("APA", "Erdem, E., Çelik Kızılkan, G., & Çıbıkdiken, A. O. (2019). Web application for step size "
                    "strategies. Konuralp Journal of Mathematics, 7(2), 475–485. " + ARTICLE_URL),
            ("BibTeX", "@article{erdem2019web,\n"
                       "  title   = {Web Application for Step Size Strategies},\n"
                       r'  author  = {Erdem, Ersan and {\c{C}}elik K{\i}z{\i}lkan, G{\"u}lnur and '
                       r'{\c{C}}{\i}b{\i}kdiken, Ali Osman},' "\n"
                       "  journal = {Konuralp Journal of Mathematics},\n"
                       "  volume  = {7},\n"
                       "  number  = {2},\n"
                       "  pages   = {475--485},\n"
                       "  year    = {2019},\n"
                       "  url     = {" + ARTICLE_URL + "}\n"
                       "}"),
        ],
    },
    {
        "key": "package",
        "label": _("Python package stepsize-strategies (software)"),
        "formats": [
            ("APA", "Erdem, E. (2026). stepsize-strategies: A priori variable step size strategies for the Euler "
                    "method and Taylor methods [Computer software]. Zenodo. https://doi.org/" + PACKAGE_DOI),
            ("BibTeX", "@software{erdem2026stepsize,\n"
                       "  author    = {Erdem, Ersan},\n"
                       "  title     = {stepsize-strategies: A priori variable step size strategies\n"
                       "               for the Euler method and Taylor methods},\n"
                       "  year      = {2026},\n"
                       "  publisher = {Zenodo},\n"
                       "  doi       = {" + PACKAGE_DOI + "},\n"
                       "  url       = {https://doi.org/" + PACKAGE_DOI + "}\n"
                       "}"),
        ],
    },
]


STATIC_DIR = Path(__file__).resolve().parent / "static"
VERSIONED_ASSETS = ("site/css/site.css", "site/js/site.js", "site/js/solver.js")


@cache
def asset_version() -> str:
    """Short hash of our CSS/JS files, added as ``?v=`` so browsers fetch them again after every update."""
    digest = hashlib.sha256()
    for name in VERSIONED_ASSETS:
        path = STATIC_DIR / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


def navigation(request):
    match = getattr(request, "resolver_match", None)
    active = match.url_name if match else ""
    problem = PROBLEMS_BY_SLUG.get(active)
    if problem is not None:
        active = problem.sim_slug  # the table view (...clf) belongs to the chart view's menu entry
        section = "solver"
    elif active in STRATEGY_BY_THEORY or active == "rkdp":
        section = "theory"
    else:
        section = active
    return {
        "asset_version": asset_version(),
        "nav_sidebar": sidebar_menu(),
        "nav_active": active,
        "nav_section": section,
        "publications": PUBLICATIONS,
        "team": TEAM,
        "conferences": CONFERENCES,
        "citations": CITATIONS,
    }
