"""One-off Cloud Run Job argument override. Never used on normal starts."""
import os
import sys
import requests


def switch(url, bot):
    if os.getenv("CLOUD_RUN_JOB") != "pdfscan-worker":
        raise ValueError("Unexpected job")
    if url not in (
        "https://pdfscan-web-193340646286.us-central1.run.app",
        "https://pdf-markdown-bot.onrender.com",
    ):
        raise ValueError("Unexpected destination")
    if requests.get(url + "/health", timeout=90, allow_redirects=False).status_code != 200:
        raise RuntimeError("Health check failed")
    target = url + "/telegram"
    bot.api("setWebhook", url=target, secret_token=bot.webhook_secret(),
            allowed_updates='["message"]', max_connections=1, drop_pending_updates="false")
    if bot.api("getWebhookInfo")["url"] != target:
        raise RuntimeError("Webhook mismatch")


if __name__ == "__main__":
    import bot
    try:
        switch(sys.argv[1].rstrip("/"), bot)
    except Exception as exc:
        sys.exit("Check webhook state: " + type(exc).__name__)
    print("Webhook verified")
