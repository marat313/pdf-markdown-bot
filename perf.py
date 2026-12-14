"""Per-reader counters. No page contents or paths in diagnostics."""
from collections import Counter, OrderedDict
from threading import local
from time import monotonic
import hashlib
import subprocess

_ctx = local()


def begin():
    _ctx.values = Counter()
    _ctx.cache = OrderedDict()


def measure(name, fn, *args, **kwargs):
    start = monotonic()
    try:
        return fn(*args, **kwargs)
    finally:
        if hasattr(_ctx, "values"):
            _ctx.values[name] += monotonic() - start


def counters():
    return getattr(_ctx, "values", Counter()).copy()


def recognize(png, args, timeout):
    cache = getattr(_ctx, "cache", None)
    if cache is not None and "pdf" not in args:
        key = (tuple(args), hashlib.sha256(png).digest())
        if key in cache:
            cache.move_to_end(key)
            _ctx.values["ocr_reuse"] += 1
            return cache[key]
    else:
        cache = None
    if hasattr(_ctx, "values"):
        _ctx.values["ocr_calls"] += 1
    out = measure("tesseract_s", subprocess.run,
                  ["tesseract", "stdin", "stdout", *args], input=png,
                  capture_output=True, check=True, timeout=timeout).stdout
    if cache is not None and len(out) <= 32768:
        cache[key] = out
        if len(cache) > 128:
            cache.popitem(last=False)
    return out


def usage():
    import resource
    # CPU covers terminated subprocesses, including failed attempts and OCR.
    parent, children = [resource.getrusage(who) for who in
                        (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    cpu = sum(r.ru_utime + r.ru_stime for r in (parent, children))
    return cpu, max(parent.ru_maxrss, children.ru_maxrss)
