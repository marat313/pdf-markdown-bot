import os, re, time, json, threading, queue
from pathlib import Path
import requests
import pymupdf as pdf
import formats, vision, engine
import reading
from engine import InputError, LIMIT, TOKEN, OWNER


def api(method, files=None, **data):
    for attempt in range(3):
        try:
            return request(method, files, **data)
        except requests.RequestException as e:
            code = e.response.status_code if e.response is not None else 0
            if attempt == 2 or (
                code != 429
                and (
                    method
                    not in ("getFile", "getUpdates", "editMessageText", "setWebhook")
                    or (code and code < 500)
                )
            ):
                raise
            delay = attempt + 1
            if code == 429:
                try:
                    delay = int(e.response.json()["parameters"]["retry_after"])
                except (KeyError, ValueError, TypeError):
                    pass
                if delay > 15:
                    raise
            time.sleep(delay)


def request(method, files=None, **data):
    res = requests.post(
        f"https://api.telegram.org/bot{TOKEN}/{method}",
        data=data,
        files=files,
        timeout=(3, 5) if method == "editMessageText" else (10, 100),
    )
    res.raise_for_status()
    return res.json()["result"]


def duration(seconds):
    minutes, seconds = divmod(max(1, round(seconds)), 60)
    return f"{minutes} мин {seconds} с" if minutes else f"{seconds} с"


class Progress:
    def __init__(self, uid, message_id):
        self.uid = uid
        self.message_id = message_id
        self.started = self.last = time.monotonic()
        self.total = 0

    def edit(self, text):
        try:
            api(
                "editMessageText",
                chat_id=self.uid,
                message_id=self.message_id,
                text=text,
            )
            return True
        except (requests.RequestException, ValueError, KeyError):
            return False  # A missed update must never cancel conversion.

    def page(self, done, total):
        now = time.monotonic()
        self.total = total
        if not done:
            self.processing = now
        if now - self.last < 5:
            return
        self.last = now
        percent = done * 100 // total
        blocks = percent // 10
        eta = "Оцениваю время…"
        if done >= 2:
            remaining = (now - self.processing) * (total - done) / done
            eta = "Осталось примерно " + duration(remaining)
        self.edit(
            f"📖 Обрабатываю PDF\n{'🟩' * blocks}{'⬜' * (10 - blocks)} {percent}%"
            f"\n📄 Обработано {done} из {total} страниц\n⏱ {eta}"
        )


MODES = {
    "Стандарт": "standard",
    "⚡ Быстро": "fast",
    "💎 Максимум": "max",
    "🕌 Исламские книги": "islam",
    "Арабские вставки": "ara",
    "Скан OCR": "ocr",
}
OPS = {
    "👁 Проба 3 страниц": "preview",
    "Страницы PDF": "extract",
    "Разделить PDF": "split",
    "Сжать PDF": "compress",
    "PDF с поиском": "search",
    "Собрать PDF": "merge",
    "Картинки": "images",
    "Таблицы CSV": "tables",
    "По главам": "chapters",
    "Части для GPT": "chunks",
    "Сноски": "notes",
    "Отчёт": "report",
    "По частям": "batch",
}
FORMATS = ["md", "docx", "txt", "html", "epub", "pdf"]
LANGS = dict(
    zip(
        [
            "Авто",
            "Русский",
            "English",
            "العربية",
            "O‘zbek",
            "Ўзбек",
            "Кыргыз",
            "Қазақ",
            "Türkçe",
            "فارسی",
        ],
        ["auto"] + vision.LANGS,
    )
)
HOME = [
    ["📚 Режим", "📝 Формат", "🌐 Язык"],
    ["👁 Проба 3 страниц", "🕌 Исламские книги"],
    ["🛠 Инструменты", "Страницы", "Настройки"],
    ["Статус", "Отмена", "Сброс"],
]
DEFAULT = {
    "mode": "standard",
    "lang": "auto",
    "fmt": "md",
    "op": "book",
    "spec": "",
    "size": 25,
}
HELP = (
    "PdfScan 2.1 · отправь PDF, фото, MD, TXT, EPUB или DOCX. До 19 МБ, PDF до 500 страниц. По умолчанию верну Markdown.\n"
    "Сначала выбери режим и формат. Инструмент и диапазон действуют один раз. Подпись к PDF тоже работает, например /islam 13,50-55 или /preview или /max /lang uzb /docx.\n"
    "Управление — /status /cancel /clear /reset. Повтор — /retry или /again. Для продолжения приложи PDF с подписью /from 51. Настройки и очередь в памяти до перезапуска."
)
state = DEFAULT.copy()
pending = queue.Queue(16)
stop = threading.Event()
active = None
last = None
merge = []
waiting = False
gate = threading.RLock()
counts = {"done": 0, "failed": 0, "pages": 0}


