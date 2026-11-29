import asyncio
import os
import smtplib
import sys
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import pytest
import psycopg
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.settings import Settings
from app.main import create_app
from app.modules.identity.email_delivery import EmailDeliveryError, send_code


@pytest.mark.parametrize("port", [587, 465])
def test_sends_code_over_encrypted_smtp(monkeypatch, port):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout, *, context=None):
            calls.append(("connect", host, port, timeout))
            assert (context is not None) == (port == 465)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, *, context):
            calls.append(("starttls", context))

        def login(self, username, password):
            calls.append(("login", username, password))

        def send_message(self, message):
            calls.append(("message", message))

    def unexpected_transport(*args, **kwargs):
        pytest.fail("Used the wrong SMTP transport")

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP if port == 587 else unexpected_transport)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP if port == 465 else unexpected_transport)
    settings = SimpleNamespace(
        smtp_host="smtp.example.com",
        smtp_port=port,
        smtp_from="crm@example.com",
        smtp_username="user",
        smtp_password=SecretStr("secret"),
    )
    asyncio.run(send_code(settings, "recipient@example.com", "123456", "verify"))
    expected = ["connect", "starttls", "login", "message"] if port == 587 else ["connect", "login", "message"]
    assert [call[0] for call in calls] == expected
    assert calls[-1][1]["To"] == "recipient@example.com"
    assert "123456" in calls[-1][1].get_body(preferencelist=("plain",)).get_content()
    assert "123456" in calls[-1][1].get_body(preferencelist=("html",)).get_content()


def test_missing_smtp_configuration_fails_closed():
    settings = SimpleNamespace(smtp_host=None, smtp_from=None)
    with pytest.raises(EmailDeliveryError):
        asyncio.run(send_code(settings, "recipient@example.com", "123456", "verify"))


def test_smtp_failure_diagnostics_do_not_expose_server_response(monkeypatch, caplog):
    def reject(*args, **kwargs):
        raise smtplib.SMTPAuthenticationError(535, b"private-server-response")

    monkeypatch.setattr(smtplib, "SMTP", reject)
    settings = SimpleNamespace(
        smtp_host="smtp.example.com", smtp_port=587, smtp_from="crm@example.com"
    )
    with pytest.raises(EmailDeliveryError):
        asyncio.run(send_code(settings, "recipient@example.com", "123456", "verify"))
    assert "SMTPAuthenticationError" in caplog.text
    assert "535" in caplog.text
    assert "private-server-response" not in caplog.text
    assert "123456" not in caplog.text


