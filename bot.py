import os, re, time, json, threading, queue
from pathlib import Path
import requests
import transport
import pymupdf as pdf
import formats, vision, engine, study, uploads, isolated
import io, zipfile
from engine import InputError, TOKEN, OWNER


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


request = transport.request


def duration(seconds):
    minutes, seconds = divmod(max(1, round(seconds)), 60)
    return f"{minutes} мин {seconds} с" if minutes else f"{seconds} с"


class Progress:
    def __init__(self, uid, message_id):
        self.uid = uid
        self.message_id = message_id
        self.processing = self.started = self.last = time.monotonic()
        self.total = 0
        self.last_text = None
        self.last_fallback = float("-inf")

    def edit(self, text):
        if not self.message_id:
            return False
        if text == self.last_text:
            return True
        try:
            api(
                "editMessageText",
                chat_id=self.uid,
                message_id=self.message_id,
                text=text,
            )
            self.last_text = text
            return True
        except (requests.RequestException, ValueError, KeyError) as exc:
            # Log only the error class/status, never URLs, tokens or book text.
            response = getattr(exc, "response", None)
            code = response.status_code if response is not None else 0
            print("Progress edit failed", type(exc).__name__, code, flush=True)
            return False

    def show(self, text, keys=None):
        """One bounded fallback if editing a lost status message fails."""
        if self.edit(text):
            return True
        now = time.monotonic()
        if keys is None and now - self.last_fallback < 15:
            return False
        self.last_fallback = now
        try:
            # Reply keyboards make a Telegram message non-editable. Only final
            # notifications may carry a regular keyboard.
            status = reply(text, keys)
            message_id = status.get("message_id")
            if isinstance(message_id, int) and message_id > 0:
                self.message_id = message_id
                self.last_text = text
                return True
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            print("Progress notification unavailable", flush=True)
        return False

    def page(self, done, total, info=None):
        now = time.monotonic()
        self.total = total
        info = info or {}
        start = info.get("start", 0)
        if not hasattr(self, "base") or self.base != start or done < self.last_done:
            self.processing = now
            self.base = start
            self.samples = [(start, now)]
        self.last_done = done
        if done > self.samples[-1][0]:
            self.samples.append((done, now))
            while len(self.samples) > 2 and done - self.samples[1][0] >= 30:
                self.samples.pop(0)
        if done != total and now - self.last < 5 and getattr(self, "notified", False):
            return
        self.notified = True
        self.last = now
        percent = done * 100 // total
        blocks = percent // 10
        eta = "Оцениваю время…"
        first, since = self.samples[0]
        delta = done - first
        if delta >= 8 and len(self.samples) >= 3:
            remaining = (now - since) * (total - done) / delta
            eta = "Осталось примерно " + duration(remaining)
        if done == total:
            eta = "Подготавливаю результат…"
        self.show(
            f"Обработка книги\n\n{'■' * blocks}{'□' * (10 - blocks)} {percent}%"
            f"\n{done} / {total} стр.\n\nПрошло: {duration(now - self.started)}"
            f"\n{eta}"
        )


MODES = {
    "📘 Для ИИ": "ai",
    "📖 Оригинал": "original",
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
    ["📚 Загрузить PDF до 100 МБ"],
    ["⚙️ Настройки", "🛠 Инструменты"],
    ["Статус", "Помощь"],
]
SETTINGS = [["Режим", "Формат"], ["Язык", "Страницы"], ["Сброс", "← Меню"]]
BUSY = [["Статус", "Отмена"], ["← Меню"]]
ALIASES = {
    "📚 Загрузить PDF до 100 МБ": "/large",
    "⚙️ Настройки": "Настройки",
    "Режим": "📚 Режим", "Формат": "📝 Формат", "Язык": "🌐 Язык",
    "← Меню": "Меню", "Помощь": "/help",
}
TOOL_LABELS = {
    "Проба 3 страниц": "👁 Проба 3 страниц",
    "Извлечь страницы": "Страницы PDF",
    "Объединить PDF": "Собрать PDF",
}
TOOL_MENU = ["Проба 3 страниц", "Извлечь страницы", "Разделить PDF",
             "Сжать PDF", "Объединить PDF", "PDF с поиском", "Картинки",
             "Таблицы CSV", "По главам", "Части для GPT", "Сноски",
             "Отчёт", "По частям"]
