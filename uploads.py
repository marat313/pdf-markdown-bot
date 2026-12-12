"""One private PDF at a time. Never use client paths or expose uploaded bytes."""

import queue, secrets, tempfile, threading, time
from pathlib import Path
from urllib.parse import unquote
from dataclasses import dataclass, field
import hashlib, json, os, zlib, base64
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag


def cipher():
    return AESGCM(
        hashlib.sha256(b"PdfScan3 backup" + os.environ["BOT_TOKEN"].encode()).digest()
    )


def binding(identity, opts):
    return json.dumps([identity, opts], sort_keys=True).encode()


def seal(data, identity, opts):
    nonce = os.urandom(12)
    return nonce + cipher().encrypt(
        nonce, zlib.compress(data, 1), binding(identity, opts)
    )


def unseal(data, identity, opts):
    return zlib.decompress(
        cipher().decrypt(data[:12], data[12:], binding(identity, opts))
    )


LIMIT = 100 * 1024**2
CHUNK = 4 * 1024**2
TTL = 1800


@dataclass(frozen=True)
class Book:
    path: Path
    name: str
    live: dict = field(default_factory=dict, compare=False)


class Slot:
    def __init__(self):
        self.lock = threading.RLock()
        self.timer = None
        self.token = None
        self.book = None
        self.busy = None
        self.finished = None
        self.live = {}
        self.restore = None

    def cancel(self):
        with self.lock:
            if self.timer:
                self.timer.cancel()
            if self.book:
                self.book.path.unlink(missing_ok=True)
            self.token = self.book = self.timer = None
            self.received = {}
            self.restore = None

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
            self.finished = None
            self.live = {}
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
                    if not item.live.get("end"):
                        item.live.update(status="Задание снято с очереди", end="cancel")
                    if item.live.get("end") == "cancel":
                        item.live.pop("backup", None)
                    self.busy = None

    def valid(self, key):
        return bool(
            self.token
            and secrets.compare_digest(key, self.token)
            and time.monotonic() < self.deadline
        )

    def accept(self, key, identity, name, total, offset, data, pending, digest=None):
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
                self.began = time.monotonic()
                self.parallel = bool(digest)
                self.total = total
            if (self.identity, self.total, self.book.name) != (identity, total, name):
                return 409, "Эта ссылка уже занята. Запроси /large."
            if self.parallel != bool(digest):
                return 409, "Повтори выбор PDF."
            if digest:
                if (
                    offset % CHUNK
                    or len(data) != min(CHUNK, total - offset)
                    or hashlib.sha256(data).hexdigest() != digest
                ):
                    return 422, "Ошибка проверки части PDF."
                if offset in self.received and self.received[offset] != digest:
                    return 409, "Другая часть PDF."
                with self.book.path.open("r+b") as f:
                    f.seek(offset)
                    f.write(data)
                self.received[offset] = digest
                if len(self.received) < (total + CHUNK - 1) // CHUNK:
                    return 202, "Продолжить"
                signature = hashlib.sha256(
                    "".join(self.received[k] for k in sorted(self.received)).encode()
                ).hexdigest()
                if signature != identity:
                    return 409, "Файл изменился. Запроси /large."
            else:
                size = self.book.path.stat().st_size
                with self.book.path.open("r+b") as f:
                    f.seek(offset)
                    if offset == size:
                        f.write(data)
                    elif offset > size or f.read(len(data)) != data:
                        return 409, "Неверная часть. Запроси /large."
                if offset + len(data) < total:
                    return 202, "Продолжить"
            self.live = self.book.live
            self.live.update(
                identity=identity,
                status="В очереди",
                elapsed=time.monotonic() - self.began,
                resume=self.restore[1]
                if digest and self.restore and self.restore[0] == identity
                else None,
            )
            self.finished = (key, identity, time.monotonic() + 86400)
            try:
                pending.put_nowait((self.book, self.opts))
            except queue.Full:
                self.finished = None
                return 503, "Очередь заполнена. Повтори отправку чуть позже."
            self.busy = self.book
            self.book = None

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
            and len(uid) in (32, 64)
        ):
            return respond(h, 403, "Запроси /large.")
        action = headers.get("X-Action")
        if action in ("state", "restore"):
            return control(h, key, uid, action)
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
        digest = headers.get("X-Digest")
        if len(uid) == 64 and not digest:
            return respond(h, 400, "Нужна контрольная сумма.")
        code, msg = slot.accept(key, uid, name, total, offset, data, pending, digest)
    except ValueError:
        code, msg = 400, "Проверь PDF."
    except OSError:
        code, msg = 503, "Ошибка записи. Запроси /large."
    respond(h, code, msg)


def control(h, key, uid, action):
    n = int(h.headers.get("Content-Length", "0"))
    if h.headers.get("Transfer-Encoding") or not 0 <= n <= CHUNK:
        return respond(h, 413, "Размер")
    with slot.lock:
        done = (
            slot.finished
            and slot.finished[:2] == (key, uid)
            and time.monotonic() < slot.finished[2]
        )
        if not done and not slot.valid(key):
            return respond(h, 403, "Запроси новую ссылку через /large.")
        opts = slot.opts
        if action == "state":
            if done:
                live = slot.live
                seq, blob = live.get("backup", (0, None))
                state = dict(
                    queued=True, status=live["status"], end=live.get("end"), seq=seq
                )
                if blob and str(seq) != h.headers.get("X-Seq"):
                    state["data"] = base64.b64encode(blob).decode()
            elif slot.book and slot.identity != uid:
                return respond(h, 409, "Выбери тот же PDF.")
            else:
                state = dict(received=sorted(slot.received))
        elif done or not n:
            return respond(h, 409, "Уже в очереди")
    if action == "state":
        return respond(h, 200, json.dumps(state), "application/json")
    h.connection.settimeout(45)
    try:
        resume = unseal(h.rfile.read(n), uid, opts)
    except (InvalidTag, ValueError, zlib.error):
        return respond(h, 422, "Проверь режим, язык и диапазон страниц.")
    with slot.lock:
        if not slot.valid(key):
            return respond(h, 403, "Ссылка истекла")
        slot.restore = (uid, resume)
    return respond(h, 200, "OK")


PAGE = (
    r"""<!doctype html><html lang="ru"><meta charset="utf-8">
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
<small>Оставь страницу открытой до готовности книги. Браузер сохраняет зашифрованный прогресс. Для продолжения выбери тот же PDF. Ссылка на загрузку действует 30 минут. Не пересылай её другим людям.</small></main>
<script>"""
    + Path(__file__).with_name("upload.js").read_text(encoding="utf8")
    + "</script></html>"
)
