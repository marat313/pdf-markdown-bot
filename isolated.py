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
from engine import InputError


def write_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def run(folder, path):
    options = json.loads((folder / "options").read_text())

    def tick(n, total):
        write_json(folder / "progress", [n, total])

    with engine.pdf.open(str(path), filetype="pdf") as doc:
        if doc.needs_pass or not len(doc):
            raise InputError("Проверь пароль и страницы PDF.")
        idx = engine.pages(options["spec"], len(doc))
        if not idx or len(idx) > 1500:
            raise InputError("Выбери от 1 до 1500 страниц в меню «Страницы».")
        tick(0, len(idx))
        result = engine.process(doc, idx, options, tick)
        write_json(folder / "result", result)


def monitor(args, folder, tick, check, stage):
    last = None
    changed = time.monotonic()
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
                progress = folder / "progress"
                if progress.exists():
                    pair = json.loads(progress.read_text())
                    if pair != last:
                        tick(*pair)
                        last = pair
                        changed = time.monotonic()
                if time.monotonic() - changed > 600:
                    raise InputError(
                        "Этап занял больше 10 минут. Попробуй меньший диапазон страниц."
                    )
                time.sleep(0.25)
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
        write_json(folder / "options", options)
        for attempt in range(2):
            check()
            code = monitor(
                [sys.executable, __file__, str(folder), str(path)],
                folder,
                tick,
                check,
                "read",
            )
            check()
            if code == 0:
                result = json.loads((folder / "result").read_text(encoding="utf8"))
                if (folder / "error").exists():
                    raise InputError(result)
                if attempt:
                    result[1] += (
                        " Использована пересобранная копия PDF. Сверь сложные фрагменты."
                    )
                return result
            if attempt or code not in (-11, -6, 139, 134, 1):
                break
            stage("Повторная попытка · пересобираю копию PDF…")
            for name in ("progress", "error", "result"):
                (folder / name).unlink(missing_ok=True)
            rebuilt = folder / "rebuilt.pdf"
            if monitor(
                ["pdfunite", str(path), str(rebuilt)], folder, tick, check, "repair"
            ):
                break
            path = rebuilt
            stage("Открываю пересобранную копию PDF…")
        raise InputError(
            "Обработка PDF прервалась. Попробуй выбрать несколько страниц или другую копию книги."
        )


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    try:
        run(folder, Path(sys.argv[2]))
    except InputError as exc:
        (folder / "error").touch()
        write_json(folder / "result", str(exc))
    except Exception as exc:
        print("PDF error", type(exc).__name__)
        sys.exit(1)
