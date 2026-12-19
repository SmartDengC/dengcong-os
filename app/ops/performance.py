"""Opt-in process aggregates. Never retain request text, evidence, IDs or provider payloads."""
import atexit
import json
import math
import os
import sys
from collections import Counter, defaultdict, deque
from contextlib import contextmanager
from functools import wraps
from statistics import median
from threading import Lock
from time import perf_counter


class Performance:
    def __init__(self):
        self.lock = Lock()
        self.counts = Counter()
        self.samples = defaultdict(lambda: deque(maxlen=256))

    def usage(self, characters, usage):
        with self.lock:
            self.counts["input_chars"] += characters
            self.counts["responses"] += 1
            for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
                value = usage.get(field) if isinstance(usage, dict) else None
                if type(value) is int and 0 <= value < 2**63:
                    self.counts[field] += value
                    self.counts[field + "_reported"] += 1

    def snapshot(self):
        with self.lock:
            report = dict(self.counts)
            durations = {key: sorted(values) for key, values in self.samples.items()}
        for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
            report.setdefault(field, None)
        report["latency"] = {
            name: {"samples": len(values), "median_ms": round(median(values), 2),
                   "p95_ms": round(values[math.ceil(0.95 * len(values)) - 1], 2)}
            for name, values in durations.items()
        }
        return report

    def emit(self):
        if self.counts:
            try:
                print(json.dumps({"performance": self.snapshot()}), file=sys.stderr)
            except (OSError, ValueError):
                pass


metrics = Performance() if os.getenv("DENGCONG_PERF_METRICS") == "1" else None
if metrics is not None:
    atexit.register(metrics.emit)


@contextmanager
def measure(stage):
    collector = metrics
    if collector is None:
        yield
        return
    start = perf_counter()
    ok = False
    try:
        yield
        ok = True
    finally:
        elapsed = (perf_counter() - start) * 1000
        with collector.lock:
            collector.samples[stage].append(elapsed)
            collector.counts[stage + "_calls"] += 1
            if not ok:
                collector.counts[stage + "_errors"] += 1
            emit = stage in ("decision", "context", "model") and collector.counts[stage + "_calls"] % 20 == 0
        if emit:
            collector.emit()


def timed(stage):
    def decorate(fn):
        @wraps(fn)
        async def run(*args, **kwargs):
            with measure(stage):
                return await fn(*args, **kwargs)
        return run
    return decorate
