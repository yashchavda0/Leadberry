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

    monkeypatch.setattr(
        smtplib, "SMTP", FakeSMTP if port == 587 else unexpected_transport
    )
    monkeypatch.setattr(
        smtplib, "SMTP_SSL", FakeSMTP if port == 465 else unexpected_transport
    )
    settings = SimpleNamespace(
        smtp_host="smtp.example.com",
        smtp_port=port,
        smtp_from="crm@example.com",
        smtp_username="user",
        smtp_password=SecretStr("secret"),
    )
    asyncio.run(send_code(settings, "recipient@example.com", "123456", "verify"))
    expected = (
        ["connect", "starttls", "login", "message"]
        if port == 587
        else ["connect", "login", "message"]
    )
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
            assert (
                client.post(
                    "/api/v1/auth/email-verification/request",
                    headers={"Idempotency-Key": verification_key},
                ).status_code
                == 503
            )
        assert (
            client.post(
                "/api/v1/auth/email-verification/request",
                headers={"Idempotency-Key": verification_key},
            ).status_code
            == 204
        )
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
            assert (
                client.post(
                    "/api/v1/auth/email-verification/request",
                    headers={"Idempotency-Key": verification_key},
                ).status_code
                == 204
            )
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
        with psycopg.connect(
            identity.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )
        assert client.post("/api/v1/auth/email-verification/request").status_code == 204
        assert sent[-1][1] == code
        assert (
            client.post(
                "/api/v1/auth/email-verification/confirm", json={"code": code}
            ).status_code
            == 400
        )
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
            client.post(
                "/api/v1/auth/password-reset/request",
                json=reset,
                headers={"Idempotency-Key": reset_key},
            ).status_code
            == 202
        )
        assert len(sent) == before_reset + 1
        original_reset_code = sent[-1][1]
        with psycopg.connect(
            identity.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            original_expiry = connection.execute(
                "SELECT expires_at FROM crm.email_codes WHERE user_id=%s AND purpose='reset'",
                (current["user_id"],),
            ).fetchone()[0]
        assert (
            client.post(
                "/api/v1/auth/password-reset/request",
                json=reset,
                headers={"Idempotency-Key": str(uuid4())},
            ).status_code
            == 202
        )
        assert len(sent) == before_reset + 1
        with psycopg.connect(
            identity.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )
        assert (
            client.post(
                "/api/v1/auth/password-reset/request",
                json=reset,
                headers={"Idempotency-Key": reset_key},
            ).status_code
            == 202
        )
        assert len(sent) == before_reset + 1
        assert (
            client.post(
                "/api/v1/auth/password-reset/request",
                json=reset,
                headers={"Idempotency-Key": str(uuid4())},
            ).status_code
            == 202
        )
        assert len(sent) == before_reset + 2
        assert sent[-1][1] == original_reset_code
        with psycopg.connect(
            identity.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            assert (
                connection.execute(
                    "SELECT expires_at FROM crm.email_codes WHERE user_id=%s AND purpose='reset'",
                    (current["user_id"],),
                ).fetchone()[0]
                == original_expiry
            )
        with psycopg.connect(
            identity.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.auth_rate_limits SET window_end=now()-interval '1 second' WHERE window_end<now()+interval '60 seconds'"
            )

        def concurrent_reset(_):
            return client.post(
                "/api/v1/auth/password-reset/request",
                json=reset,
                headers={"Idempotency-Key": str(uuid4())},
            ).status_code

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


def test_session_idle_warning_heartbeat_owner_report_and_expiry():
    runtime = os.environ.get("TEST_RUNTIME_DATABASE_URL")
    identity = os.environ.get("TEST_AUTH_DATABASE_URL")
    admin = os.environ.get("TEST_DATABASE_URL")
    if not runtime or not identity or not admin:
        pytest.skip("Requires the disposable PostgreSQL test runner")
    app = create_app(
        Settings(
            database_url=runtime,
            auth_database_url=identity,
            app_environment="test",
            idle_warning_seconds=600,
            idle_timeout_seconds=900,
        )
    )
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(app, backend_options=options) as client:
        onboard = client.post(
            "/api/v1/organizations/onboard",
            json={
                "organization_slug": f"session-{uuid4()}",
                "organization_name": "Session tracking",
                "full_name": "Owner",
                "email": f"{uuid4()}@example.com",
                "password": "session-password-123",
            },
        )
        assert onboard.status_code == 201, onboard.text
        client.headers["X-CSRF-Token"] = client.cookies["crm_csrf"]
        current = client.get("/api/v1/auth/me").json()
        assert current["session_warning_at"] < current["session_expires_at"]
        with psycopg.connect(
            admin.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.auth_sessions SET last_activity_at=now()-interval '61 seconds' WHERE membership_id=%s",
                (current["membership_id"],),
            )
        heartbeat = client.post(
            "/api/v1/auth/session/activity", json={"heartbeat_id": str(uuid4())}
        )
        assert heartbeat.status_code == 200, heartbeat.text
        with psycopg.connect(
            admin.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            activity = connection.execute(
                "SELECT active_seconds,ended_at,end_reason FROM crm.auth_sessions WHERE membership_id=%s",
                (current["membership_id"],),
            ).fetchone()
            connection.execute(
                "UPDATE crm.app_users SET email_verified_at=now() WHERE id=%s",
                (current["user_id"],),
            )
        assert activity[0] >= 60 and activity[1:] == (None, None)
        invitation = client.post(
            "/api/v1/invitations",
            json={"email": f"{uuid4()}@example.com", "display_name": "Employee"},
        )
        assert invitation.status_code == 201, invitation.text
        with TestClient(app, backend_options=options) as employee:
            accepted = employee.post(
                "/api/v1/auth/accept-invite",
                json={
                    "invitation_token": invitation.json()["invitation_token"],
                    "password": "employee-password-123",
                },
            )
            assert accepted.status_code == 200, accepted.text
            employee.headers["X-CSRF-Token"] = employee.cookies["crm_csrf"]
            employee_id = employee.get("/api/v1/auth/me").json()["membership_id"]
            with psycopg.connect(
                admin.replace("postgresql+psycopg://", "postgresql://")
            ) as connection:
                connection.execute(
                    "UPDATE crm.auth_sessions SET last_activity_at=now()-interval '31 seconds' WHERE membership_id=%s",
                    (employee_id,),
                )
            assert employee.post(
                "/api/v1/auth/session/activity",
                json={"heartbeat_id": str(uuid4())},
            ).status_code == 200
            report = client.get("/api/v1/memberships/session-activity")
            assert report.status_code == 200, report.text
            summary = report.json()["data"]
            assert len(summary) == 1
            assert summary[0]["membership_id"] == employee_id
            assert summary[0]["display_name"] == "Employee"
            assert summary[0]["session_count"] == 1
            assert summary[0]["active_sessions"] == 1
            assert summary[0]["active_seconds"] >= 31
            filtered = client.get(
                "/api/v1/memberships/session-activity",
                params={"membership_id": employee_id, "status": "active"},
            ).json()["data"]
            assert len(filtered) == 1
            assert filtered[0]["membership_id"] == employee_id
            assert filtered[0]["session_count"] == summary[0]["session_count"]
            assert filtered[0]["active_sessions"] == summary[0]["active_sessions"]
            assert (
                client.get(
                    "/api/v1/memberships/session-activity", params={"status": "offline"}
                ).json()["data"]
                == []
            )
        with psycopg.connect(
            admin.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.auth_sessions SET last_activity_at=now()-interval '16 minutes' WHERE membership_id=%s",
                (current["membership_id"],),
            )
        expired = client.get("/api/v1/auth/me")
        assert expired.status_code == 401
        assert expired.json()["code"] == "idle_session_expired"
        assert client.post("/api/v1/auth/refresh").status_code == 401
        with psycopg.connect(
            admin.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            ended = connection.execute(
                "SELECT ended_at IS NOT NULL,end_reason FROM crm.auth_sessions WHERE membership_id=%s",
                (current["membership_id"],),
            ).fetchone()
        assert ended == (True, "idle_timeout")
