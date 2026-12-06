import sys

from django.apps import AppConfig
from django.conf import settings

# management commands that do not solve anything: SymPy is not warmed up for them
_QUIET_COMMANDS = {"test", "makemigrations", "migrate", "collectstatic", "compilemessages", "makemessages", "check",
                   "shell", "showmigrations", "sqlmigrate", "createsuperuser", "symbolic_bench"}


class StrategiesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "strategies"

    def ready(self):
        """Read the time limit of the symbolic search and load SymPy now, at start-up, not in the first request: the
        search runs in a process forked from this one (it inherits what is loaded here), and the type names of the
        ready-made examples are worked out once, so that no request of an example calls SymPy."""
        from . import symbolic

        symbolic.TIMEOUT = float(getattr(settings, "SYMBOLIC_TIMEOUT", symbolic.TIMEOUT))
        quiet = len(sys.argv) > 1 and sys.argv[1] in _QUIET_COMMANDS
        if getattr(settings, "STEPSIZE_SYMBOLIC", True) and not quiet:
            from .presets import scalar_example_equations

            symbolic.warm_up(scalar_example_equations())
