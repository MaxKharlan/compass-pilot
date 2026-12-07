"""One-time credentials and readiness check for the local Compose demo."""

import json
import os
import secrets
from urllib.request import Request, urlopen

from db import connect, password_hash


def create_demo_accounts():
    passwords = {}
    with connect(write=True) as db:
        for role in ("volunteer", "coordinator"):
            existing = db.execute("SELECT role FROM staff WHERE username = ?", (role,)).fetchone()
            if existing:
                if existing["role"] != role:
                    raise ValueError(f"У существующего логина {role} другая роль.")
                continue
            password = secrets.token_urlsafe(24)
            salt = secrets.token_hex(16)
            db.execute(
                "INSERT INTO staff (username, role, salt, password) VALUES (?, ?, ?, ?)",
                (role, role, salt, password_hash(password, salt)),
            )
            passwords[role] = password
    return passwords


def load_model(model):
    request = Request(
        "http://ollama:11434/api/generate",
        data=json.dumps({"model": model, "stream": False}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=300) as response:
        result = json.load(response)
    if not isinstance(result, dict) or result.get("done") is not True:
        raise ValueError("Ollama не подтвердила загрузку модели.")


def main():
    model = os.environ["MODEL"]
    print(f"Загружаем {model} в память…", flush=True)
    try:
        load_model(model)
    except (OSError, ValueError) as error:
        raise SystemExit(f"Не удалось загрузить {model}. Проверьте логи сервиса ollama. {error}")
    passwords = create_demo_accounts()
    url = f"http://127.0.0.1:{os.environ['SITE_PORT']}"
    print(f"Гостевой чат  {url}")
    if passwords:
        print("Сохраните выданные пароли. Они появятся только при создании учётных записей.")
    for role in ("volunteer", "coordinator"):
        print(f"{url}/{role}   Логин {role}")
        if role in passwords:
            print(f"  Пароль   {passwords[role]}")
        else:
            print("  Используйте пароль, который сохранили ранее.")


if __name__ == "__main__":
    main()
