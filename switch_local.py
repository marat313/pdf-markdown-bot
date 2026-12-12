"""One-off manual cutover. Run only on the prepared host after stopping Render."""

import os
import sys
import socket
import requests


def cutover():
    if os.getenv("PDFSCAN_LOCAL") != "1" or sys.argv[1:] != ["--render-stopped"]:
        raise SystemExit("Stop Render first, then pass --render-stopped.")
    with socket.create_connection(("telegram", 8081), timeout=5):
        pass
    base = "https://api.telegram.org/bot" + os.environ["BOT_TOKEN"] + "/"
    for method in ["deleteWebhook", "logOut"]:
        try:
            r = requests.post(base + method, timeout=30, allow_redirects=False)
            if r.status_code != 200 or not r.json().get("ok"):
                raise SystemExit(
                    f"{method} failed (HTTP {r.status_code}). Check bot status."
                )
        except (requests.RequestException, ValueError):
            raise SystemExit("Could not confirm " + method) from None
    print("Cloud Bot API logged out. Start pdfscan now.")


if __name__ == "__main__":
    cutover()
