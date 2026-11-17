import asyncio
import json

from craft_hunter.local_login import failure_status, run_interactive
from craft_hunter.remote_auth import LoginError


class FakeBackend:
    cleanup_uncertain = False

    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


class FakeFlow:
    def __init__(self):
        self.stage = "credentials"
        self.closed = False
        self.backend = FakeBackend()
        self.calls = []

    async def step(self, action, data):
        self.calls.append((action, data))
        if action == "credentials":
            self.stage = "code"
        elif action == "code" and data["code"] == "invalid":
            raise LoginError("factor_not_accepted")
        elif action == "code":
            self.stage = "password"
        else:
            self.stage = "complete"


def test_interactive_flow_retries_bad_code_without_resending_and_closes(capsys):
    flow = FakeFlow()
    secrets = iter(["12345", "a" * 32, "invalid", "12345", "2fa-secret"])
    stages = []
    result = asyncio.run(
        run_interactive(
            flow,
            read_line=lambda _: "+12345678901",
            read_secret=lambda _: next(secrets),
            report=stages.append,
        )
    )
    assert result is True and flow.backend.closed
    assert [action for action, _ in flow.calls] == ["credentials", "code", "code", "password"]
    assert stages == ["credentials", "code", "code", "password", "complete"]
    visible = capsys.readouterr().out + json.dumps(stages)
    assert "2fa-secret" not in visible and "a" * 32 not in visible and "12345" not in visible


def test_backend_is_closed_after_interrupted_input():
    flow = FakeFlow()

    def stop(_):
        raise KeyboardInterrupt

    try:
        asyncio.run(run_interactive(flow, read_line=stop, read_secret=stop, report=lambda _: None))
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("interruption must propagate")
    assert flow.backend.closed


def test_uncertain_cleanup_does_not_claim_success():
    flow = FakeFlow()
    flow.backend.cleanup_uncertain = True
    secrets = iter(["12345", "a" * 32, "12345", "2fa-secret"])
    try:
        asyncio.run(
            run_interactive(
                flow,
                read_line=lambda _: "+12345678901",
                read_secret=lambda _: next(secrets),
                report=lambda _: None,
            )
        )
    except LoginError:
        pass
    else:
        raise AssertionError("uncertain cleanup must not be reported as success")


def test_failure_status_reports_known_category_without_leaking_exception_text():
    flow = FakeFlow()
    failure = failure_status(flow, "credentials", LoginError("invalid_credentials_format"))
    assert failure["stage"] == "failed"
    assert failure["step"] == "credentials"
    assert failure["reason"] == "invalid_credentials_format"
    unknown = failure_status(flow, "code", LoginError("secret-like-untrusted-value"))
    assert "secret-like-untrusted-value" not in json.dumps(unknown)
    flow.backend.cleanup_uncertain = True
    assert failure_status(flow, "code", OSError())["stage"] == "cleanup_uncertain"
