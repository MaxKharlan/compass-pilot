import argparse
import getpass
import os
import re
from urllib.parse import urlsplit

from dotenv import load_dotenv
import uvicorn

from db import BASE, initialize, save_staff


def validate_configuration():
    public = os.getenv("COMPASS_PUBLIC_URL", "")
    if public:
        url = urlsplit(public)
        if (url.scheme != "https" or not url.hostname or url.username or url.password or
                url.path not in ("", "/") or url.query or url.fragment or len(public) > 512):
            raise SystemExit("COMPASS_PUBLIC_URL должен быть корневым HTTPS-адресом без параметров.")
    for key in ("COMPASS_ALERT_SECONDS", "COMPASS_TARGET_SECONDS"):
        try:
            if int(os.getenv(key, "1")) < 1:
                raise ValueError
        except ValueError:
            raise SystemExit(f"{key} должен быть положительным числом секунд.")
    if os.getenv("COMPASS_SMTP_HOST"):
        keys = ["COMPASS_SMTP_FROM", "COMPASS_COORDINATOR_EMAIL"]
        if os.getenv("COMPASS_SMTP_USER"):
            keys.append("COMPASS_SMTP_PASSWORD")
        missing = [key for key in keys if not os.getenv(key)]
        if missing:
            raise SystemExit("Заполните настройки SMTP: " + ", ".join(missing))
        if os.getenv("COMPASS_SMTP_TLS", "starttls") not in {"starttls", "implicit", "none"}:
            raise SystemExit("COMPASS_SMTP_TLS должен быть starttls, implicit или none.")


def main():
    load_dotenv(BASE / ".env")
    parser = argparse.ArgumentParser(description="COMPASS · учебный MVP")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    parser.add_argument("--demo", action="store_true", help="Сохранено для совместимости со старыми командами запуска")
    parser.add_argument("--fast-timers", action="store_true", help="Сигнал через 15 с, цель 25 с")
    parser.add_argument("--set-password", nargs=2, metavar=("LOGIN", "ROLE"),
                        help="Создать участника или сменить пароль. Роль volunteer или coordinator")
    args = parser.parse_args()
    if args.fast_timers:
        os.environ["COMPASS_ALERT_SECONDS"] = "15"
        os.environ["COMPASS_TARGET_SECONDS"] = "25"
    validate_configuration()
    if args.set_password:
        username, role = args.set_password
        if not re.fullmatch(r"[a-z0-9_.-]{3,32}", username) or role not in {"volunteer", "coordinator"}:
            parser.error("Логин: 3–32 латинских символа или цифры. Роль: volunteer или coordinator.")
        password = getpass.getpass("Новый пароль (от 12 символов): ")
        if not 12 <= len(password) <= 128 or password != getpass.getpass("Повторите пароль: "):
            parser.error("Пароли должны совпадать и содержать 12–128 символов.")
        initialize()
        save_staff(username, role, password)
        print(f"Учётная запись {username} сохранена.")
        return
    uvicorn.run("app:app", host=args.host, port=args.port, access_log=False,
                forwarded_allow_ips=os.getenv("COMPASS_TRUSTED_PROXY", "127.0.0.1"))


if __name__ == "__main__":
    main()