class Cancelled(Exception):
    pass


def reply(text, keys=None):
    opts = {}
    if keys:
        opts["reply_markup"] = json.dumps({"keyboard": keys, "resize_keyboard": True})
    return api("sendMessage", chat_id=OWNER, text=text[:4000], **opts)


def options():
    return (
        " · ".join(str(state[k]) for k in ("mode", "fmt", "lang", "op"))
        + " · страницы "
        + (state["spec"] or "все")
    )


def grid(items, width=2):
    a = list(items)
    return [a[i : i + width] for i in range(0, len(a), width)] + [["Меню"]]


def check():
    if stop.is_set():
        raise Cancelled()


def send(name, buf, note=""):
    check()
    if not buf or len(buf) > formats.MAX:
        raise InputError("Пустой или слишком большой результат. Выбери меньше страниц.")
    mime = (
        "text/markdown; charset=utf-8"
        if name.endswith(".md")
        else "application/octet-stream"
    )
    api(
        "sendDocument",
        chat_id=OWNER,
        caption=note[:950],
        files={"document": (name, buf, mime)},
    )


def fetch(d):
    if d.get("file_size", 0) > LIMIT:
        raise InputError("Лимит одного файла — 19 МБ.")
    path = api("getFile", file_id=d["file_id"])["file_path"]
    data = bytearray()
    with requests.get(
        f"https://api.telegram.org/file/bot{TOKEN}/{path}", stream=True, timeout=60
    ) as r:
        r.raise_for_status()
        for chunk in r.iter_content(65536):
            check()
            data.extend(chunk)
            if len(data) > LIMIT:
                raise InputError("Лимит — 19 МБ.")
    return bytes(data)


def parse(opts, caption):
    if not caption.startswith("/"):
        return opts
    tokens = iter(caption.lower().split())
    for arg in tokens:
        key = arg.lstrip("/")
        if key in MODES.values():
            opts["mode"] = key
        elif key in FORMATS:
            opts["fmt"] = key
        elif key in OPS.values() and key != "merge":
            opts["op"] = key
            if key in ("split", "batch"):
                opts["size"] = max(1, min(500, int(next(tokens, "25"))))
        elif key == "from":
            opts["spec"] = str(int(next(tokens, "0"))) + "-"
        elif key == "lang":
            lang = next(tokens, "")
            if lang not in LANGS.values():
                raise InputError("Выбери язык в меню.")
            opts["lang"] = lang
        elif re.fullmatch(r"[\d,–-]+", key):
            opts["spec"] = key
        else:
            raise InputError("Не понял подпись. Пример /islam 13,50-55")
    return opts


def enqueue(d, opts):
    pending.put_nowait((d, opts))
    if active or pending.qsize() > 1:
        try:
            reply(f"Добавлено в очередь. Ожидают — {pending.qsize()}.")
        except requests.RequestException:
            pass


