"""One private PDF at a time. Never use client paths or expose uploaded bytes."""

import queue, secrets, tempfile, threading, time
from pathlib import Path
from urllib.parse import unquote
from dataclasses import dataclass

LIMIT = 100 * 1024**2
CHUNK = 4 * 1024**2
TTL = 1800


@dataclass(frozen=True)
class Book:
    path: Path
    name: str


class Slot:
    def __init__(self):
        self.lock = threading.RLock()
        self.timer = None
        self.token = None
        self.book = None
        self.busy = None
        self.finished = None

    def cancel(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            if self.book:
                self.book.path.unlink(missing_ok=True)
            self.token = self.book = self.timer = None

    def expire(self, token):
        with self.lock:
            if self.token == token:
                self.cancel()

    def issue(self, opts):
        with self.lock:
            if self.busy:
                return None
            self.cancel()
            self.opts = dict(opts, op="book")
            self.token = secrets.token_urlsafe(32)
            self.deadline = time.monotonic() + TTL
            self.timer = threading.Timer(TTL, self.expire, args=(self.token,))
            self.timer.daemon = True
            self.timer.start()
            return self.token

    def release(self, item):
        if isinstance(item, Book):
            with self.lock:
                item.path.unlink(missing_ok=True)
                if self.busy == item:
                    self.busy = None

    def valid(self, key):
        return bool(
            self.token
            and secrets.compare_digest(key, self.token)
            and time.monotonic() < self.deadline
        )

    def accept(self, key, identity, name, total, offset, data, pending):
        with self.lock:
            if (
                self.finished
                and self.finished[:2] == (key, identity)
                and time.monotonic() < self.finished[2]
            ):
                return 200, "Готово"
            if not self.valid(key):
                return 403, "Запроси новую ссылку через /large."
            if (
                not 0 < total <= LIMIT
                or not 0 < len(data) <= CHUNK
                or not 0 <= offset <= total - len(data)
            ):
                return 413, "Лимит PDF — 100 МБ."
            if not self.book:
                if (
                    offset
                    or b"%PDF-" not in data[:1024]
                    or not name.lower().endswith(".pdf")
                ):
                    return 400, "Выбери PDF."
                with tempfile.NamedTemporaryFile(
                    prefix="pdfscan-", suffix=".pdf", delete=False
                ) as tmp:
                    self.book = Book(Path(tmp.name), name)
                self.identity = identity
                self.total = total
            if (self.identity, self.total, self.book.name) != (identity, total, name):
                return 409, "Эта ссылка уже занята. Запроси /large."
            size = self.book.path.stat().st_size
            with self.book.path.open("r+b") as f:
                f.seek(offset)
                if offset == size:
                    f.write(data)
                elif offset > size or f.read(len(data)) != data:
                    return 409, "Неверная часть. Запроси /large."
            if offset + len(data) < total:
                return 202, "Продолжить"
            try:
                pending.put_nowait((self.book, self.opts))
            except queue.Full:
                return 503, "Очередь заполнена. Повтори отправку чуть позже."
            self.busy = self.book
            self.book = None
            self.finished = (key, identity, time.monotonic() + 300)
            self.cancel()
            return 200, "Готово"


slot = Slot()


def respond(handler, status, body, mime="text/plain"):
    data = body.encode()
    handler.send_response(status)
    handler.send_header("Content-Type", mime + "; charset=utf-8")
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header(
        "Content-Security-Policy",
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    )
    handler.end_headers()
    handler.wfile.write(data)


def receive(h, pending):
    headers = h.headers
    try:
        key = headers.get("X-Key", "")
        uid = headers.get("X-Upload", "")
        if not (
            key
            and key.isascii()
            and len(key) == 43
            and uid.isascii()
            and len(uid) == 32
        ):
            return respond(h, 403, "Запроси /large.")
        with slot.lock:
            if (
                slot.finished
                and slot.finished[:2] == (key, uid)
                and time.monotonic() < slot.finished[2]
            ):
                return respond(h, 200, "Готово")
            if not slot.valid(key):
                return respond(h, 403, "Ссылка истекла. Запроси /large.")
        n = int(headers.get("Content-Length", "0"))
        total = int(headers.get("X-Size", "0"))
        offset = int(headers.get("X-Offset", "-1"))
        if (
            headers.get("Transfer-Encoding")
            or not 0 < n <= CHUNK
            or not 0 < total <= LIMIT
            or not 0 <= offset <= total - n
        ):
            return respond(h, 413, "Лимит PDF — 100 МБ.")
        name = unquote(headers.get("X-Name", "")[:2500])
        h.connection.settimeout(90)
        data = h.rfile.read(n)
        if len(data) != n:
            return respond(h, 400, "Повтори загрузку.")
        code, msg = slot.accept(key, uid, name, total, offset, data, pending)
    except ValueError:
        code, msg = 400, "Проверь PDF."
    except OSError:
        code, msg = 503, "Ошибка записи. Запроси /large."
    respond(h, code, msg)


PAGE = r"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Большая книга · PdfScan</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f2f5f4;color:#142d30;font:17px/1.5 system-ui}
main{max-width:480px;margin:6vh auto;padding:24px}b{color:#096853;letter-spacing:.04em}
section{margin-top:24px;border:1px solid #dfe6e2;border-radius:22px;background:white;padding:22px}
h1{font-size:30px;line-height:1.2;margin:16px 0 8px}p,small{color:#51686a}small{display:block;margin-top:18px}
button,label{display:block;width:100%;text-align:center;cursor:pointer;border:none;border-radius:14px;padding:15px;font:inherit;font-weight:600;background:#086651;color:white}
label{color:#085742;background:#e6f4ef;border:1px dashed #7fbbaa;overflow-wrap:anywhere}
button:disabled{opacity:.5}progress{width:100%;accent-color:#086651;margin:18px 0 10px}output{display:block;padding-top:14px}
</style><main><b>PdfScan</b><h1>Большая книга</h1>
<p>PDF до 100 МБ · до 1 500 страниц за раз</p>
<section><input hidden type="file" id="pdf" accept="application/pdf,.pdf"><label for="pdf" id="pick">Выбрать PDF</label>
<progress id="bar" value="0" max="100"></progress><button id="go" disabled>Загрузить книгу</button>
<output id="msg" aria-live="polite">Результат придёт в Telegram.</output></section>
<small>Оставь страницу открытой до конца загрузки. Ссылка действует 30 минут. Не пересылай её другим людям.</small></main>
<script>
const el=id=>document.getElementById(id),input=el('pdf'),go=el('go'),msg=el('msg'),bar=el('bar');
const key=location.hash.slice(1),limit=100*1024*1024,part=4*1024*1024;
history.replaceState(null,'',location.pathname);
let file,offset=0,uid;
if(!key){msg.textContent='Открой ссылку из сообщения бота. Команда /large.';input.disabled=true}
input.onchange=()=>{
 file=input.files[0];go.disabled=true;if(!file)return;
 el('pick').textContent=file.name+' · '+(file.size/1048576).toFixed(1)+' МБ';
 if(!/\.pdf$/i.test(file.name)||!file.size||file.size>limit){msg.textContent='Выбери PDF до 100 МБ.';return}
 uid=Array.from(crypto.getRandomValues(new Uint8Array(16)),b=>b.toString(16).padStart(2,'0')).join('');
 go.disabled=false;msg.textContent='Файл выбран.'
};
go.onclick=async()=>{
 go.disabled=input.disabled=true;
 while(offset<file.size){
  let end=Math.min(offset+part,file.size),ok=false;
  for(let i=0;i<3;i++){
   msg.textContent=(i?'Повторная отправка · ':'Загрузка · ')+bar.value+'%';
   const ctrl=new AbortController(),timeout=setTimeout(()=>ctrl.abort(),100000);
   try{
    const r=await fetch('/upload',{method:'POST',signal:ctrl.signal,headers:{'X-Key':key,'X-Upload':uid,'X-Size':String(file.size),'X-Name':encodeURIComponent(file.name),'X-Offset':String(offset)},body:file.slice(offset,end)});
    if(r.status===202||r.status===200){ok=true;break}
    if(r.status>=400&&r.status<500){msg.textContent=await r.text();return}
   }catch(e){}finally{clearTimeout(timeout)}
   await new Promise(resolve=>setTimeout(resolve,1500*(i+1)))
  }
  if(!ok){msg.textContent='Связь прервалась. Продолжи загрузку.';go.disabled=false;go.textContent='Продолжить';return}
  offset=end;bar.value=Math.floor(100*offset/file.size)
 }
 msg.textContent='Книга в очереди. Можно вернуться в Telegram.';go.textContent='Загружено';
};
</script></html>"""
