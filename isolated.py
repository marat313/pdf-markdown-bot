"""One disposable interpreter per PDF. Only JSON and files cross the boundary."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import engine
from pipeline import worker_count
from engine import InputError


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def run(folder, path, backend="read"):
    options = json.loads((folder / "options").read_text())

    metrics = {}
    checkpoint = folder / "checkpoint"
    previous = json.loads(checkpoint.read_text()) if checkpoint.exists() else None

    def tick(n, total):
        if (
            n == 0
            or n == total
            or time.monotonic() - tick.last >= 0.25
            or backend != "read"
        ):
            write_json(folder / "progress", [n, total, metrics])
            tick.last = time.monotonic()

    tick.last = 0

    def save(state):
        write_json(checkpoint, state)

    if backend == "poppler":
        import reserve

        result = reserve.process(path, options, tick, previous, save, metrics)
        write_json(folder / "result", result)
        return
    with engine.pdf.open(str(path), filetype="pdf") as doc:
        if doc.needs_pass or not len(doc):
            raise InputError("Проверь пароль и страницы PDF.")
        idx = engine.pages(options["spec"], len(doc))
        if not idx or len(idx) > 1500:
            raise InputError("Выбери от 1 до 1500 страниц в меню «Страницы».")
        tick(len(previous["parts"]) if previous else 0, len(idx))
        if backend in ("read", "safe") and worker_count() > 1 and len(idx) >= 8:
            import pipeline

            result = pipeline.process(
                path, idx, options, tick, previous, save, metrics, safe=backend == "safe"
            )
        else:
            result = engine.process(
                doc, idx, options, tick, previous, save, metrics, safe=backend != "read"
            )
        write_json(folder / "result", result)


def monitor(args, folder, tick, check, stage):
    last = None
    changed = time.monotonic()
    stamp = None
    emitted = 0

    def update():
        nonlocal stamp, last, changed, emitted
        progress = folder / "progress"
        if progress.exists():
            pair = json.loads(progress.read_text())
            if last != pair or time.monotonic() - emitted > 30:
                if last != pair:
                    changed = time.monotonic()
                last = pair
                emitted = time.monotonic()
                tick(*pair)
        checkpoint = folder / "checkpoint"
        if checkpoint.exists() and hasattr(tick, "backup"):
            version = checkpoint.stat().st_mtime_ns
            if version != stamp:
                tick.backup(checkpoint.read_bytes())
                stamp = version

    with subprocess.Popen(
        args,
        env={k: v for k, v in os.environ.items() if k not in ("BOT_TOKEN", "OWNER_ID")},
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as proc:
        try:
            while proc.poll() is None:
                check()
                update()
                if time.monotonic() - changed > 600:
                    return 124
                time.sleep(0.25)
            update()
            failure = folder / "failure"
            if failure.exists():
                print("PDF error", stage, json.loads(failure.read_text()), flush=True)
                failure.unlink()
            if last:
                fields = ("workers", "ocr", "issues", "ocr_calls", "ocr_reuse", "tesseract_s", "raster_s", "extract_s", "prep", "rescued", "slowest_ocr_s", "slowest_page")
                print("PDF timing stage=pages", *(f"{k}={round(last[2].get(k, 0), 3)}" for k in fields), flush=True)
            print("PDF", stage, "exit", proc.returncode, "progress", last, flush=True)
            return proc.returncode
        finally:
            # Stop outstanding OCR processes as well on cancellation or crash.
            if proc.poll() is None or proc.returncode:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


def convert(path, data, options, tick, check, stage):
    with tempfile.TemporaryDirectory(prefix="pdf-job-") as tmp:
        folder = Path(tmp)
        if path is None:
            path = folder / "input.pdf"
            path.write_bytes(data)
        elif os.getenv("PDFSCAN_LOCAL") == "1":
            # Never include the API server's token-bearing directory in process arguments.
            alias = folder / "input.pdf"
            alias.symlink_to(path)
            path = alias
        write_json(folder / "options", options)
        if getattr(tick, "resume", None):
            (folder / "checkpoint").write_bytes(tick.resume)
        original = path
        saved = folder / "checkpoint"
        backends = ["read", "safe", "poppler"]
        if worker_count() > 1:
            backends.insert(2, "serial")
        for backend in backends:
            check()
            if backend != "read":
                for name in ("progress", "error", "result"):
                    (folder / name).unlink(missing_ok=True)
                done = (
                    len(json.loads(saved.read_text())["parts"]) if saved.exists() else 0
                )
                if backend == "safe":
                    stage(
                        f"Пересобираю PDF без предварительного анализа. Сохранено страниц — {done}."
                    )
                    rebuilt = folder / "rebuilt.pdf"
                    if (
                        monitor(
                            ["pdfunite", str(original), str(rebuilt)],
                            folder,
                            tick,
                            check,
                            "repair",
                        )
                        == 0
                    ):
                        path = rebuilt
                elif backend == "serial":
                    stage(f"Повтор в один процесс. Сохранено страниц — {done}.")
                else:
                    path = original
                    stage(f"Перехожу на Poppler. Сохранено страниц — {done}.")
                check()
            code = monitor(
                [sys.executable, __file__, str(folder), str(path), backend],
                folder,
                tick,
                check,
                backend,
            )
            check()
            if code == 0:
                result = json.loads((folder / "result").read_text(encoding="utf8"))
                if (folder / "error").exists():
                    if backend in ("safe", "serial"):
                        continue
                    raise InputError(result)
                if backend in ("safe", "serial"):
                    result[1] += (
                        " Использована пересобранная копия PDF. Сверь сложные фрагменты."
                        if path != original
                        else " Резервное чтение без анализа заголовков."
                    )
                return result
        done = len(json.loads(saved.read_text())["parts"]) if saved.exists() else 0
        raise InputError(
            f"Обработка PDF прервалась и в резервном режиме. Сохранено на сервере до сбоя — {done} стр. Проверь прогресс в браузере."
        )


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    try:
        run(folder, Path(sys.argv[2]), sys.argv[3])
    except InputError as exc:
        (folder / "error").touch()
        write_json(folder / "result", str(exc))
    except Exception as exc:
        import traceback
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        write_json(folder / "failure", [type(exc).__name__, Path(frame.filename).name, frame.lineno])
        sys.exit(1)
