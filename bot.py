import os, re, time, subprocess
from pathlib import Path
import pymupdf as pdf
import pymupdf4llm as md
import requests

TOKEN = os.getenv("BOT_TOKEN")
OWNER = os.getenv("OWNER_ID", "").strip()
LIMIT = 19_000_000

class InputError(Exception):
    pass

def clean_text(text):
    # Repair UTF-8 punctuation previously decoded as Windows-1251/1252.
    for char in "‘’“”«»ʻʼ–—…№":
        for codec in ("cp1251", "cp1252", "latin1"):
            bad = char.encode().decode(codec, errors="replace")
            if bad in text:
                text = text.replace(bad, char)
    text = re.sub(r"(?<=[oOgG])вЂ[□\x98]", "‘", text)
    # Only reverse longer runs of corrupted Cyrillic if conversion is lossless.
    def restore(match):
        raw = match.group()
        try:
            fixed = raw.encode("cp1251").decode("utf-8")
        except UnicodeError:
            return raw
        return fixed if re.fullmatch(r"[А-Яа-яЁёЎўҚқҒғҲҳ\u0600-\u06ff]+", fixed) else raw
    return re.sub(r"(?:[РСТУШЩ][^\x00-\x7f]){2,}", restore, text)


def markdown_bytes(text):
    # A BOM lets viewers distinguish UTF-8 from legacy Cyrillic encodings.
    return clean_text(text).encode("utf-8-sig")


def repair_markdown(data):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InputError("Нужен исходный .md в UTF-8 или PDF.") from None
    return markdown_bytes(text)


ARABIC = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufefc]")
BAD = re.compile(r"[\ufffd-\uffff\ue000-\uf8ff□]")
OTHER = re.compile(r"[A-Za-zА-Яа-яЁё]")


def suspect(text):
    return bool(BAD.search(text) or re.search(r"[ﺀ-ﻼ][À-ɏ]", text) or text.count("[") >= 3 or
                len(re.findall(r"(?<!\S)[ء-ي](?!\S)", text)) >= 4)


def arabic_blocks(page, force):
    # Keep neighbouring translation lines digital, even in a shared PDF block.
    groups = []
    flags = pdf.TEXTFLAGS_DICT & ~pdf.TEXT_PRESERVE_IMAGES
    for block in page.get_text("dict", flags=flags, sort=True)["blocks"]:
        for line in block.get("lines", []):
            value = "".join(s["text"] for s in line["spans"]).strip()
            if not value:
                continue
            box = pdf.Rect(line["bbox"])
            ar = len(ARABIC.findall(value))
            bad = len(BAD.findall(value))
            target = bool(ar or bad)
            if target and groups and groups[-1][0]:
                last = groups[-1][1]
                if box.y0 <= last.y1 + max(12, box.height) and box.y1 >= last.y0 - 4:
                    groups[-1][1] |= box
                    groups[-1][2].append(value)
                    continue
            groups.append([target, box, [value], box.height])

    output = []
    used = False
    for target, box, lines, line_height in groups:
        value = "\n".join(lines)
        if not target:
            output.append(value)
            continue
        if not force and not suspect(value):
            output.append("\n" + value + "\n")
            continue
        used = True
        clip = (box * page.rotation_matrix + (-5,-4,5,4)) & page.rect
        mixed = len(OTHER.findall(value)) > 3
        try:
            result = recognize(page, clip, "ara+eng+rus" if mixed else "ara")
            if not ARABIC.search(result) and box.height < 1.6 * max(1, line_height):
                result = recognize(page, clip, "ara", "13")
        except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
            result = ""
        ref = f"стр. PDF {page.number+1}"
        if len(re.findall(r"[ء-ي]", result)) >= 2 and not BAD.search(result):
            output.append(f"\n_Арабский текст · OCR, сверьте с оригиналом ({ref})._\n\n{result}\n")
        else:
            output.append(f"\n_Не удалось надёжно распознать фрагмент ({ref})._\n")
            if mixed or not suspect(value):
                output.append(value)
    return "\n".join(output).strip(), used


