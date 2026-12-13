"""Bounded two-process pipeline. A document is never shared between threads."""

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from collections import deque
import engine


def init_reader(path, indices, options, safe):
    global read
    doc = engine.pdf.open(str(path), filetype="pdf")
    read = engine.prepare_reader(doc, indices, options, lambda *_: None, {}, safe=safe)


def page(number):
    return read(number)


def ordered(pool, start, stop, reader=page):
    work = deque()
    for number in range(start, stop):
        work.append(pool.submit(reader, number))
        if len(work) == 4:
            yield work.popleft().result()
    for future in work:
        yield future.result()


def process(path, idx, opts, tick, previous, save, metrics, safe=False):
    start = len(previous["parts"]) if previous else 0
    with ProcessPoolExecutor(
        max_workers=2,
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
            results=ordered(pool, start, len(idx)),
        )