DEFAULT = {
    "mode": "ai",
    "lang": "auto",
    "fmt": "md",
    "op": "book",
    "spec": "",
    "size": 25,
    "ai_check": False,
}
HELP = (
    "PdfScan — конвертация книг\n\n"
    "1. Отправь PDF, фото, DOCX, EPUB, MD или TXT.\n"
    "2. PDF больше 20 МБ — через кнопку загрузки (до 100 МБ).\n"
    "3. По умолчанию: Markdown со сверкой аятов.\n\n"
    "Настройки: режим, формат, язык и страницы.\n"
    "Инструменты: отдельные операции с PDF.\n"
    "Во время работы доступны статус и отмена.\n\n"
    "Дополнительно: /original — без приложения; /from 51 — с 51-й страницы "
    "(в подписи к PDF); /retry — проблемные страницы последнего небольшого файла; "
    "/again — повтор небольшого файла; /reset — сброс настроек.\n"
    "Большую книгу для повтора нужно загрузить снова с прежними настройками."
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
    mode = next((k.split(" ", 1)[-1] if k[0] in "📘📖⚡💎🕌" else k
                 for k,v in MODES.items() if v == state["mode"]), state["mode"])
    lang = next((k for k,v in LANGS.items() if v == state["lang"]), state["lang"])
    fmt = "Markdown" if state["fmt"] == "md" else state["fmt"].upper()
    out = f"{mode} · {fmt} · {lang}\nСтраницы: {state['spec'] or 'все'}"
    if state["op"] != "book":
        tool = next((k for k,v in OPS.items() if v == state["op"]),state["op"])
        out += "\nИнструмент: " + tool
    return out


def home_text():
    limit = ("PDF до 100 МБ прямо в чат." if transport.LOCAL else
             "До 20 МБ в чат · до 100 МБ через загрузку.")
    return "PdfScan 4.0\n\nОтправь книгу — я подготовлю файл.\n\n" + options() + "\n" + limit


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
        reply_markup=json.dumps({"keyboard":HOME,"resize_keyboard":True}),
    )


def fetch(d):
    return transport.fetch(d, api, check)


def parse(opts, caption):
    if not caption.startswith("/"):
        return opts
    tokens = iter(caption.lower().split())
    for arg in tokens:
        key = arg.lstrip("/")
        if key == "aicheck":
            if not aicheck.enabled():
                raise InputError("ИИ-проверка ещё не активирована.")
            opts.update(mode="ai",fmt="md",op="book",ai_check=True)
        elif key == "aicheckoff":
            opts["ai_check"] = False
        elif key in MODES.values():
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
    if opts.get("ai_check") and (opts["op"]!="book" or opts["fmt"]!="md" or opts["mode"] not in ("ai","islam")):
        raise InputError("ИИ-проверка доступна только для книги в Markdown.")
    return opts


gateway = None


