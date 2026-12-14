"""Cloud Run HTTP front end and finite worker. Never sets a webhook on startup."""

import base64, hashlib, hmac, json, os, re, secrets, tempfile, time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote
from http.server import ThreadingHTTPServer

import bot, uploads
import aicheck


def sha(data):
    return hashlib.sha256(data).hexdigest()


def storage():
    from google.cloud import storage

    return storage.Client().bucket(os.environ["PDFSCAN_BUCKET"])


def launch(job):
    import google.auth
    from google.auth.transport.requests import AuthorizedSession

    credentials, _ = google.auth.default(
        scopes=["https://www.googleapis.com/auth/cloud-platform"]
    )
    url = "https://run.googleapis.com/v2/" + os.environ["PDFSCAN_JOB"] + ":run"
    with AuthorizedSession(credentials) as session:
        response = session.post(
            url,
            json={
                "overrides": {
                    "containerOverrides": [
                        {"env": [{"name": "PDFSCAN_ID", "value": job}]}
                    ]
                }
            },
            timeout=30,
        )
        response.raise_for_status()


class Store:
    def __init__(self, bucket):
        self.bucket = bucket

    def get(self, name, default=None, binary=False):
        from google.api_core.exceptions import NotFound

        try:
            raw = self.bucket.blob(name).download_as_bytes()
        except NotFound:
            return default
        data = uploads.cipher().decrypt(raw[:12], raw[12:], name.encode())
        return data if binary else json.loads(data)

    def put(self, name, value, once=False):
        from google.api_core.exceptions import PreconditionFailed

        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        nonce = os.urandom(12)
        raw = nonce + uploads.cipher().encrypt(nonce, data, name.encode())
        try:
            self.bucket.blob(name).upload_from_string(
                raw, if_generation_match=0 if once else None
            )
            return True
        except PreconditionFailed:
            if not once:
                raise
            return False

    def remove(self, name):
        from google.api_core.exceptions import NotFound

        try:
            self.bucket.blob(name).delete()
        except NotFound:
            pass


def signature(seed):
    return (
        base64.urlsafe_b64encode(
            hmac.digest(bot.TOKEN.encode(), b"cloud-link:" + seed.encode(), "sha256")[
                :16
            ]
        )
        .decode()
        .rstrip("=")
    )


def valid_key(key):
    return bool(
        re.fullmatch("[a-zA-Z0-9_-]{44}", key)
        and hmac.compare_digest(signature(key[:22]), key[22:])
    )


