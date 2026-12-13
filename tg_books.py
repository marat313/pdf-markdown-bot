"""One private Telegram document per Cloud Run execution. No user login."""

import asyncio
import hashlib
import os
import re
import time

LIMIT = 200 * 1024**2
BLOCK = 512 * 1024


class Cancelled(Exception):
    pass


class NotConfigured(Exception):
    pass


async def transfer(client, doc, owner, path, report):
    mid = doc["message_id"]
    size = doc["file_size"]
    if not 0 < size <= LIMIT or not doc["file_name"].lower().endswith(".pdf"):
        raise ValueError("Invalid book")
    message = await client.get_messages(None, ids=mid)
    if (
        not message
        or message.id != mid
        or not message.is_private
        or message.out
        or str(message.sender_id) != owner
        or not message.document
        or message.document.size != size
    ):
        raise ValueError("Document mismatch")

    done = 0

    async def lane(offset):
        nonlocal done
        # Both iterators use one authenticated client. Writes never cross an await.
        stream = client.iter_download(
            message.document,
            offset=offset,
            stride=2 * BLOCK,
            request_size=BLOCK,
            limit=512,
        )
        async with stream:
            async for data in stream:
                if not data or len(data) != min(BLOCK, size - offset):
                    raise ValueError("Incomplete block")
                out.seek(offset)
                out.write(data)
                done += len(data)
                report(done, size)
                offset += 2 * BLOCK
                if offset >= size:
                    return
        raise ValueError("Incomplete transfer")

    with path.open("w+b") as out:
        tasks = [asyncio.create_task(lane(i)) for i in (0, BLOCK) if i < size]
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        out.seek(0)
        if done != size or b"%PDF-" not in out.read(1024):
            raise ValueError("Invalid PDF")
        out.seek(0)
        return hashlib.file_digest(out, "sha256").hexdigest()


async def receive(doc, token, owner, path, report):
    from telethon import TelegramClient
    from telethon.sessions import MemorySession

    pair = re.fullmatch(
        r"([1-9][0-9]{0,9}):([a-fA-F0-9]{32})", os.getenv("PDFSCAN_TG", "").strip()
    )
    if not pair:
        raise NotConfigured()
    client = TelegramClient(
        MemorySession(),
        int(pair[1]),
        pair[2],
        receive_updates=False,
        connection_retries=2,
        request_retries=2,
        flood_sleep_threshold=10,
        timeout=15,
    )
    try:
        await client.start(bot_token=token)
        return await transfer(client, doc, owner, path, report)
    finally:
        await client.disconnect()


def fetch(doc, token, owner, path, report):
    start = time.monotonic()
    digest = asyncio.run(
        asyncio.wait_for(receive(doc, token, owner, path, report), timeout=900)
    )
    return digest, time.monotonic() - start
