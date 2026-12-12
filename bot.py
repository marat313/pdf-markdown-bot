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

def recognize(page):
    scale = min(3, 3800 / max(page.rect.width, page.rect.height, 1))
    pix = page.get_pixmap(matrix=pdf.Matrix(scale, scale), colorspace=pdf.csGRAY)
    result = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", os.getenv("OCR_LANG","rus+eng+ara")],
        input=pix.tobytes("png"), capture_output=True, check=True, timeout=90)
    return result.stdout.decode().strip()

def convert(data, force=False):
    if b"%PDF-" not in data[:1024]:
        raise InputError("Файл не похож на PDF.")
    with pdf.open(stream=data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise InputError("Сними пароль с PDF и отправь его снова.")
        if len(doc) > 500:
            raise InputError("Раздели книгу на части до 500 страниц.")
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
        if len(missing)==len(doc):
            raise InputError("Текст не найден. Проверь качество скана и языки Tesseract.")
        note = f"Страниц — {len(doc)}. Обработано OCR — {scans}."
        if missing:
            note += " Без текста — " + ", ".join(map(str,missing[:30])) + ("…" if len(missing)>30 else "")
        return ("\n\n---\n\n".join(parts)+"\n").encode(), note

def api(method, files=None, **data):
    res = requests.post(f"https://api.telegram.org/bot{TOKEN}/{method}",
                        data=data, files=files, timeout=(10,100))
    res.raise_for_status()
    return res.json()["result"]

def handle(m):
    chat = m["chat"]
    if chat["type"] != "private":
        return
    uid = chat["id"]
    def say(text):
        api("sendMessage", chat_id=uid, text=text)
    if m.get("text") == "/id":
        return say(f"Твой Telegram ID — {uid}")
    if str(uid) != OWNER:
        return say("Доступ закрыт. Команда /id покажет твой ID.")
    d = m.get("document")
    if not d:
        return say("Пришли PDF до 19 МБ и 500 страниц. Для принудительного распознавания добавь подпись /ocr к файлу.")
    if d.get("file_size",0)>LIMIT:
        return say("Раздели PDF на части до 19 МБ.")
    say("Обрабатываю PDF. Для сканов потребуется больше времени.")
    try:
        path = api("getFile",file_id=d["file_id"])["file_path"]
        data = bytearray()
        with requests.get(f"https://api.telegram.org/file/bot{TOKEN}/{path}",stream=True,timeout=60) as r:
            r.raise_for_status()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data)>LIMIT:
                    raise InputError("PDF превышает 19 МБ.")
        output,note = convert(bytes(data),m.get("caption","").strip()=="/ocr")
        name = re.sub(r"[^\w .-]", "_", Path(d.get("file_name") or "book.pdf").stem)[:100]
        api("sendDocument",chat_id=uid,caption=note,
            files={"document":(name+".md",output,"text/markdown")})
    except InputError as e:
        say(str(e))
    except requests.RequestException:
        say("Ошибка передачи файла. Попробуй ещё раз позже.")
    except Exception as e:
        print(type(e).__name__)
        say("Ошибка конвертации. Попробуй другой PDF или отправь часть книги.")

if __name__=="__main__":
    if not TOKEN:
        raise SystemExit("Задай BOT_TOKEN")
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