class Gateway:
    def __init__(self, store, start=launch):
        self.store = store
        self.start = start
        self.update = None

    def issue(self, opts):
        seed = secrets.token_urlsafe(16)
        token = seed + signature(seed)
        job = sha(token.encode())[:32]
        self.store.put(
            job + "/link", dict(opts=dict(opts, op="book"), expires=time.time() + 1800)
        )
        self.store.put("latest-link", job)
        return token

    def status(self, job):
        state = self.store.get(job + "/status", {})
        if not state.get("end") and time.time() - state.get("at", time.time()) > 8100:
            return dict(
                status="Время задания истекло. Отправь книгу ещё раз.", end="error"
            )
        return state

    def submit(self, job, request):
        if self.store.get(job + "/claimed") or not self.store.put(
            job + "/request", request, once=True
        ):
            return
        self.store.put("latest", job)
        self.store.put(
            job + "/status", dict(status="В очереди Google Cloud", at=time.time())
        )
        # Acknowledge the accepted request before the potentially slow Cloud Run launch.
        # Notification failure must not block an already persisted conversion.
        message_id = None
        try:
            notice = bot.reply("Файл принят.\nЗапускаю обработку…")
            message_id = notice.get("message_id")
            if isinstance(message_id, int) and message_id > 0:
                self.store.put(job + "/notice", dict(message_id=message_id))
        except Exception as exc:
            print("Queue notification", type(exc).__name__, flush=True)
        try:
            self.start(job)
        except Exception:
            self.store.put(
                job + "/status",
                dict(status="Запуск не подтверждён. Проверь /status.", end="error"),
            )
            if isinstance(message_id, int) and message_id > 0:
                bot.Progress(bot.OWNER, message_id).edit("Запуск не подтверждён. Проверь статус.")
            raise

    def enqueue(self, d, opts):
        self.submit(self.update, dict(document=d, opts=opts))

    def message(self, key, message):
        if (
            str(message.get("chat", {}).get("id")) != bot.OWNER
            or message["chat"].get("type") != "private"
        ):
            return
        self.update = hmac.digest(
            bot.TOKEN.encode(), f"update:{key}".encode(), "sha256"
        ).hex()[:32]
        text = message.get("text", "").strip()
        if text == "/aicheckoff":
            link = self.store.get("latest-link")
            if link and not self.store.get(link + "/status"):
                self.store.remove("latest-link")
        if text in ("/status", "/stats", "Статус", "/cancel", "Отмена", "/clear"):
            job = self.store.get("latest")
            state = self.status(job) if job else {}
            running = bool(state and not state.get("end"))
            if text in ("/status", "/stats", "Статус"):
                return bot.reply(state.get("status", "Свободен"), bot.BUSY if running else bot.HOME)
            if text in ("/cancel", "Отмена") and running:
                self.store.put(job + "/cancel", True)
                return bot.reply("Отмена запрошена.", bot.BUSY)
            # Only revoke the unsubmitted link. Never delete an active job's input.
            link = self.store.get("latest-link")
            if link and not self.store.get(link + "/status"):
                self.store.remove("latest-link")
            if text == "/clear":
                saved = self.store.get("preferences", {})
                opts = dict(bot.DEFAULT, **saved.get("options", {}))
                opts.update(op="book", spec="", ai_check=False)
                self.store.put("preferences", dict(options=opts, waiting=False, merge=[]))
                return bot.reply(
                    "Выбор инструмента и незапущенная загрузка отменены."
                    + (" Активное задание не отменено." if running else ""),
                    bot.BUSY if running else bot.HOME)
        saved = self.store.get("preferences", {})
        bot.state.update(saved.get("options", bot.DEFAULT))
        bot.waiting = saved.get("waiting", False)
        bot.merge[:] = saved.get("merge", [])
        bot.last = self.store.get("previous")
        bot.handle(message)
        self.store.put(
            "preferences", dict(options=bot.state, waiting=bot.waiting, merge=bot.merge)
        )

    def upload(self, headers, data):
        key = headers.get("X-Key", "")
        uid = headers.get("X-Upload", "")
        if not valid_key(key) or not re.fullmatch("[0-9a-f]{64}", uid):
            return 403, "Запроси /large."
        job = sha(key.encode())[:32]
        prefix = job + "/"
        meta = self.store.get(prefix + "file")
        if meta and meta["identity"] != uid:
            return 409, "Выбери прежний PDF."
        action = headers.get("X-Action")
        state = self.status(job)
        if state:
            return 200, json.dumps(
                dict(queued=True, cloud=True, **state)
            ) if action == "state" else "OK"
        link = self.store.get(prefix + "link")
        if (
            not link
            or link["expires"] < time.time()
            or self.store.get("latest-link") != job
        ):
            return 403, "Ссылка истекла. Запроси /large."
        if action == "state":
            return 200, json.dumps(
                dict(
                    cloud=True,
                    received=[
                        int(b.name.split("/")[-1])
                        for b in self.store.bucket.list_blobs(prefix=prefix + "part/")
                    ],
                )
            )
        total = int(headers["X-Size"])
        pos = int(headers["X-Offset"])
        if not (
            0 < total <= uploads.LIMIT
            and 0 <= pos < total
            and pos % uploads.CHUNK == 0
            and len(data) == min(total - pos, uploads.CHUNK)
            and sha(data) == headers.get("X-Digest")
        ):
            return 422, "Ошибка проверки части."
        if pos == 0 and b"%PDF-" not in data[:1024]:
            return 400, "Выбери PDF."
        info = dict(name=unquote(headers["X-Name"][:2500]), identity=uid, total=total)
        if not info["name"].lower().endswith(".pdf"):
            return 400, "Нужен PDF."
        if not meta and not self.store.put(prefix + "file", info, once=True):
            meta = self.store.get(prefix + "file")
        if meta and info != meta:
            return 409, "Файл изменился."
        name = prefix + "part/" + str(pos)
        if (
            not self.store.put(name, data, once=True)
            and self.store.get(name, binary=True) != data
        ):
            return 409, "Часть не совпала."
        if (
            len(list(self.store.bucket.list_blobs(prefix=prefix + "part/")))
            < (total + uploads.CHUNK - 1) // uploads.CHUNK
        ):
            return 202, "OK"
        self.submit(job, dict(opts=link["opts"], file=info))
        return 200, "OK"

    def receive(self, h):
        try:
            n = int(h.headers.get("Content-Length", 0))
            if not 0 <= n <= uploads.CHUNK or h.headers.get("Transfer-Encoding"):
                return uploads.respond(h, 413, "Размер")
            h.connection.settimeout(90)
            code, msg = self.upload(h.headers, h.rfile.read(n))
        except (ValueError, KeyError):
            code, msg = 400, "Проверь PDF."
        except Exception as exc:
            print("Upload", type(exc).__name__)
            code, msg = 503, "Повтори загрузку."
        uploads.respond(h, code, msg)


class Progress(dict):
    def __init__(self, store, prefix):
        self.store, self.prefix, self.sent = store, prefix, 0

    def __setitem__(self, k, v):
        if k == "status":
            self.set_status(v)
        else:
            super().__setitem__(k, v)

    def set_status(self, value, force=False):
        super().__setitem__("status", value)
        now = time.monotonic()
        if force or not self.sent or now - self.sent >= 5:
            self.sent = now
            self.store.put(self.prefix + "status", dict(status=value, at=time.time()))
            if self.store.get(self.prefix + "cancel"):
                bot.stop.set()