def enqueue(d, opts):
    if gateway:
        return gateway.enqueue(d, opts)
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
    text = ALIASES.get(text, TOOL_LABELS.get(text, text))
    if text == "/id":
        return api("sendMessage", chat_id=uid, text=f"Твой Telegram ID — {uid}")
    if str(uid) != OWNER:
        return api(
            "sendMessage",
            chat_id=uid,
            text="Доступ закрыт. Команда /id покажет твой ID.",
        )
    if text == "/aicheck":
        if not aicheck.enabled():
            return reply("ИИ-проверка ещё не активирована в Google Cloud.", HOME)
        state.update(mode="ai",fmt="md",op="book",ai_check=True)
        return reply("Разовая ИИ-проверка включена: до 20 арабских фрагментов следующего PDF будут отправлены Gemini в Google Cloud (платный API). Оригинал сохраняется. Пришли PDF или нажми /large. /aicheckoff — отмена.",HOME)
    if text == "/aicheckoff":
        state["ai_check"] = False
        return reply("ИИ-проверка выключена. Только локальная обработка.",HOME)
    if transport.LOCAL and text in ("/large", "📚 Большая книга"):
        return reply(
            "Пришли PDF до 100 МБ прямо сюда как документ. До 1500 страниц за раз.",
            HOME,
        )
    if text in ("/large", "📚 Большая книга"):
        base = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
        if not base.startswith("https://"):
            return reply("Загрузка через браузер пока недоступна.", HOME)
        if state["op"] != "book":
            return reply("Загрузка до 100 МБ предназначена для конвертации книги. Сначала сбрось выбранный инструмент в настройках.", SETTINGS)
        token = gateway.issue(state) if gateway else uploads.slot.issue(state)
        if not token:
            return reply("Большая книга уже в очереди или обрабатывается. /status")
        markup = {
            "inline_keyboard": [
                [{"text": "Выбрать PDF до 100 МБ", "url": base + "/upload#" + token}]
            ]
        }
        info = "Загрузка PDF до 100 МБ\n\n" + options() + "\n\nСсылка действует 30 минут. Не пересылай её."
        if gateway:
            info += "\nПосле подтверждения загрузки вкладку можно закрыть."
        else:
            info += "\nОставь вкладку открытой до завершения."
        if state.get("ai_check"):
            info += "\nИИ-проверка: включена для этой загрузки, до 20 фрагментов."
        state.update(op="book", spec="", ai_check=False)
        waiting = False
        return api(
            "sendMessage", chat_id=OWNER, text=info, reply_markup=json.dumps(markup)
        )
    if text == "/version":
        build = os.getenv("RENDER_GIT_COMMIT", "")[:8]
        ready = Path("q.txt").exists() and Path("meta.xml").exists()
        return reply(
            f"PdfScan 4.0 · {build} · "
            + ("Локальный API · 100 МБ" if transport.LOCAL else "Облачный API · 20 МБ")
            + " · Tanzil "
            + ("подключён" if ready else "недоступен"),
            HOME,
        )
    if text in ["/cancel", "Отмена"]:
        uploads.slot.cancel()
        if active:
            stop.set()
            return reply("Отмена запрошена.", BUSY)
        merge.clear()
        state.update(op="book", spec="", ai_check=False)
        waiting = False
        return reply("Нет активной конвертации. Выбор инструмента отменён.", HOME)
    if text == "/clear":
        uploads.slot.cancel()
        while True:
            try:
                item, _ = pending.get_nowait()
                uploads.slot.release(item)
                pending.task_done()
            except queue.Empty:
                break
        merge.clear()
        state.update(op="book", spec="", ai_check=False)
        waiting = False
        return reply("Очередь очищена.", HOME)
    if text in ["/start", "/help", "Меню", "/menu", "Сброс", "/reset"]:
        waiting = False
        if text in ("Сброс", "/reset"):
            state.update(DEFAULT)
            merge.clear()
        return reply(HELP if text == "/help" else home_text(), HOME)
    if text in ("Статус", "/status", "/stats"):
        job = active
        summary = job["status"] if job else "Свободен"
        return reply(
            f"{summary}\nВ очереди — {pending.qsize()}. С запуска готово — {counts['done']}, страниц — {counts['pages']}, ошибок — {counts['failed']}.\n"
            + options(),
            BUSY if job else HOME,
        )
    if text == "Настройки":
        return reply(
            "Настройки\n\n" + options(),
            SETTINGS,
        )
    if text == "📚 Режим":
        return reply(
            "Выбери режим. Для большинства книг подходит «Для ИИ».",
            grid(MODES),
        )
    if text == "🌐 Язык":
        return reply(
            "Язык распознавания сканов. Для узбекских книг выбери конкретную письменность.",
            grid(LANGS),
        )
    if text == "📝 Формат":
        return reply(
            "Выбери формат результата. Markdown — для ИИ.",
            grid([x.upper() for x in FORMATS], 3),
        )
    if text == "🛠 Инструменты":
        return reply(
            "Выбери действие для следующего файла.",
            grid(TOOL_MENU),
        )
    if text == "Страницы":
        waiting = True
        return reply("Введи номера страниц PDF. Пример 1,13,50-55 или 101-")
    if text in ("/original", "/ai"):
        state["mode"] = text[1:]
        state["ai_check"] = False
    elif text in MODES:
        state["mode"] = MODES[text]
        state["ai_check"] = False
    elif text in LANGS:
        state["lang"] = LANGS[text]
    elif text.lower() in FORMATS:
        state["fmt"] = text.lower()
        state["ai_check"] = False
    elif text in OPS:
        state["op"] = OPS[text]
        state["ai_check"] = False
        if state["op"] == "merge":
            merge.clear()
            return reply(
                "Пришли 2–8 PDF по порядку, суммарно до 30 МБ (до 20 МБ каждый в облаке). Затем нажми «Готово».",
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
            return reply("Пришли PDF заново. Большие книги через ссылку повторяются новой загрузкой.", HOME)
        d, o, issues = last
        if text == "/retry" and not issues:
            return reply("Нет отмеченных страниц.")
        return enqueue(
            d,
            dict(o, mode="max", ai_check=False, spec=",".join(str(i + 1) for i in issues), op="book")
            if text == "/retry"
            else dict(state, ai_check=False),
        )
    elif waiting and re.fullmatch(r"[\d, –-]+", text):
        state["spec"] = text.replace(" ", "")
        waiting = False
    else:
        d = m.get("document")
        if m.get("photo"):
            d = dict(m["photo"][-1], file_name="photo.jpg")
        if not d:
            return reply(home_text(), HOME)
        opt = parse(dict(state), m.get("caption", "").strip())
        if d.get("file_size", 0) > transport.CLOUD_LIMIT:
            if (
                not (d.get("file_name") or "").lower().endswith(".pdf")
                or opt["op"] != "book"
            ):
                return reply(
                    "Для файлов больше 20 МБ выбери обычную конвертацию PDF.", HOME
                )
            if d["file_size"] > transport.BOOK_LIMIT:
                return reply("Лимит книги — 100 МБ.", HOME)
            if not transport.LOCAL:
                state.update(opt)
                return dispatch({"chat": m["chat"], "text": "/large"})
        if opt["op"] == "merge":
            if len(merge) >= 8 or not d.get("file_name", "").lower().endswith(".pdf"):
                return reply("Можно добавить до восьми PDF.")
            merge.append(d)
            return reply(f"Добавлено PDF — {len(merge)}.")
        if opt.get("ai_check") and (not aicheck.enabled() or opt["op"]!="book" or opt["fmt"]!="md" or opt["mode"] not in ("ai","islam")):
            return reply("ИИ-проверка доступна только для PDF-книги в Markdown после активации.",HOME)
        enqueue(d, opt)
        state.update(op="book", spec="", ai_check=False)
        waiting = False
        return
    waiting = False
    return reply(options() + "\n\nПришли файл.", HOME)


import continuity
import arabic_quality
import aicheck


def convert_job(d, o, job):
    global last
    large = isinstance(d, uploads.Book)
    direct = (
        transport.LOCAL
        and isinstance(d, dict)
        and o["op"] == "book"
        and (d.get("file_name") or "").lower().endswith(".pdf")
    )
    snapshot = None
    unreadable_count = 0
    quality_count = 0
    job["status"] = (
        "PDF получен. Открываю книгу…" if large else "Загружаю файл из Telegram…"
    )
    # Reuse the gateway acknowledgement; older gateways may not provide one.
    progress = Progress(OWNER, getattr(job, "message_id", None))
    progress.show("PdfScan · " + job["status"])

    live = d.live if large else {}
    times = {}
    if large:
        times["Загрузка"] = live.get("elapsed", 0)

    def status_update(message, force=False):
        live["status"] = message
        if hasattr(job, "set_status"):
            job.set_status(message, force=force)
        else:
            job["status"] = message

    def stage(message):
        status_update(message, force=True)
        progress.show(message)

    def tick(n, total, info=None):
        check()
        info = info or {}
        detail = f"{n} из {total} · {n * 100 // total}%"
        if info:
            times["Анализ"] = info["prep"]
            times["Страницы с OCR (сумма по процессам)"] = info["ocr_time"]
            if "page_work_seconds" in info:
                times["Работа страниц (сумма по процессам)"] = info["page_work_seconds"]
        status_update(detail, force=(n == total))
        progress.page(n, total, info)

    if large and len(live.get("identity", "")) == 64:
        tick.resume = live.pop("resume", None)

        def backup(data):
            if len(data) > 32 * 1024**2:
                return
            blob = uploads.seal(data, live["identity"], o)
            if len(blob) <= uploads.CHUNK:
                live["backup"] = (len(json.loads(data)["parts"]), blob)

        tick.backup = backup

    if hasattr(job, "attach"):
        job.attach(tick)

    def process():
        nonlocal snapshot, unreadable_count, quality_count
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
        source = d.path if large else None
        if direct:
            source = transport.book_path(d, api)
            times["Получение из Telegram"] = time.monotonic() - progress.started
            snapshot = transport.attach_checkpoint(source, o, tick, check)
        data = None if source else fetch(d)
        if not source:
            stage("Файл загружен. Подготавливаю обработку…")
        filename = d.name if large else (d.get("file_name") or "book.pdf")
        name = re.sub(r"[^\w .-]", "_", Path(filename).stem)[:85] or "book"
        ext = Path(filename).suffix.lower()[1:]
        op = o["op"]
        fmt = o["fmt"]
        margin_repairs = 0
        ai_report = ""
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
        elif source or b"%PDF-" in data[:1024]:
            if op == "book":
                if not large:
                    stage("PDF получен. Открываю книгу…")
                started = time.monotonic()
                parts, note, report, _, issues = isolated.convert(
                    source, data, o, tick, check, stage
                )
                times["Чтение PDF всего"] = time.monotonic() - started
                counts["pages"] += len(parts)
                if o.get("ai_check") is True and fmt=="md" and o["mode"] in ("ai","islam"):
                    ai_started=time.monotonic()
                    try:
                        parts,ai_report=aicheck.review(parts,issues,source,data,getattr(job,"ai_reserve",None),check,stage)
                    except Cancelled:
                        raise
                    except Exception:
                        ai_report="ИИ-проверка прервана; исходный локальный результат сохранён."
                    times["Выборочная ИИ-проверка"]=time.monotonic()-ai_started
                unreadable_count = sum(body.startswith("> ⚠ Страница PDF ") for _, body in parts)
                provenance = o["mode"] in ("ai", "islam") and fmt == "md"
                if provenance:
                    parts, margin_repairs = continuity.clean_parts(parts)
                text = engine.assemble(parts, provenance=provenance)
                if progress.total and time.monotonic() - progress.started > 5:
                    stage("Страницы обработаны. Формирую файл…")
            else:
                with pdf.open(stream=data, filetype="pdf") as doc:
                    if doc.needs_pass or not len(doc):
                        raise InputError("Проверь пароль и страницы PDF.")
                    idx = engine.pages(o["spec"], len(doc))
                    if op == "preview" and len(idx) > 3:
                        idx = [idx[0], idx[len(idx) // 2], idx[-1]]
                    if len(idx) > 1500:
                        raise InputError(
                            "Выбери до 1500 страниц за раз в меню «Страницы»."
                        )
                    if op in (
                        "tables",
                        "images",
                        "split",
                        "compress",
                        "extract",
                        "search",
                    ):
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
                    parts, note, report, _, issues = engine.process(doc, idx, o, tick)
                    counts["pages"] += len(idx)
                    if op == "batch":
                        buf = io.BytesIO()
                        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                            for offset in range(0, len(parts), o["size"]):
                                segment = parts[offset : offset + o["size"]]
                                z.writestr(
                                    f"{segment[0][0] + 1}-{segment[-1][0] + 1}.md",
                                    engine.markdown_bytes(engine.assemble(segment)),
                                )
                        last = (d, o, issues)
                        return send(name + ".zip", buf.getvalue(), note)
                    text = engine.assemble(parts)
                    if op == "preview":
                        name += "-preview"
                        note += " /again — повторить файл с текущими настройками."
        else:
            raise InputError("Поддерживаются PDF, фото, MD, TXT, DOCX и EPUB.")
        quality_count = len(issues)
        last = None if large else (d, o, issues)
        if op in ("chapters", "chunks"):
            send(name + ".zip", engine.chunks(text, op, 30000), note)
        elif op != "report":
            if op == "notes":
                text = engine.footnotes(text)
                note += " Только вероятные сноски."
            start_format = time.monotonic()
            if o["mode"] in ("ai", "islam") and fmt == "md" and op in ("book", "preview"):
                text, summary = study.prepare(text)
                text, page_joins = continuity.merge_boundaries(text)
                note += " " + summary
                if margin_repairs or page_joins:
                    note += f" Убрано повторяющихся строк на полях — {margin_repairs}; соединено переходов между страницами — {page_joins}."
                if issues:
                    text += "\n\n---\n\n## Служебный отчёт о качестве PDF\n\n" + report + "\n"
            elif o["mode"] in ("original", "islam", "ai") and op in ("book", "preview"):
                text = engine.checkrefs.number_references(text)
            text = arabic_quality.strip_candidates(text)
            if ai_report:
                text += "\n\n---\n\n## Служебная ИИ-проверка\n\n" + ai_report + "\n"
            if not text.strip():
                raise InputError(
                    "Не удалось извлечь текст. Попробуй /ocr с языком книги."
                )
            output = formats.export(text, fmt)
            times["Сборка и сверка"] = time.monotonic() - start_format
            started = time.monotonic()
            stage("Отправляю готовый файл…")
            send(name + "." + fmt, output, note)
            times["Отправка"] = time.monotonic() - started
        else:
            send(
                name + "-report.txt",
                report.encode("utf-8-sig"),
                "Проверка · /retry для повтора отмеченных страниц."
                if issues
                else "Проверка",
            )

    try:
        process()
        if snapshot:
            try:
                snapshot.unlink(missing_ok=True)
            except OSError:
                print("Checkpoint cleanup deferred")
        counts["done"] += 1
        live.update(status="Готово · результат в Telegram", end="ok")
        status_update("Готово · результат в Telegram", force=True)
        live.pop("backup", None)
        print("Done", {k: round(v, 1) for k, v in times.items()}, flush=True)
        progress.show(
            (f"⚠️ Файл отправлен · не извлечено страниц: {unreadable_count} · " if unreadable_count else f"✅ Готово · 100%\nПроверить страниц: {quality_count} · " if quality_count else "✅ Готово · 100% · ")
            + duration(time.monotonic() - progress.started + times.get("Загрузка", 0)), HOME
        )
    except Cancelled:
        live.update(status="Остановлено", end="cancel")
        progress.edit("Обработка отменена.")
        reply("Остановлено. Можно отправить другую книгу.", HOME)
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
        live.update(status=msg, end="error")
        progress.edit("⚠️ " + msg)
        reply(msg + "\nМожно повторить загрузку.", HOME)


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
            if isinstance(d, uploads.Book):
                d.live.update(status="Ошибка обработки. Запроси /large.", end="error")
        finally:
            uploads.slot.release(d)
            active = None
            pending.task_done()
            if o["op"] != "book":
                pdf.TOOLS.store_shrink(100)


def handle(m):
    with gate:
        try:
            dispatch(m)
        except (InputError, ValueError):
            reply("Проверь команду, язык и номера страниц. /help")
        except queue.Full:
            reply("Очередь заполнена. /status")


def webhook_secret():
    import hmac

    return hmac.digest(TOKEN.encode(), b"telegram-webhook-v1", "sha256").hex()


def make_handler():
    import hmac, json, threading
    from collections import deque
    from http.server import BaseHTTPRequestHandler

    secret = webhook_secret()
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
            if self.path == "/upload":
                return uploads.respond(self, 200, uploads.PAGE, "text/html")
            self.reply(200 if self.path in ("/", "/health") else 404)

        def do_POST(self):
            if self.path == "/upload":
                if gateway:
                    return gateway.receive(self)
                return uploads.receive(self, pending)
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
                        if gateway:
                            gateway.message(key, message)
                        else:
                            handle(message)
                    except requests.RequestException:
                        return self.reply(503)
                    seen.append(key)
            self.reply(200)

    return Handler


def serve(url):
    from http.server import ThreadingHTTPServer

    Handler = make_handler()
    secret = webhook_secret()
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
    if transport.LOCAL:
        if not OWNER:
            raise SystemExit("Задай OWNER_ID")
        api("deleteWebhook", drop_pending_updates=False)
        print("Local Bot API ready", flush=True)
    elif os.getenv("RENDER_EXTERNAL_URL"):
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
            time.sleep(2)
            time.sleep(5)
