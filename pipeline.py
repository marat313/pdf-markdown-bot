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


def init_reader(path, indices, options, safe):
    global read
    doc = engine.pdf.open(str(path), filetype="pdf")
    read = engine.prepare_reader(doc, indices, options, lambda *_: None, {}, safe=safe)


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


def process(path, idx, opts, tick, previous, save, metrics, safe=False):
    start = len(previous["parts"]) if previous else 0
    workers = min(worker_count(), max(1, len(idx) - start))
    metrics["workers"] = workers
    print(f"PDF pipeline workers={workers} remaining={len(idx) - start}", flush=True)
    with ProcessPoolExecutor(
        max_workers=workers,
        mp_context=multiprocessing.get_context("spawn"),
        initializer=init_reader,
        initargs=(path, idx, opts, safe),
    ) as pool:
        return engine.process(
            None,
            idx,
            opts,
            tick,
            previous,
            save,
            metrics,
            safe=safe,
            results=ordered(pool, start, len(idx), window=workers * 2),
        )
