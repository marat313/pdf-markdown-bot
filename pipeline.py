"""Bounded process pipeline. A document is never shared between threads."""

import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from collections import deque
import engine


def worker_count():
    """Explicit opt-in; defaults to serial and limits concurrent OCR memory use."""
    try:
        return max(1, min(8, int(os.getenv("PDFSCAN_WORKERS", "1"))))
    except ValueError:
        return 1


def init_reader(path, indices, options, safe, prepared):
    global read
    doc = engine.pdf.open(str(path), filetype="pdf")
    read = engine.prepare_reader(doc, indices, options, lambda *_: None, {}, safe=safe, prepared=prepared)


def page(number):
    return read(number)


def ordered(pool, start, stop, reader=page, window=4):
    work = deque()
    for number in range(start, stop):
        work.append(pool.submit(reader, number))
        if len(work) >= window:
            yield work.popleft().result()
    for future in work:
        yield future.result()


def resilient(workers, start, stop, factory, recover, reader=page):
    """One outstanding page per child so a dead process identifies its page."""
    from concurrent.futures import wait, FIRST_COMPLETED
    from concurrent.futures.process import BrokenProcessPool
    pools = [factory() for _ in range(workers)]
    free = list(range(workers))
    pending, ready = {}, {}
    cursor = start
    failures = 0
    try:
        while start < stop:
            while free and cursor < min(stop, start + workers * 32):
                slot = free.pop()
                pending[pools[slot].submit(reader, cursor)] = slot, cursor
                cursor += 1
            for future in wait(pending, return_when=FIRST_COMPLETED).done:
                slot, n = pending.pop(future)
                try:
                    ready[n] = future.result()
                except BrokenProcessPool:
                    failures += 1
                    if failures > max(3, workers):
                        raise  # systemic failure, invoke document-level recovery
                    pools[slot].shutdown(wait=True)
                    pools[slot] = factory()
                    ready[n] = recover(n)
                free.append(slot)
            while start in ready:
                yield ready.pop(start)
                start += 1
    finally:
        for pool in pools:
            pool.shutdown(wait=True, cancel_futures=True)


def process(path, idx, opts, tick, previous, save, metrics, safe=False):
    import time
    import reserve
    start = len(previous["parts"]) if previous else 0
    workers = min(worker_count(), max(1, len(idx) - start))
    began = time.monotonic()
    with engine.pdf.open(str(path), filetype="pdf") as doc:
        prepared = engine.preflight(doc, idx, opts, safe)
    metrics.update(workers=workers, preflight_s=time.monotonic()-began)

    def factory():
        return ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn"),
            initializer=init_reader, initargs=(path, idx, opts, safe, prepared))

    def recover(n):
        def alternate(i):
            body, used, flags = reserve.read(path, i, opts, True)
            return body, used, flags + ["после сбоя использован Poppler, сверить"]
        row = engine.prepare_reader(None, idx, opts, lambda *_: None, {},
                                    safe=True, alternate=alternate)(n)
        row[-1]["rescued"] = 1
        return row

    rows = resilient(workers, start, len(idx), factory, recover)
    try:
        return engine.process(None, idx, opts, tick, previous, save, metrics,
                              safe=safe, results=rows)
    finally:
        rows.close()
