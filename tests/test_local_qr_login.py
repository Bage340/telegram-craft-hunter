import asyncio
from types import SimpleNamespace

import pytest
from telethon import errors

from craft_hunter.local_qr_login import clipboard_credentials, qr_matrix, run_qr


class FakeQR:
    url = "tg://login?token=not-a-real-token"

    def __init__(self, outcome):
        self.outcome = outcome

    async def wait(self):
        await asyncio.sleep(0)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes = iter(outcomes)
        self.exports = 0

    async def connect(self):
        pass

    async def qr_login(self):
        self.exports += 1
        return FakeQR(next(self.outcomes))

    async def sign_in(self, *, password):
        assert password == "private-test-password"
        return SimpleNamespace(bot=False)


class Backend:
    cleanup_uncertain = False

    def __init__(self, outcomes):
        self.client = FakeClient(outcomes)
        self.persisted = False
        self.closed = False

    def persist(self):
        self.persisted = True

    async def close(self):
        self.closed = True


class View:
    def __init__(self):
        self.images = 0
        self.closed = False
        self.destroyed = False

    def draw(self, matrix):
        assert matrix and all(len(row) == len(matrix) for row in matrix)
        self.images += 1

    def pump(self):
        pass

    def hide(self):
        pass

    def destroy(self):
        self.destroyed = True


def test_qr_matrix_is_generated_without_printing_or_writing_token(capsys):
    matrix = qr_matrix("tg://login?token=not-a-real-token")
    assert len(matrix) > 20 and len(matrix) == len(matrix[0])
    assert "not-a-real-token" not in capsys.readouterr().out


def test_credentials_are_read_from_clipboard_without_echo_and_bad_value_can_be_retried(capsys):
    values = iter(["not-an-id", "12345", "b" * 32])
    credentials = clipboard_credentials(
        wait_for_enter=lambda _: "",
        read_clipboard=lambda: next(values),
    )
    assert credentials == (12345, "b" * 32)
    output = capsys.readouterr().out
    assert "not-an-id" not in output and "12345" not in output and "b" * 32 not in output


def test_clipboard_credentials_stop_after_three_invalid_attempts():
    with pytest.raises(ValueError):
        clipboard_credentials(wait_for_enter=lambda _: "", read_clipboard=lambda: "invalid")


def test_qr_success_persists_once_and_closes(capsys):
    backend, view = Backend([SimpleNamespace(bot=False)]), View()
    asyncio.run(run_qr(backend, view, read_secret=lambda _: "unused"))
    assert backend.persisted and backend.closed and view.destroyed
    assert backend.client.exports == 1 and view.images == 1
    assert "not-a-real-token" not in capsys.readouterr().out


def test_expired_qr_is_refreshed_and_2fa_is_asked_locally():
    backend = Backend([TimeoutError(), errors.SessionPasswordNeededError(None)])
    view = View()
    asyncio.run(run_qr(backend, view, read_secret=lambda _: "private-test-password"))
    assert backend.client.exports == 2 and backend.persisted and backend.closed


def test_closed_qr_window_never_persists():
    backend, view = Backend([SimpleNamespace(bot=False)]), View()
    view.closed = True
    with pytest.raises(ValueError):
        asyncio.run(run_qr(backend, view, read_secret=lambda _: "unused"))
    assert not backend.persisted and backend.closed and view.destroyed


def test_backend_closes_even_if_window_cleanup_fails():
    class BadView(View):
        def destroy(self):
            raise RuntimeError("window cleanup failed")

    backend = Backend([SimpleNamespace(bot=False)])
    with pytest.raises(RuntimeError):
        asyncio.run(run_qr(backend, BadView(), read_secret=lambda _: "unused"))
    assert backend.closed