def dispatch(m):
    global waiting
    chat = m.get("chat", {})
    if chat.get("type") != "private":
        return
    uid = chat["id"]
    text = m.get("text", "").strip()
    if text == "/id":
        return api("sendMessage", chat_id=uid, text=f"Твой Telegram ID — {uid}")
    if str(uid) != OWNER:
        return api(
            "sendMessage",
            chat_id=uid,
            text="Доступ закрыт. Команда /id покажет твой ID.",
        )
    if text == "/version":
        build = os.getenv("RENDER_GIT_COMMIT", "")[:8]
        ready = Path("q.txt").exists() and Path("meta.xml").exists()
        return reply(
            f"PdfScan 2.1 · {build} · Tanzil "
            + ("подключён" if ready else "недоступен"),
            HOME,
        )
    if text in ["/cancel", "Отмена"]:
        if active:
            stop.set()
            return reply("Остановлю после текущего этапа. /clear очищает очередь.")
        merge.clear()
        state["op"] = "book"
        waiting = False
        return reply("Нет активной конвертации. Выбор инструмента отменён.", HOME)
    if text == "/clear":
        while True:
            try:
                pending.get_nowait()
                pending.task_done()
            except queue.Empty:
                break
        merge.clear()
        state["op"] = "book"
        return reply("Очередь очищена.", HOME)
    if text in ["/start", "/help", "Меню", "/menu", "Сброс", "/reset"]:
        waiting = False
        if text in ("Сброс", "/reset"):
            state.update(DEFAULT)
            merge.clear()
        return reply(HELP + "\n" + options(), HOME)
    if text in ("Статус", "/status", "/stats"):
        job = active
        summary = job["status"] if job else "Свободен"
        return reply(
            f"{summary}\nВ очереди — {pending.qsize()}. С запуска готово — {counts['done']}, страниц — {counts['pages']}, ошибок — {counts['failed']}.\n"
            + options(),
            HOME,
        )
    if text == "Настройки":
        return reply(
            options()
            + "\nНастройки сбрасываются после сна сервера. Для разовой настройки используй подпись к файлу.",
            HOME,
        )
    if text == "📚 Режим":
        return reply(
            "Быстрый режим пропускает очистку. Максимум включает повторное OCR сканов. Исламский добавляет сверку ссылок. Скан OCR распознаёт всё заново.",
            grid(MODES),
        )
    if text == "🌐 Язык":
        return reply(
            "Язык распознавания сканов. Для узбекских книг выбери конкретную письменность.",
            grid(LANGS),
        )
    if text == "📝 Формат":
        return reply(
            "PDF из текста меняет вёрстку. Для сохранения страниц выбери инструмент «Страницы PDF».",
            grid([x.upper() for x in FORMATS], 3),
        )
    if text == "🛠 Инструменты":
        return reply(
            "Выбери действие со следующим файлом. Части PDF по 25 страниц, для GPT по 30 000 символов.",
            grid(OPS),
        )
    if text == "Страницы":
        waiting = True
        return reply("Введи номера страниц PDF. Пример 1,13,50-55 или 101-")
    if text in MODES:
        state["mode"] = MODES[text]
    elif text in LANGS:
        state["lang"] = LANGS[text]
    elif text.lower() in FORMATS:
        state["fmt"] = text.lower()
    elif text in OPS:
        state["op"] = OPS[text]
        if state["op"] == "merge":
            merge.clear()
            return reply(
                "Пришли 2–8 PDF по порядку, суммарно до 30 МБ. Потом нажми «Готово».",
                [["Готово", "Сброс"]],
            )
    elif text == "Готово" and state["op"] == "merge":
        if len(merge) < 2:
            return reply("Нужно хотя бы два PDF.")
        enqueue(list(merge), dict(state))
        merge.clear()
        state.update(op="book", spec="")
        return reply("Собираю PDF.", HOME)
    elif text in ("/retry", "/again"):
        if not last:
            return reply("Пришли файл ещё раз. После перезапуска история очищается.")
        d, o, issues = last
        if text == "/retry" and not issues:
            return reply("Нет отмеченных страниц.")
        return enqueue(
            d,
            dict(o, mode="max", spec=",".join(str(i + 1) for i in issues), op="book")
            if text == "/retry"
            else dict(state),
        )
    elif waiting and re.fullmatch(r"[\d, –-]+", text):
        state["spec"] = text.replace(" ", "")
        waiting = False
    else:
        d = m.get("document")
        if m.get("photo"):
            d = dict(m["photo"][-1], file_name="photo.jpg")
        if not d:
            return reply(HELP, HOME)
        if state["op"] == "merge":
            if len(merge) >= 8 or not d.get("file_name", "").lower().endswith(".pdf"):
                return reply("Можно добавить до восьми PDF.")
            merge.append(d)
            return reply(f"Добавлено PDF — {len(merge)}.")
        opt = parse(dict(state), m.get("caption", "").strip())
        enqueue(d, opt)
        state.update(op="book", spec="")
        waiting = False
        return
    return reply(options() + "\nПришли файл.", HOME)


