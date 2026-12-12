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


def recognize(page):
    scale = min(3, 3800 / max(page.rect.width, page.rect.height, 1))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY)
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", os.getenv("OCR_LANG","rus+eng+ara")],
        input=pix.tobytes("png"), capture_output=True, check=True, timeout=90)
    return result.stdout.decode().strip()

def convert(data, force=False, progress=None):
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
            if force or not body or (len(raw)<30 and page.get_images()):
                try:
                    body = recognize(page) or body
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
        return say("Пришли PDF до 19 МБ и 500 страниц. Для исправления кодировки пришли файл .md. Для принудительного распознавания добавь подпись /ocr к файлу.")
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
            output,note = convert(bytes(data),m.get("caption","").strip()=="/ocr", progress.page)
        api("sendDocument",chat_id=uid,caption=note,
            files={"document":(name+".md",output,"text/markdown; charset=utf-8")})
        if is_md:
            progress.edit("✅ Копия Markdown в UTF-8 отправлена.")
            return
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