def test_email_verification_and_password_reset(monkeypatch):
    runtime = os.environ.get("TEST_RUNTIME_DATABASE_URL")
    identity = os.environ.get("TEST_AUTH_DATABASE_URL")
    if not runtime or not identity:
        pytest.skip("Requires the disposable PostgreSQL test runner")
    sent = []

    async def capture(settings, recipient, code, purpose):
        sent.append((recipient, code, purpose))

    monkeypatch.setattr("app.modules.identity.email_codes.send_code", capture)
    app = create_app(
        Settings(
            database_url=runtime,
            auth_database_url=identity,
            app_environment="test",
            smtp_host="smtp.example.com",
            smtp_from="crm@example.com",
        )
    )
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(app, backend_options=options) as client:
        slug = f"email-{uuid4()}"
        email = f"{uuid4()}@example.com"
        password = "initial-password-123"
        body = {
            "organization_slug": slug,
            "organization_name": "Test",
            "full_name": "Owner",
            "email": email,
            "password": password,
        }
        assert (
            client.post("/api/v1/organizations/onboard", json=body).status_code == 201
        )
        client.headers["X-CSRF-Token"] = client.cookies["crm_csrf"]
        current = client.get("/api/v1/auth/me").json()
        assert current["email_verification_required"] is True
        assert client.get("/api/v1/organizations/me").status_code == 403
        verification_key = str(uuid4())
        async def fail_delivery(settings, recipient, code, purpose):
            raise EmailDeliveryError("unavailable")
        with monkeypatch.context() as patch:
            patch.setattr("app.modules.identity.email_codes.send_code", fail_delivery)
            assert client.post("/api/v1/auth/email-verification/request", headers={"Idempotency-Key": verification_key}).status_code == 503
        assert client.post("/api/v1/auth/email-verification/request", headers={"Idempotency-Key": verification_key}).status_code == 204
        code = sent[-1][1]
        assert client.post("/api/v1/auth/email-verification/request").status_code == 204
        assert len(sent) == 1
        with psycopg.connect(
            identity.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.email_codes SET expires_at=now()-interval '1 second' WHERE user_id=%s AND purpose='verify'",
                (current["user_id"],),
            )
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )
            assert client.post("/api/v1/auth/email-verification/request", headers={"Idempotency-Key": verification_key}).status_code == 204
            assert len(sent) == 1
        assert (
            client.post(
                "/api/v1/auth/email-verification/confirm", json={"code": code}
            ).status_code
            == 400
        )
        assert client.post("/api/v1/auth/email-verification/request").status_code == 204
        assert len(sent) == 2
        code = sent[-1][1]
        assert (
            client.post(
                "/api/v1/auth/email-verification/confirm", json={"code": "x12345"}
            ).status_code
            == 422
        )
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            assert (
                client.post(
                    "/api/v1/auth/email-verification/confirm", json={"code": wrong}
                ).status_code
                == 400
            )
        assert (
            client.post(
                "/api/v1/auth/email-verification/confirm", json={"code": code}
            ).status_code
            == 400
        )
        with psycopg.connect(identity.replace("postgresql+psycopg://", "postgresql://")) as connection:
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )
        assert client.post("/api/v1/auth/email-verification/request").status_code == 204
        assert sent[-1][1] == code
        assert client.post("/api/v1/auth/email-verification/confirm", json={"code": code}).status_code == 400
        with psycopg.connect(
            identity.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )
            connection.execute(
                "UPDATE crm.email_codes SET expires_at=now()-interval '1 second' WHERE user_id=%s AND purpose='verify'",
                (current["user_id"],),
            )
        assert client.post("/api/v1/auth/email-verification/request").status_code == 204
        assert (
            client.post(
                "/api/v1/auth/email-verification/confirm", json={"code": sent[-1][1]}
            ).status_code
            == 204
        )
        assert client.get("/api/v1/organizations/me").status_code == 200
        reset = {"organization_slug": slug, "email": email}
        reset_key = str(uuid4())
        before_reset = len(sent)
        assert (
            client.post("/api/v1/auth/password-reset/request", json=reset, headers={"Idempotency-Key": reset_key}).status_code
            == 202
        )
        assert len(sent) == before_reset + 1
        original_reset_code = sent[-1][1]
        with psycopg.connect(identity.replace("postgresql+psycopg://", "postgresql://")) as connection:
            original_expiry = connection.execute(
                "SELECT expires_at FROM crm.email_codes WHERE user_id=%s AND purpose='reset'",
                (current["user_id"],),
            ).fetchone()[0]
        assert client.post("/api/v1/auth/password-reset/request", json=reset, headers={"Idempotency-Key": str(uuid4())}).status_code == 202
        assert len(sent) == before_reset + 1
        with psycopg.connect(identity.replace("postgresql+psycopg://", "postgresql://")) as connection:
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )
        assert client.post("/api/v1/auth/password-reset/request", json=reset, headers={"Idempotency-Key": reset_key}).status_code == 202
        assert len(sent) == before_reset + 1
        assert client.post("/api/v1/auth/password-reset/request", json=reset, headers={"Idempotency-Key": str(uuid4())}).status_code == 202
        assert len(sent) == before_reset + 2
        assert sent[-1][1] == original_reset_code
        with psycopg.connect(identity.replace("postgresql+psycopg://", "postgresql://")) as connection:
            assert connection.execute(
                "SELECT expires_at FROM crm.email_codes WHERE user_id=%s AND purpose='reset'",
                (current["user_id"],),
            ).fetchone()[0] == original_expiry
        with psycopg.connect(identity.replace("postgresql+psycopg://", "postgresql://")) as connection:
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )
        def concurrent_reset(_):
            return client.post("/api/v1/auth/password-reset/request", json=reset, headers={"Idempotency-Key": str(uuid4())}).status_code
        with ThreadPoolExecutor(max_workers=4) as executor:
            assert list(executor.map(concurrent_reset, range(4))) == [202] * 4
        assert len(sent) == before_reset + 3
        code = sent[-1][1]
        assert (
            client.post(
                "/api/v1/auth/password-reset/confirm",
                json={
                    **reset,
                    "code": code,
                    "new_password": "replacement-password-123",
                },
            ).status_code
            == 204
        )
        assert client.get("/api/v1/auth/me").status_code == 401
        assert (
            client.post(
                "/api/v1/auth/password-reset/confirm",
                json={
                    **reset,
                    "code": code,
                    "new_password": "replacement-password-123",
                },
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/v1/auth/login", json={**reset, "password": password}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/v1/auth/login",
                json={**reset, "password": "replacement-password-123"},
            ).status_code
            == 200
        )
        client.headers["X-CSRF-Token"] = client.cookies["crm_csrf"]
        invited_email = f"{uuid4()}@example.com"
        invitation = client.post(
            "/api/v1/invitations",
            json={"email": invited_email, "display_name": "Invited user"},
        )
        assert invitation.status_code == 201, invitation.text
        unknown = {"organization_slug": slug, "email": f"{uuid4()}@example.com"}
        before = len(sent)
        assert (
            client.post("/api/v1/auth/password-reset/request", json=unknown).status_code
            == 202
        )
        assert len(sent) == before
        client.cookies.clear()
        accepted = client.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invitation.json()["invitation_token"],
                "password": "invited-password-123",
            },
        )
        assert accepted.status_code == 200, accepted.text
        client.headers["X-CSRF-Token"] = client.cookies["crm_csrf"]
        assert (
            client.get("/api/v1/auth/me").json()["email_verification_required"] is True
        )
        assert client.get("/api/v1/organizations/me").status_code == 403
        assert client.post("/api/v1/auth/email-verification/request").status_code == 204
        assert sent[-1][0] == invited_email
        assert (
            client.post(
                "/api/v1/auth/email-verification/confirm", json={"code": sent[-1][1]}
            ).status_code
            == 204
        )
        assert client.get("/api/v1/organizations/me").status_code == 200