def convert_job(d, o, job):
    global last
    status = reply("📖 PdfScan 2.1 · загружаю файл…")
    progress = Progress(OWNER, status["message_id"])

    def tick(n, total):
        check()
        job["status"] = f"{n} из {total} · {n * 100 // total}%"
        if n < total:
            progress.page(n, total)

    def process():
        global last
        if isinstance(d, list):
            with pdf.open() as out:
                size = 0
                for n, item in enumerate(d):
                    tick(n, len(d))
                    data = fetch(item)
                    size += len(data)
                    if size > 30000000:
                        raise InputError("Суммарный лимит — 30 МБ.")
                    with pdf.open(stream=data, filetype="pdf") as src:
                        if src.needs_pass or len(src) + len(out) > 500:
                            raise InputError("Проверь пароль и лимит 500 страниц.")
                        out.insert_pdf(src)
                send("merged.pdf", out.tobytes(garbage=1, deflate=True))
            return
        data = fetch(d)
        name = (
            re.sub(r"[^\w .-]", "_", Path(d.get("file_name") or "book.pdf").stem)[:85]
            or "book"
        )
        ext = Path(d.get("file_name") or "book.pdf").suffix.lower()[1:]
        op = o["op"]
        fmt = o["fmt"]
        assets = {}
        if ext in ("jpg", "jpeg", "png", "webp", "tiff", "bmp"):
            data = formats.photo(data)
            ext = "pdf"
        if ext in ("md", "docx", "epub", "txt"):
            if op not in ("book", "chapters", "chunks", "notes", "report"):
                raise InputError("Для этого инструмента пришли PDF.")
            text = engine.clean_text(formats.upload_text(data, ext))
            if len(text) > 3500000:
                raise InputError("Раздели текст на части до 3,5 млн символов.")
            if not text.strip():
                raise InputError("Нет текстового слоя. Пришли PDF или фото.")
            if ext == "md" and fmt == "md":
                name += "-utf8"
            note = f"Слов — {len(text.split())}."
            report = note + "\n" + ", ".join(engine.problems(text))
            if o["mode"] == "islam":
                report += "\nTanzil Project https://tanzil.net/\n" + "\n".join(
                    engine.checkrefs.check(text)
                )
            issues = []
            sources = []
        elif b"%PDF-" in data[:1024]:
            with pdf.open(stream=data, filetype="pdf") as doc:
                if doc.needs_pass or not len(doc):
                    raise InputError("Проверь пароль и страницы PDF.")
                idx = engine.pages(o["spec"], len(doc))
                if op == "preview" and len(idx) > 3:
                    idx = [idx[0], idx[len(idx) // 2], idx[-1]]
                if len(idx) > 500:
                    raise InputError("Выбери до 500 страниц за раз.")
                if op in ("tables", "images", "split", "compress", "extract", "search"):
                    suffix, buf = formats.tools(
                        doc, idx, op, o["lang"], tick, o["size"]
                    )
                    if (
                        op == "compress"
                        and len(buf) >= len(data)
                        and len(idx) == len(doc)
                    ):
                        return send(
                            name + "-original.pdf",
                            data,
                            "Сжатие без потери качества не уменьшило размер.",
                        )
                    return send(name + "-" + op + "." + suffix, buf)
                saved = 0

                def checkpoint(parts):
                    nonlocal saved
                    segment = parts[saved:]
                    send(
                        f"{name}-{segment[0][0] + 1}-{segment[-1][0] + 1}.md",
                        engine.markdown_bytes(
                            reading.embed(
                                engine.assemble(segment),
                                {
                                    k: v
                                    for k, v in assets.items()
                                    if int(k[1:].split("-")[0])
                                    in {num + 1 for num, _ in segment}
                                },
                            )
                        ),
                        f"Сохранено по стр. {segment[-1][0] + 1}."
                        + (
                            f" Продолжить — прикрепи PDF с /from {idx[len(parts)] + 1}."
                            if len(parts) < len(idx)
                            else " Последняя часть."
                        ),
                    )
                    saved = len(parts)

                parts, note, report, sources, issues = engine.process(
                    doc, idx, o, tick, checkpoint, assets
                )
                counts["pages"] += len(idx)
                if op == "batch":
                    if saved < len(parts):
                        checkpoint(parts)
                    if sources:
                        send(
                            name + "-original.pdf",
                            formats.selected(doc, sources),
                            "Страницы для сверки",
                        )
                    last = (d, o, issues)
                    return send(name + "-report.txt", report.encode("utf-8-sig"))
                text = engine.assemble(parts)
                if op == "preview":
                    name += "-preview"
                    note += " /again — повторить файл с текущими настройками."
        else:
            raise InputError("Поддерживаются PDF, фото, MD, TXT, DOCX и EPUB.")
        last = (d, o, issues)
        if op in ("chapters", "chunks"):
            send(name + ".zip", engine.chunks(text, op, 30000), note)
        elif op != "report":
            if op == "notes":
                text = engine.footnotes(text)
                note += " Только вероятные сноски."
            if assets and fmt == "md" and op != "notes":
                text = reading.embed(text, assets)
            if not (assets and fmt == "html"):
                send(name + "." + fmt, formats.export(text, fmt), note)
            if assets:
                send(
                    name + "-read.html",
                    reading.reader([(i + 1, v) for i, v in parts], assets, name),
                    "Для чтения · вставки из исходного PDF, без подмены текста.",
                )
        if op == "report" or issues or o["mode"] in ("max", "islam", "ara"):
            send(
                name + "-report.txt",
                report.encode("utf-8-sig"),
                "Проверка · /retry для повтора отмеченных страниц."
                if issues
                else "Проверка",
            )
        if sources:
            try:
                with pdf.open(stream=data, filetype="pdf") as doc:
                    send(
                        name + "-original.pdf",
                        formats.selected(doc, sources),
                        "Сверяй арабский текст с оригиналом. Номера в отчёте относятся к исходной книге.",
                    )
            except Cancelled:
                raise
            except Exception:
                reply("Для сверки открой исходный PDF, копия страниц недоступна.")

    try:
        process()
        counts["done"] += 1
        progress.edit(
            "✅ Готово · 100% · " + duration(time.monotonic() - progress.started)
        )
    except Cancelled:
        progress.edit("Остановлено. " + job["status"])
    except Exception as exc:
        counts["failed"] += 1
        print("Job", type(exc).__name__)
        msg = (
            str(exc)
            if isinstance(exc, InputError)
            or type(exc) == ValueError
            and re.match("[А-Я]", str(exc))
            else "Не удалось обработать файл. Проверь формат или пришли меньшую часть."
        )
        if not progress.edit("⚠️ " + msg):
            reply(msg)


def worker():
    global active
    while True:
        d, o = pending.get()
        stop.clear()
        active = {"status": "Загрузка"}
        try:
            convert_job(d, o, active)
        except Exception as exc:
            print("Worker", type(exc).__name__)
        finally:
            active = None
            pending.task_done()
            pdf.TOOLS.store_shrink(100)


def handle(m):
    with gate:
        try:
            dispatch(m)
        except (InputError, ValueError):
            reply("Проверь команду, язык и номера страниц. /help")
        except queue.Full:
            reply("Очередь заполнена. /status")


def serve(url):
    import hmac, json, threading
    from collections import deque
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    secret = hmac.digest(TOKEN.encode(), b"telegram-webhook-v1", "sha256").hex()
    seen = deque(maxlen=512)
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code):
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            self.reply(200 if self.path in ("/", "/health") else 404)

        def do_POST(self):
            supplied = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if self.path != "/telegram" or not hmac.compare_digest(
                supplied.encode(), secret.encode()
            ):
                return self.reply(403)
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1048576:
                    return self.reply(413)
                update = json.loads(self.rfile.read(size))
                key = int(update["update_id"])
                message = update.get("message")
            except (ValueError, KeyError, TypeError):
                return self.reply(400)
            with lock:
                if message and key not in seen:
                    try:
                        handle(message)
                    except requests.RequestException:
                        return self.reply(503)
                    seen.append(key)
            self.reply(200)

    server = ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "10000"))), Handler)
    try:
        api(
            "setWebhook",
            url=url.rstrip("/") + "/telegram",
            secret_token=secret,
            allowed_updates='["message"]',
            max_connections=1,
        )
    except requests.RequestException:
        raise SystemExit("Webhook failed. Check BOT_TOKEN and network.") from None
    threading.Thread(target=worker, daemon=True).start()
    print("Webhook ready")
    server.serve_forever()


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Задай BOT_TOKEN")
    if os.getenv("RENDER_EXTERNAL_URL"):
        serve(os.environ["RENDER_EXTERNAL_URL"])
    threading.Thread(target=worker, daemon=True).start()
    offset = 0
    while True:
        try:
            for update in api("getUpdates", offset=offset, timeout=40, limit=1):
                offset = update["update_id"] + 1
                if "message" in update:
                    handle(update["message"])
        except Exception as e:
            print("Telegram", type(e).__name__)
            time.sleep(5)
