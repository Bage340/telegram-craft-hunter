"""Local-only Telegram QR login. The short-lived token is never written or printed."""

import asyncio
import getpass
import json
import logging
import re
import sys
import time
import tkinter as tk
import warnings

import qrcode
from telethon import errors

from .instance import InstanceLock
from .local_login import ROOT, profile_text
from .remote_auth import LoginError, TelegramAuth, validate_app_credentials
from .vault import restrict_directory


def read_windows_clipboard():
    root = tk.Tk()
    root.withdraw()
    try:
        return root.clipboard_get()
    except tk.TclError:
        return ""
    finally:
        root.destroy()


def clipboard_credentials(*, wait_for_enter, read_clipboard):
    values = []
    for field in ("API ID", "API hash"):
        for _ in range(3):
            wait_for_enter(f"Скопируйте {field} на сайте и здесь нажмите Enter: ")
            value = read_clipboard().strip()
            try:
                if field == "API ID":
                    value = validate_app_credentials(value, "a" * 32)[0]
                else:
                    value = validate_app_credentials("1", value)[1]
            except LoginError:
                print(f"В буфере не распознан {field}. Скопируйте его ещё раз.")
            else:
                values.append(value)
                break
        else:
            raise LoginError("invalid_credentials_format")
    return values[0], values[1]


def qr_matrix(url):
    if not re.fullmatch(r"tg://login\?token=[A-Za-z0-9_-]+", url):
        raise ValueError("Unexpected QR login token format")
    qr = qrcode.QRCode(border=4, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(url)
    qr.make(fit=True)
    return qr.get_matrix()


class QRWindow:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Craft Hunter - Telegram QR")
        self.root.resizable(False, False)
        self.closed = False
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        tk.Label(
            self.root,
            text="Telegram на телефоне → Настройки → Устройства → Подключить устройство",
            padx=15,
            pady=12,
        ).pack()
        self.canvas = tk.Canvas(self.root, background="white", highlightthickness=0)
        self.canvas.pack(padx=15, pady=(0, 15))

    def draw(self, matrix):
        size = 8
        self.canvas.delete("all")
        self.canvas.config(width=len(matrix) * size, height=len(matrix) * size)
        for y, row in enumerate(matrix):
            for x, dark in enumerate(row):
                if dark:
                    self.canvas.create_rectangle(
                        x * size,
                        y * size,
                        (x + 1) * size,
                        (y + 1) * size,
                        fill="black",
                        outline="black",
                    )
        self.pump()

    def pump(self):
        if not self.closed:
            self.root.update()

    def hide(self):
        if not self.closed:
            self.root.withdraw()

    def close(self):
        self.closed = True
        self.root.destroy()

    def destroy(self):
        if not self.closed:
            self.close()


async def run_qr(backend, view, *, read_secret, report=lambda _: None, max_seconds=300):
    waiter = None
    completed = False
    try:
        await asyncio.wait_for(backend.client.connect(), 20)
        deadline = time.monotonic() + max_seconds
        while time.monotonic() < deadline:
            if view.closed:
                raise ValueError("QR window closed")
            qr = await asyncio.wait_for(backend.client.qr_login(), 20)
            waiter = asyncio.create_task(qr.wait())
            await asyncio.sleep(0)  # Install Telethon's update handler before the QR is visible.
            view.draw(qr_matrix(qr.url))
            report("qr_scan")
            while not waiter.done():
                if view.closed:
                    raise ValueError("QR window closed")
                if time.monotonic() >= deadline:
                    raise TimeoutError
                view.pump()
                await asyncio.sleep(0.05)
            try:
                user = await waiter
            except TimeoutError:
                continue  # Telegram's short-lived QR expired; request a new one.
            except errors.SessionPasswordNeededError:
                view.hide()
                report("password")
                password = await asyncio.to_thread(
                    read_secret, "Пароль двухэтапной проверки Telegram: "
                )
                try:
                    user = await asyncio.wait_for(backend.client.sign_in(password=password), 30)
                finally:
                    del password
            if user.bot:
                raise LoginError("user_account_required")
            report("saving")
            backend.persist()
            completed = True
            break
        if not completed:
            raise TimeoutError
    finally:
        if waiter and not waiter.done():
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
        try:
            view.destroy()
        finally:
            await backend.close()
    if backend.cleanup_uncertain:
        raise LoginError("cleanup_uncertain")
    return True


def main():
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    warnings.filterwarnings("error", category=getpass.GetPassWarning)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Откройте START_QR_LOGIN.cmd непосредственно на компьютере.")
        raise SystemExit(2)
    secure = ROOT / "data" / "secure-local"
    vault, profile, status = secure / "account.dpapi", secure / "local.env", secure / "status.json"
    try:
        restrict_directory(secure)
        with InstanceLock(str(vault) + ".lock"):
            if vault.exists() or profile.exists():
                raise LoginError("protected_session_already_exists")

            def report(stage):
                status.write_text(json.dumps({"stage": stage}), encoding="utf-8")

            backend = None
            try:
                report("credentials")
                print("Локальный вход по QR. Значения читаются из буфера без отображения.")
                api_id, api_hash = clipboard_credentials(
                    wait_for_enter=getpass.getpass, read_clipboard=read_windows_clipboard
                )
                backend = TelegramAuth(api_id, api_hash, vault)
                del api_id, api_hash
                view = QRWindow()
                asyncio.run(run_qr(backend, view, read_secret=getpass.getpass, report=report))
                with profile.open("x", encoding="utf-8") as output:
                    output.write(profile_text(vault, secure / "hunter.sqlite3"))
                report("complete")
                print("Вход выполнен. Сессия сохранена защищённо. Сообщите в чат: готово.")
            except BaseException as exc:
                status.write_text(
                    json.dumps(
                        {
                            "stage": "cleanup_uncertain"
                            if backend and backend.cleanup_uncertain
                            else "failed",
                            "error_type": type(exc).__name__,
                            "reason": "invalid_credentials_format"
                            if isinstance(exc, LoginError)
                            and str(exc) == "invalid_credentials_format"
                            else "other",
                        }
                    ),
                    encoding="utf-8",
                )
                raise
    except (Exception, KeyboardInterrupt):
        print("Вход не завершён. Сообщите в чат, что возникла ошибка; данные не присылайте.")
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
