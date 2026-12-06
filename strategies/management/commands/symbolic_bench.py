"""``python manage.py symbolic_bench``: how long the symbolic search for an exact solution takes on this machine
(run it on the server: PythonAnywhere's CPU is not the developer's)."""

import time

from django.conf import settings
from django.core.management.base import BaseCommand

CASES = (  # (name, f, t0, x0, a)
    ("t*x (separable)", "t*x", 0, 1, 1),
    ("x + t (linear)", "x + t", 0, 1, 1),
    ("2x(1 - x) (logistic)", "2*x*(1 - x)", 0, 0.1, 3),
    ("x + t*x^3 (Bernoulli)", "x + t*x**3", 0, 1, 0.5),
    ("(t+x)/(t-x) (implicit)", "(t+x)/(t-x)", 1, 0.5, 0.1),
    ("t^2 + x^2 (Riccati)", "t**2 + x**2", 0, 0, 1),
    ("x^2 - t (Riccati)", "x**2 - t", 0, 0, 1),
)


class Command(BaseCommand):
    help = "Time the symbolic exact-solution search (SymPy dsolve in a process with a time limit)."

    def add_arguments(self, parser):
        parser.add_argument("--timeout", type=float, default=None, help="seconds (default: settings.SYMBOLIC_TIMEOUT)")

    def handle(self, *args, **options):
        from strategies import symbolic

        write = self.stdout.write
        timeout = options["timeout"] if options["timeout"] is not None else float(settings.SYMBOLIC_TIMEOUT)
        symbolic.TIMEOUT = timeout
        started = time.perf_counter()
        symbolic.warm_up()
        write(f"mechanism: separate process (start method: {symbolic._context().get_start_method()}), "
              f"killed after the limit; no signals, no threads")
        write(f"time limit: {timeout:g} s (SYMBOLIC_TIMEOUT); SymPy load + warm-up: {time.perf_counter() - started:.2f} s\n")
        header = f"{'problem':26} {'result':22} {'search':>8} {'total':>8} {'again':>8}"
        write(header)
        write("-" * len(header))
        slow = 0
        symbolic._cache.clear()
        for name, f, t0, x0, a in CASES:
            first = symbolic.solve(f, t0, x0, a)
            begin = time.perf_counter()
            again = symbolic.solve(f, t0, x0, a)  # from the cache
            cached = time.perf_counter() - begin
            result = first.status if first.status != "none" else f"none ({first.reason})"
            if first.reason == "timeout":
                slow += 1
            search = f">{timeout:g}s" if first.reason == "timeout" else f"{first.compute_seconds:.2f}s"
            write(f"{name:26} {result:22} {search:>8} {first.seconds:7.2f}s {cached * 1000:6.1f}ms"
                  + ("" if again is first else "  (NOT cached)"))
        write("\nsearch: from the process being ready to the answer (what the limit counts); total: with the process start;")
        write("again: the same problem asked a second time (cache, no SymPy).")
        if slow:
            write(f"{slow} problem(s) hit the limit: raise SYMBOLIC_TIMEOUT or accept 'not found' for them.")
