"""Two explicit backends. Only the private Compose service can return disk paths."""

import hashlib
import os
from pathlib import Path
import time

import requests
from engine import InputError, TOKEN

LOCAL = os.getenv("PDFSCAN_LOCAL") == "1"
API = "http://telegram:8081" if LOCAL else "https://api.telegram.org"
ROOT = Path("/var/lib/telegram-bot-api")
BOOK_LIMIT = 100 * 1024**2
STATE = Path("/state")
CLOUD_LIMIT = 20_000_000


def request(method, files=None, **data):
    timeout = (
        (3, 5)
        if method == "editMessageText"
        else (10, 600 if LOCAL and method == "getFile" else 100)
    )
    res = requests.post(
        f"{API}/bot{TOKEN}/{method}",
        data=data,
        files=files,
        timeout=timeout,
        allow_redirects=False,
    )
    res.raise_for_status()
    return res.json()["result"]


def local_path(file_path, expected, limit):
    path = Path(file_path).resolve(strict=True)
    if not path.is_relative_to(ROOT.resolve()) or not path.is_file():
        raise InputError("Telegram вернул недоступный путь.")
    size = path.stat().st_size
    if not 0 < size <= limit or expected and size != expected:
        raise InputError("Не совпадает размер файла Telegram.")
    return path


def book_path(d, api):
    if not LOCAL or d.get("file_size", 0) > BOOK_LIMIT:
        raise InputError(
            "Прямой приём больших PDF требует локального сервера Telegram. Лимит книги — 100 МБ."
        )
    path = local_path(
        api("getFile", file_id=d["file_id"])["file_path"],
        d.get("file_size"),
        BOOK_LIMIT,
    )
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise InputError("Не найден заголовок PDF.")
    return path


def fetch(d, api, check):
    if d.get("file_size", 0) > CLOUD_LIMIT:
        raise InputError("Лимит инструмента — 20 МБ.")
    path = api("getFile", file_id=d["file_id"])["file_path"]
    if LOCAL:
        return local_path(path, d.get("file_size"), CLOUD_LIMIT).read_bytes()
    data = bytearray()
    with requests.get(f"{API}/file/bot{TOKEN}/{path}", stream=True, timeout=60) as r:
        r.raise_for_status()
        for chunk in r.iter_content(262144):
            check()
            data.extend(chunk)
            if len(data) > CLOUD_LIMIT:
                raise InputError("Для больших PDF нажми /large.")
    return bytes(data)


def attach_checkpoint(path, opts, tick, check):
    """Resume the same PDF on redelivery, including after a VM restart."""
    import uploads
    from cryptography.exceptions import InvalidTag

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024**2):
            check()
            digest.update(chunk)
    identity = digest.hexdigest()
    filename = hashlib.sha256(uploads.binding(identity, opts)).hexdigest() + ".snap"
    target = STATE / filename
    try:
        for old in STATE.glob("*.snap"):
            if time.time() - old.stat().st_mtime > 7 * 86400:
                old.unlink(missing_ok=True)
        if target.exists():
            tick.resume = uploads.unseal(target.read_bytes(), identity, opts)
    except (InvalidTag, ValueError, OSError):
        print("Checkpoint unavailable", flush=True)

    def save(data):
        tmp = target.with_suffix(".tmp")
        try:
            tmp.write_bytes(uploads.seal(data, identity, opts))
            tmp.replace(target)
        except OSError:
            print("Checkpoint disk error", flush=True)

    tick.backup = save
    return target
