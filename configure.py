"""Interactive setup on the target VM. Does not transmit values or overwrite files."""

from getpass import getpass
import os
import re


def setup():
    fields = {
        "TELEGRAM_API_ID": r"[1-9][0-9]+",
        "TELEGRAM_API_HASH": r"[a-fA-F0-9]{32}",
        "BOT_TOKEN": r"[0-9]+:[a-zA-Z0-9_-]+",
        "OWNER_ID": r"[1-9][0-9]+",
    }
    if os.path.exists(".env"):
        raise SystemExit("Файл .env уже существует.")
    values = {}
    for name, pattern in fields.items():
        value = getpass(name + " (ввод скрыт) ").strip()
        if not re.fullmatch(pattern, value):
            raise SystemExit("Проверь поле " + name)
        values[name] = value
    with os.fdopen(
        os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"
    ) as file:
        for key, value in values.items():
            file.write(f"{key}={value}\n")


if __name__ == "__main__":
    setup()
