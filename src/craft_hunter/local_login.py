"""User-operated local Telegram login; no tunnel or plaintext credential files."""

import asyncio
import getpass
import json
import logging
import sys
import warnings

from .instance import InstanceLock
from .paths import project_root
from .remote_auth import AuthFlow, LoginError
from .vault import restrict_directory

ROOT = project_root()
SAFE_REASONS = {
    "closed_or_expired",
    "factor_not_accepted",
    "invalid_credentials_format",
    "invalid_factor_format",
    "login_incomplete",
    "protected_state_not_saved",
    "telegram_request_failed_no_retry",
    "unsupported_or_paid_login",
    "vault_already_exists",
    "wrong_stage",
}


def failure_status(flow, step, exc):
    reason = str(exc) if isinstance(exc, LoginError) and str(exc) in SAFE_REASONS else "other"
    return {
        "stage": "cleanup_uncertain"
        if flow.backend and flow.backend.cleanup_uncertain
        else "failed",
        "step": step,
        "reason": reason,
        "error_type": type(exc).__name__,
    }


async def run_interactive(flow, *, read_line, read_secret, report):
    """Drive the existing login state machine without printing any input values."""
    try:
        report("credentials")
        api_id = read_secret("API ID (вставьте и нажмите Enter): ").strip()
        api_hash = read_secret("API hash (вставьте и нажмите Enter): ").strip()
        phone = read_line("Номер Telegram в международном формате, например +79991234567: ").strip()
        await flow.step("credentials", {"api_id": api_id, "api_hash": api_hash, "phone": phone})
        del api_id, api_hash, phone
        while flow.stage in {"code", "password"}:
            stage = flow.stage
            report(stage)
            prompt = (
                "Код из Telegram (не из этого чата): "
                if stage == "code"
                else "Пароль двухэтапной проверки Telegram: "
            )
            value = read_secret(prompt)
            try:
                await flow.step(stage, {stage: value})
            except LoginError as exc:
                if str(exc) != "factor_not_accepted" or flow.closed:
                    raise
                print("Код или пароль не принят. Проверьте и попробуйте ещё раз.", flush=True)
            finally:
                del value
    finally:
        if flow.backend:
            await flow.backend.close()
    if flow.backend and flow.backend.cleanup_uncertain:
        raise LoginError("cleanup_uncertain")
    if flow.stage != "complete":
        raise LoginError("login_incomplete")
    report("complete")
    return True


def profile_text(vault, database):
    return (
        f'TG_VAULT="{vault.as_posix()}"\n'
        f'HUNTER_DB="{database.as_posix()}"\n'
        "REQUEST_INTERVAL=2\nMAX_REQUESTS=120\nNOTIFY_ENABLED=false\n"
        "SCAN_RANGES=MythMask:1:25\n"
        "WATCH_SLUGS=MythMask-1,MythMask-3,MythMask-4,MythMask-22,MythMask-23\n"
        "WATCH_PEERS=me\n"
    )


def main():
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    warnings.filterwarnings("error", category=getpass.GetPassWarning)
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Откройте START_LOGIN.cmd на компьютере; перенаправленный ввод запрещён.")
        raise SystemExit(2)
    secure = ROOT / "data" / "secure-local"
    vault, profile, status = secure / "account.dpapi", secure / "local.env", secure / "status.json"
    try:
        restrict_directory(secure)
        with InstanceLock(str(vault) + ".lock"):
            if vault.exists() or profile.exists():
                raise LoginError("protected_session_already_exists")

            last_step = "starting"

            def report(stage):
                nonlocal last_step
                last_step = stage
                # No input, credentials, exception strings, phone number, or session data.
                status.write_text(json.dumps({"stage": stage}), encoding="utf-8")

            flow = AuthFlow(vault)
            print("Локальный вход Craft Hunter. Значения ниже не отображаются при вводе.")
            print("Скопируйте значения с my.telegram.org. Коды в чат не отправляйте.\n")
            try:
                asyncio.run(
                    run_interactive(
                        flow,
                        read_line=input,
                        read_secret=getpass.getpass,
                        report=lambda stage: report("saving" if stage == "complete" else stage),
                    )
                )
                with profile.open("x", encoding="utf-8") as output:
                    output.write(profile_text(vault, secure / "hunter.sqlite3"))
                report("complete")
                print("\nВход выполнен. Сессия сохранена защищённо. Сообщите в чат: готово.")
            except BaseException as exc:
                status.write_text(
                    json.dumps(failure_status(flow, last_step, exc)), encoding="utf-8"
                )
                raise
    except (Exception, KeyboardInterrupt):
        print("\nВход не завершён. Сообщите в чат, что возникла ошибка; данные не присылайте.")
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