def send_sources(uid, data, pages, name):
    # Copy the actual PDF pages, preserving glyphs and diacritics visually.
    with pdf.open(stream=data, filetype="pdf") as source, pdf.open() as subset:
        for index in pages:
            subset.insert_pdf(source, from_page=index, to_page=index, links=False,
                              annots=False, widgets=False, final=int(index == pages[-1]))
        original = subset.tobytes(garbage=1)
    if len(original) > 45_000_000:
        raise InputError("Сверяй отмеченные места по исходному PDF.")
    api("sendDocument", chat_id=uid,
        caption="Оригинальные страницы для сверки в порядке книги. Номера в Markdown относятся к исходному PDF.",
        files={"document": (name+"-original.pdf", original, "application/pdf")})


def recognize(page, clip=None, lang=None, psm="6"):
    area = clip or page.rect
    scale = min(4 if clip else 3, 3800 / max(area.width, area.height, 1))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY, clip=clip)
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", lang or os.getenv("OCR_LANG","rus+eng+ara")] + (["--psm",psm] if clip else []),
        input=pix.tobytes("png"), capture_output=True, check=True, timeout=90)
    return result.stdout.decode().strip()

def convert(data, force=False, progress=None, arabic=False, sources=None):
    if b"%PDF-" not in data[:1024]:
        raise InputError("Файл не похож на PDF.")
    with pdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise InputError("Сними пароль с PDF и отправь его снова.")
        if len(doc) > 500:
            raise InputError("Раздели книгу на части до 500 страниц.")
        if progress:
            progress(0, len(doc))
        headers = None if force else md.IdentifyHeaders(doc)
        sources = [] if sources is None else sources
        parts, missing, scans = [], [], 0
        for i in range(len(doc)):
            page = doc[i]
            raw = page.get_text().strip()
            body = ""
            if raw and not force:
                try:
                    body = md.to_markdown(doc, pages=[i], hdr_info=headers,
                                          show_progress=False).strip()
                except Exception:
                    body = raw
                body = body or raw
            checked = False
            if not force and (ARABIC.search(raw) or len(BAD.findall(raw)) >= 2):
                if arabic or suspect(raw) or suspect(body):
                    try:
                        rebuilt, checked = arabic_blocks(page, arabic or not suspect(raw))
                        if checked:
                            body = rebuilt
                            sources.append(i)
                            scans += 1
                    except (RuntimeError, ValueError):
                        body = raw
                        sources.append(i)
            if not checked and (force or not body or (len(raw)<30 and page.get_images())):
                try:
                    body = recognize(page, lang="ara" if arabic else None) or body
                    if ARABIC.search(body) or arabic:
                        if i not in sources:
                            sources.append(i)
                        body = f"_OCR · сверьте с оригиналом, стр. PDF {i+1}._\n\n" + body
                    scans += 1
                except (OSError, subprocess.SubprocessError):
                    pass
            if not body:
                missing.append(i+1)
                body = "_Текст не извлечён._"
            parts.append(f"<!-- page {i+1} -->\n\n{body}")
            if progress and i+1 < len(doc):
                progress(i+1, len(doc))
        if len(missing)==len(doc):
            raise InputError("Текст не найден. Проверь качество скана и языки Tesseract.")
        note = f"Страниц — {len(doc)}. Обработано OCR — {scans}."
        if sources:
            note += f" Сверьте арабский текст с PDF. Страниц для сверки — {len(sources)}."
        if missing:
            note += " Без текста — " + ", ".join(map(str,missing[:30])) + ("…" if len(missing)>30 else "")
        return markdown_bytes("\n\n---\n\n".join(parts)+"\n"), note

def api(method, files=None, **data):
    res = requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}",
                        data=data, files=files, timeout=(3,5) if method == "editMessageText" else (10,100))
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
            api("editMessageText", chat_id=self.uid, message_id=self.message_id, text=text)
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
        self.edit(f"📖 Обрабатываю PDF\n{'🟩'*blocks}{'⬜'* (10-blocks)} {percent}%"
                  f"\n📄 Обработано {done} из {total} страниц\n⏱ {eta}")