def download(store, prefix, info, path):
    started = time.monotonic()
    hashes = []
    offsets = range(0, info["total"], uploads.CHUNK)
    # Download bounded groups in parallel, preserve byte order and verify every part.
    def fetch_part(pos):
        chunk = store.get(prefix + "part/" + str(pos), binary=True)
        if not chunk or len(chunk) != min(uploads.CHUNK, info["total"] - pos):
            raise ValueError("Missing or invalid part")
        return chunk

    with ThreadPoolExecutor(max_workers=3) as pool, path.open("wb") as out:
        for start in range(0, len(offsets), 3):
            for chunk in pool.map(fetch_part, offsets[start:start + 3]):
                hashes.append(sha(chunk))
                out.write(chunk)
    if (
        path.stat().st_size != info["total"]
        or sha("".join(hashes).encode()) != info["identity"]
    ):
        raise ValueError("Bad digest")
    print(f"PDF timing stage=storage_download bytes={info['total']} seconds={time.monotonic()-started:.2f}", flush=True)


def worker(store, job):
    if not re.fullmatch("[a-f0-9]{32}", job):
        raise ValueError("Bad job")
    prefix = job + "/"
    req = store.get(prefix + "request")
    if not req or not store.put(prefix + "claimed", True, once=True):
        return
    info = req.get("file")
    opts = req["opts"]
    state = dict(status="Задание прервано. Проверь PDF.", end="error")
    progress = Progress(store, prefix)
    progress.message_id = None
    try:
        try:
            notice = store.get(prefix + "notice", {})
            message_id = notice.get("message_id")
            if isinstance(message_id, int) and message_id > 0:
                progress.message_id = message_id
        except Exception as exc:
            print("Queue notification lookup", type(exc).__name__, flush=True)
        if store.get(prefix + "cancel"):
            state = dict(status="Остановлено", end="cancel")
            if progress.message_id:
                bot.Progress(bot.OWNER, progress.message_id).edit("Обработка отменена.")
            bot.reply("Остановлено.", bot.HOME)
            return
        with tempfile.TemporaryDirectory() as tmp:
            if info:
                path = Path(tmp) / "input.pdf"
                progress["status"] = "Получаю загруженный PDF…"
                if progress.message_id:
                    bot.Progress(bot.OWNER, progress.message_id).edit(progress["status"])
                download(store, prefix, info, path)
                doc = uploads.Book(path, info["name"])
            else:
                doc = req["document"]
            if opts.get("ai_check") is True and aicheck.enabled():
                progress.ai_reserve = lambda: aicheck.claim_daily(store)
            if info:
                checkpoint = "backup/" + sha(uploads.binding(info["identity"], opts) + bot.engine.CONVERTER_REV)

                def attach(tick):
                    tick.resume = store.get(checkpoint, binary=True)

                    def save(data):
                        if len(data) <= 32 * 1024**2:
                            store.put(checkpoint, data)

                    tick.backup = save

                progress.attach = attach
            started = time.monotonic()
            try:
                bot.convert_job(doc, opts, progress)
            finally:
                print(f"PDF timing stage=conversion_and_send seconds={time.monotonic()-started:.2f}", flush=True)
            if info and (bot.counts["done"] or bot.stop.is_set()):
                store.remove(checkpoint)
            if bot.counts["done"]:
                state = dict(status="Готово · результат в Telegram", end="ok")
                if info:
                    store.remove("previous")  # Large files must be uploaded again.
                elif bot.last:
                    store.put("previous", bot.last)
            elif bot.stop.is_set():
                state = dict(status="Остановлено", end="cancel")
    except Exception as exc:
        print("Worker", type(exc).__name__)
        if progress.message_id:
            bot.Progress(bot.OWNER, progress.message_id).edit("Не удалось обработать книгу.")
        bot.reply("Ошибка задания Google Cloud. Проверь /status.", bot.HOME)
        raise
    finally:
        store.put(prefix + "status", state)
        if info:
            for pos in range(0, info["total"], uploads.CHUNK):
                store.remove(prefix + "part/" + str(pos))
        store.remove(prefix + "request")
        store.remove(prefix + "notice")


def main():
    if not bot.OWNER or not bot.TOKEN:
        raise SystemExit("Missing credentials")
    store = Store(storage())
    if os.getenv("CLOUD_RUN_JOB"):
        return worker(store, os.environ["PDFSCAN_ID"])
    uploads.PAGE = re.sub(
        r"<small>.*?</small>",
        "<small>После подтверждения загрузки можно закрыть вкладку. Для продолжения передачи используй ту же ссылку в течение 30 минут. Обработка и временное хранение в Google Cloud.</small>",
        uploads.PAGE,
    )
    gateway = Gateway(store)
    bot.gateway = gateway
    ThreadingHTTPServer(
        ("0.0.0.0", int(os.environ.get("PORT", "8080"))), bot.make_handler()
    ).serve_forever()


if __name__ == "__main__":
    main()