def handle(m):
    chat = m["chat"]
    if chat["type"] != "private":
        return
    uid = chat["id"]
    def say(text):
        return api("sendMessage", chat_id=uid, text=text)
    if m.get("text") == "/id":
        return say(f"Твой Telegram ID — {uid}")
    if str(uid) != OWNER:
        return say("Доступ закрыт. Команда /id покажет твой ID.")
    d = m.get("document")
    if not d:
        return say("Пришли PDF до 19 МБ и 500 страниц. Для исправления кодировки пришли файл .md. Повреждённые арабские вставки проверяю автоматически. Подпись /ara включает OCR всех найденных арабских блоков. Для принудительного распознавания добавь подпись /ocr к файлу.")
    if d.get("file_size",0)>LIMIT:
        return say("Раздели файл на части до 19 МБ.")
    is_md = (d.get("file_name") or "").lower().endswith(".md")
    status = say("Проверяю кодировку Markdown…" if is_md else "📖 Загружаю PDF и готовлю страницы…")
    progress = Progress(uid, status["message_id"])

    def fail(reason):
        if not progress.edit("⚠️ " + reason):
            say(reason)

    try:
        path = api("getFile",file_id=d["file_id"])["file_path"]
        data = bytearray()
        with requests.get(f"https://api.telegram.org/file/bot{TOKEN}/{path}",stream=True,timeout=60) as r:
            r.raise_for_status()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data)>LIMIT:
                    raise InputError("Файл превышает 19 МБ.")

        name = re.sub(r"[^\w .-]", "_", Path(d.get("file_name") or "book.pdf").stem)[:100]
        if is_md:
            output = repair_markdown(bytes(data))
            name += "-utf8"
            note = "Markdown · UTF-8 с меткой кодировки"
        else:
            mode = m.get("caption","").strip().lower()
            sources = []
            output,note = convert(bytes(data), mode=="/ocr", progress.page, mode=="/ara", sources)
        api("sendDocument",chat_id=uid,caption=note,
            files={"document":(name+".md",output,"text/markdown; charset=utf-8")})
        if is_md:
            progress.edit("✅ Копия Markdown в UTF-8 отправлена.")
            return
        if sources:
            try:
                send_sources(uid, bytes(data), sources, name)
            except Exception:
                say("Markdown отправлен. Для сверки используй исходный PDF, отдельную копию отправить не удалось.")
        elapsed = duration(time.monotonic() - progress.started)
        progress.edit(f"✅ Готово · 100%\n{'🟩'*10}\n📄 Обработано {progress.total} из {progress.total} страниц\n⏱ Затрачено {elapsed}")
    except InputError as e:
        fail(str(e))
    except requests.RequestException:
        fail("Ошибка передачи файла. Попробуй ещё раз позже.")
    except Exception as e:
        print(type(e).__name__)
        fail("Ошибка конвертации. Попробуй другой PDF или отправь часть книги.")

def serve(url):
    import hmac, json, threading, queue
    from collections import deque
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    secret = hmac.digest(TOKEN.encode(), b"telegram-webhook-v1", "sha256").hex()
    pending = queue.Queue(16)
    seen = deque(maxlen=512)
    lock = threading.Lock()

    def worker():
        while True:
            message = pending.get()
            try:
                handle(message)
            except Exception as exc:
                print("Handler", type(exc).__name__)
            finally:
                pending.task_done()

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
            if self.path != "/telegram" or not hmac.compare_digest(supplied.encode(), secret.encode()):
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
                        pending.put_nowait(message)
                    except queue.Full:
                        return self.reply(503)
                    seen.append(key)
            self.reply(200)

    server = ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT","10000"))), Handler)
    try:
        api("setWebhook", url=url.rstrip("/")+"/telegram", secret_token=secret,
            allowed_updates='["message"]', max_connections=1)
    except requests.RequestException:
        raise SystemExit("Webhook failed. Check BOT_TOKEN and network.") from None
    threading.Thread(target=worker, daemon=True).start()
    print("Webhook ready")
    server.serve_forever()

if __name__=="__main__":
    if not TOKEN:
        raise SystemExit("Задай BOT_TOKEN")
    if os.getenv("RENDER_EXTERNAL_URL"):
        serve(os.environ["RENDER_EXTERNAL_URL"])
    offset = 0
    while True:
        try:
            for update in api("getUpdates",offset=offset,timeout=40,limit=1):
                offset = update["update_id"]+1
                if "message" in update:
                    handle(update["message"])
        except Exception as e:
            print("Telegram", type(e).__name__)
            time.sleep(5)


