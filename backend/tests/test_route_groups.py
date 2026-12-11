from types import SimpleNamespace
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.settings import Settings
from app.main import create_app
from app.modules.identity.dependencies import principal
from app.modules.identity.schemas import OrganizationInput
from app.modules.identity.service import Principal
from app.modules.leads.queries import fields, visibility

GROUPS = {
    "Authentication": {
        "/auth/login": {"post"},
        "/auth/accept-invite": {"post"},
        "/auth/refresh": {"post"},
        "/auth/logout": {"post"},
        "/auth/password": {"post"},
        "/auth/email-verification/request": {"post"},
        "/auth/email-verification/confirm": {"post"},
        "/auth/password-reset/request": {"post"},
        "/auth/password-reset/confirm": {"post"},
        "/auth/me": {"get"},
        "/auth/profile": {"get", "put"},
    },
    "Organizations": {
        "/organizations/onboard": {"post"},
        "/organizations/me": {"get", "put"},
    },
    "Roles and permissions": {
        "/permissions": {"get"},
        "/roles": {"get", "post"},
        "/roles/{role_id}": {"put"},
    },
    "Members and invitations": {
        "/memberships": {"get"},
        "/memberships/{membership_id}": {"put", "delete"},
        "/memberships/{membership_id}/invitation": {"get"},
        "/invitations": {"post"},
    },
    "Platform administration": {
        "/platform/login": {"post"},
        "/platform/me": {"get"},
        "/platform/logout": {"post"},
        "/platform/organizations": {"get"},
        "/platform/organizations/{organization_id}": {"get", "put"},
        "/platform/organizations/{organization_id}/users": {"get"},
        "/platform/organizations/{organization_id}/users/{membership_id}": {"put"},
        "/platform/organizations/{organization_id}/users/{membership_id}/generate-password": {"post"},
        "/platform/audit": {"get"},
    },
    "Leads": {
        "/leads": {"get", "post"},
        "/leads/export": {"get"},
        "/leads/options": {"get"},
        "/leads/assignees": {"get"},
        "/leads/shareable-users": {"get"},
        "/leads/{lead_id}": {"get", "put"},
        "/leads/{lead_id}/access": {"get"},
        "/leads/{lead_id}/access/{membership_id}": {"put", "delete"},
        "/leads/{lead_id}/assignment": {"put"},
        "/leads/{lead_id}/status-history": {"get"},
        "/leads/{lead_id}/status": {"post"},
        "/leads/{lead_id}/archive": {"post"},
        "/leads/{lead_id}/restore": {"post"},
    },
    "Lead configuration": {
        "/lead-statuses": {"get", "post"},
        "/lead-status-options": {"get"},
        "/lead-statuses/{status_id}": {"put"},
        "/lead-statuses/{status_id}/rules": {"put"},
        "/lead-custom-fields": {"get", "post"},
        "/lead-custom-fields/{field_key}": {"put"},
        "/lead-table-preferences": {"get", "put"},
    },
    "Lead activities": {
        "/leads/{lead_id}/activities": {"get", "post"},
    },
    "Follow-ups": {
        "/follow-ups": {"get"},
        "/leads/{lead_id}/follow-ups": {"get"},
        "/follow-ups/{task_id}/complete": {"post"},
        "/follow-ups/{task_id}/reschedule": {"post"},
        "/follow-ups/{task_id}/cancel": {"post"},
    },
    "Website intake": {
        "/intake/keys": {"get", "post"},
        "/intake/keys/{key_id}": {"delete"},
        "/intake/leads": {"post"},
    },
    "Assignment rules": {
        "/assignment-rules": {"get"},
        "/assignment-rules/teams": {"get"},
        "/assignment-rules/{source}": {"put"},
        "/assignment-rules/{source}/preview": {"get"},
    },
    "Teams": {
        "/teams": {"get", "post"},
        "/teams/{team_id}": {"put"},
    },
    "Dashboard": {"/dashboard": {"get"}},
    "Reports": {"/reports/leads": {"get"}, "/reports/leads/export": {"get"}},
    "Marketplace": {
        "/marketplace/providers": {"get"},
        "/marketplace/accounts": {"get", "post"},
        "/marketplace/accounts/{account_id}": {"put"},
        "/marketplace/accounts/{account_id}/{action}": {"post"},
        "/marketplace/accounts/{account_id}/runs": {"get"},
        "/marketplace/accounts/{account_id}/schedule": {"put"},
        "/marketplace/accounts/{account_id}/backfills": {"get", "post"},
        "/marketplace/accounts/{account_id}/backfills/{backfill_id}/windows": {"get"},
        "/marketplace/accounts/{account_id}/backfills/{backfill_id}/{action}": {"post"},
        "/marketplace/backfills": {"get"},
    },
    "Health": {"/health/live": {"get"}, "/health/ready": {"get"}},
}


@pytest.fixture
def app():
    return create_app(
        Settings(
            database_url="postgresql+psycopg://crm_api@localhost/route_tests",
            auth_database_url=None,
            app_environment="test",
            allowed_origins=["http://localhost:3000"],
        )
    )


def test_all_existing_paths_and_methods_have_exactly_one_group(app):
    paths = app.openapi()["paths"]
    expected_paths = {
        f"/api/v1{path}"
        for paths_in_group in GROUPS.values()
        for path in paths_in_group
    }
    assert paths.keys() == expected_paths
    for group, paths_in_group in GROUPS.items():
        for path, methods in paths_in_group.items():
            assert paths[f"/api/v1{path}"].keys() == methods
            for method in methods:
                assert paths[f"/api/v1{path}"][method]["tags"] == [group]


def test_lead_access_read_routes_are_registered(app):
    paths = app.openapi()["paths"]
    for path in ("/leads/shareable-users", "/leads/{lead_id}/access"):
        assert paths[f"/api/v1{path}"]["get"]["tags"] == ["Leads"]


def test_create_and_logout_status_codes_are_preserved(app):
    paths = app.openapi()["paths"]
    for path in (
        "/organizations/onboard",
        "/roles",
        "/invitations",
        "/leads",
        "/teams",
    ):
        assert "201" in paths[f"/api/v1{path}"]["post"]["responses"]
    assert "204" in paths["/api/v1/auth/logout"]["post"]["responses"]


@pytest.mark.parametrize(
    "path",
    [
        "/auth/me",
        "/organizations/me",
        "/permissions",
        "/roles",
        "/memberships",
        "/leads",
        "/leads/options",
        "/leads/assignees",
        "/leads/00000000-0000-0000-0000-000000000001/status-history",
        "/teams",
        "/dashboard",
        "/marketplace/providers",
        "/marketplace/accounts",
    ],
)
def test_grouped_routes_still_require_authentication(app, path):
    response = TestClient(app).get(f"/api/v1{path}")
    assert response.status_code == 401
    assert response.json()["code"] == "authentication_required"
    assert response.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "path,body",
    [
        ("/organizations/me", {"name": "Test", "timezone": "Asia/Kolkata"}),
        ("/roles", {"name": "Sales"}),
        ("/invitations", {"email": "invite@example.com", "display_name": "Invite"}),
        ("/leads", {"name": "Lead"}),
        (
            "/leads/00000000-0000-0000-0000-000000000001/status",
            {
                "status_id": "00000000-0000-0000-0000-000000000002",
                "note": "Qualified the lead",
                "row_version": 1,
            },
        ),
        ("/teams", {"name": "Team"}),
        ("/marketplace/accounts", {"provider_code": "indiamart", "name": "Account"}),
        ("/auth/logout", None),
    ],
)
def test_grouped_writes_still_require_csrf(app, path, body):
    client = TestClient(app)
    client.cookies.set("crm_session", "test-token")
    method = "put" if path == "/organizations/me" else "post"
    response = client.request(method, f"/api/v1{path}", json=body)
    assert response.status_code == 403
    assert response.json()["code"] == "csrf_required"


def test_disallowed_origin_is_rejected_before_authentication(app):
    client = TestClient(app)
    client.cookies.set("crm_session", "test-token")
    response = client.post(
        "/api/v1/auth/logout",
        headers={
            "Origin": "http://untrusted.example",
            "X-CSRF-Token": "csrf-token",
        },
    )
    assert response.status_code == 403
    assert response.json()["code"] == "origin_not_allowed"


def test_login_keeps_session_cookies_and_throttling(app):
    service = SimpleNamespace(
        throttle=AsyncMock(),
        login=AsyncMock(return_value=("session-token", "csrf-token")),
    )
    app.state.identity_service = service
    client = TestClient(app)
    response = client.post(
        "/api/v1/auth/login",
        json={
            "organization_slug": "test-org",
            "email": "user@example.com",
            "password": "long-test-password",
        },
    )
    assert response.status_code == 200
    assert response.json() == {"status": "authenticated", "csrf_token": "csrf-token"}
    assert client.cookies["crm_session"] == "session-token"
    assert client.cookies["crm_csrf"] == "csrf-token"
    cookies = response.headers.get_list("set-cookie")
    assert "HttpOnly" in cookies[0]
    assert "HttpOnly" not in cookies[1]
    assert all("SameSite=strict" in cookie for cookie in cookies)
    assert service.throttle.await_count == 2
    service.login.assert_awaited_once()


def test_current_identity_uses_the_shared_principal_dependency(app, monkeypatch):
    from app.modules.identity import authentication

    class MemberResult:
        def mappings(self):
            return self

        def one(self):
            return {"landing_page": "/leads", "display_name": "Member"}

    @asynccontextmanager
    async def transaction(*args):
        yield SimpleNamespace(execute=AsyncMock(return_value=MemberResult()))

    monkeypatch.setattr(authentication, "tenant_transaction", transaction)
    app.state.database_engine = object()
    user = Principal(
        uuid4(), uuid4(), uuid4(), uuid4(), False, frozenset({"leads.view"}), "own"
    )
    app.dependency_overrides[principal] = lambda: user
    response = TestClient(app).get("/api/v1/auth/me")
    assert response.status_code == 200
    assert response.json()["membership_id"] == str(user.member_id)
    assert response.json()["permissions"] == ["leads.view"]
    assert response.json()["data_scope"] == "own"
    assert response.json()["landing_page"] == "/leads"


@pytest.mark.parametrize(
    "path,module", [("/leads/assignees", "routes"), ("/teams", "teams")]
)
def test_lead_assignment_search_is_bounded_and_parameterized(
    app, monkeypatch, path, module
):
    from importlib import import_module

    endpoint = import_module(f"app.modules.leads.{module}")
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))
    connection = SimpleNamespace(
        execute=AsyncMock(return_value=result), scalar=AsyncMock(return_value=0)
    )
    user = Principal(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        False,
        frozenset({"leads.view", "leads.assign"}),
        "own",
    )

    @asynccontextmanager
    async def transaction(*args):
        yield connection, user

    monkeypatch.setattr(endpoint, "access", transaction)
    app.dependency_overrides[principal] = lambda: user
    client = TestClient(app)
    response = client.get(f"/api/v1{path}", params={"q": "  O'Brien%  ", "limit": 25})
    assert response.status_code == 200
    statement, parameters = connection.execute.await_args.args
    assert "strpos(lower(" in str(statement)
    assert "O'Brien" not in str(statement)
    assert parameters["q"] == "O'Brien%"
    assert parameters["org"] == user.org_id
    assert parameters["limit"] == 26
    assert client.get(f"/api/v1{path}", params={"q": "x" * 201}).status_code == 422
    assert client.get(f"/api/v1{path}", params={"limit": 101}).status_code == 422


def test_shared_lead_queries_preserve_scope_and_pii_redaction():
    user = Principal(
        uuid4(), uuid4(), uuid4(), uuid4(), False, frozenset({"leads.view"}), "own"
    )
    assert "l.assigned_membership_id=:member" in visibility(user)
    assert "crm.lead_access_grants" in visibility(user)
    assert "assigned_membership_id IS NULL" not in visibility(user)
    assert "NULL::text AS phone" in fields(user)
    assert "true AS pii_redacted" in fields(user)
    team_user = Principal(
        user.org_id,
        user.member_id,
        user.session_id,
        user.user_id,
        False,
        user.permissions,
        "team",
    )
    assert "crm.team_memberships" in visibility(team_user)
    assert "crm.lead_access_grants" in visibility(team_user)
    assert "assigned_membership_id IS NULL" not in visibility(team_user)
    owner = Principal(
        user.org_id,
        user.member_id,
        user.session_id,
        user.user_id,
        True,
        frozenset({"leads.pii.view"}),
        "all",
    )
    assert visibility(owner) == "TRUE"
    assert "l.phone,l.email" in fields(owner)
    assert "false AS pii_redacted" in fields(owner)


@pytest.mark.parametrize("permissions,allowed", [
    ({"leads.view", "leads.share", "users.manage"}, True),
    ({"leads.view", "leads.share"}, False),
    ({"leads.view", "users.manage"}, False),
    ({"leads.share", "users.manage"}, False),
])
def test_lead_sharing_requires_lead_and_user_administration(permissions, allowed):
    from app.modules.identity.service import AccessError
    from app.modules.leads.routes import require_share_manager

    user = Principal(uuid4(), uuid4(), uuid4(), uuid4(), False, frozenset(permissions), "own")
    if allowed:
        require_share_manager(user)
    else:
        with pytest.raises(AccessError) as error:
            require_share_manager(user)
        assert error.value.status == 403


@pytest.mark.asyncio
async def test_deactivation_disables_member_and_revokes_sessions(monkeypatch):
    from app.modules.identity import access as identity_access
    from app.modules.identity.schemas import MembershipUpdate

    owner = Principal(uuid4(), uuid4(), uuid4(), uuid4(), True, frozenset({"users.manage"}), "all")
    target = uuid4()
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: {"is_owner": False, "status": "active", "has_session": True}))
    connection = SimpleNamespace(execute=AsyncMock(return_value=result))

    @asynccontextmanager
    async def transaction(*args):
        yield connection

    monkeypatch.setattr(identity_access, "tenant_transaction", transaction)
    monkeypatch.setattr(identity_access, "authorize_mutation", AsyncMock(return_value=owner))
    monkeypatch.setattr(identity_access, "bump_access", AsyncMock())
    monkeypatch.setattr(identity_access, "audit", AsyncMock())
    await identity_access.update_membership(object(), owner, target, MembershipUpdate(status="disabled"), deactivate_only=True)
    statements = [str(call.args[0]) for call in connection.execute.await_args_list]
    assert any("SET status=:status" in statement for statement in statements)
    assert any(call.args[1].get("status") == "disabled" for call in connection.execute.await_args_list if len(call.args) > 1)
    assert any("UPDATE crm.auth_sessions SET revoked_at=now()" in statement for statement in statements)
    identity_access.audit.assert_awaited_once()


@pytest.mark.asyncio
async def test_deletion_retains_membership_and_revokes_sessions(monkeypatch):
    from app.modules.identity import access as identity_access
    from app.modules.identity.schemas import MembershipUpdate

    owner = Principal(uuid4(), uuid4(), uuid4(), uuid4(), True, frozenset({"users.manage"}), "all")
    target = uuid4()
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: {"is_owner": False, "status": "active", "has_session": True}))
    connection = SimpleNamespace(execute=AsyncMock(return_value=result))

    @asynccontextmanager
    async def transaction(*args):
        yield connection

    monkeypatch.setattr(identity_access, "tenant_transaction", transaction)
    monkeypatch.setattr(identity_access, "authorize_mutation", AsyncMock(return_value=owner))
    monkeypatch.setattr(identity_access, "bump_access", AsyncMock())
    monkeypatch.setattr(identity_access, "audit", AsyncMock())
    await identity_access.update_membership(object(), owner, target, MembershipUpdate(status="disabled"), delete_only=True)
    statements = [str(call.args[0]) for call in connection.execute.await_args_list]
    assert any("UPDATE crm.organization_memberships SET status=:status" in statement for statement in statements)
    assert any(call.args[1].get("status") == "deleted" for call in connection.execute.await_args_list if len(call.args) > 1)
    assert any("UPDATE crm.auth_sessions SET revoked_at=now()" in statement for statement in statements)
    assert not any("DELETE FROM crm.organization_memberships" in statement for statement in statements)
    assert identity_access.audit.await_args.args[3] == "membership.deleted"


@pytest.mark.asyncio
async def test_deleted_membership_cannot_be_reactivated(monkeypatch):
    from app.modules.identity import access as identity_access
    from app.modules.identity.schemas import MembershipUpdate
    from app.modules.identity.service import AccessError

    owner = Principal(uuid4(), uuid4(), uuid4(), uuid4(), True, frozenset({"users.manage"}), "all")
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: {"is_owner": False, "status": "deleted", "has_session": True}))
    connection = SimpleNamespace(execute=AsyncMock(return_value=result))

    @asynccontextmanager
    async def transaction(*args):
        yield connection

    monkeypatch.setattr(identity_access, "tenant_transaction", transaction)
    monkeypatch.setattr(identity_access, "authorize_mutation", AsyncMock(return_value=owner))
    with pytest.raises(AccessError) as error:
        await identity_access.update_membership(object(), owner, uuid4(), MembershipUpdate(status="active"))
    assert error.value.code == "membership_deleted"


@pytest.mark.asyncio
@pytest.mark.parametrize("self_target,expected", [(True, "cannot_deactivate_self"), (False, "last_owner_required")])
async def test_deactivation_protects_active_owner(monkeypatch, self_target, expected):
    from app.modules.identity import access as identity_access
    from app.modules.identity.schemas import MembershipUpdate
    from app.modules.identity.service import AccessError

    owner = Principal(uuid4(), uuid4(), uuid4(), uuid4(), True, frozenset({"users.manage"}), "all")
    target = owner.member_id if self_target else uuid4()
    result = SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: {"is_owner": True, "status": "active", "has_session": True}))
    connection = SimpleNamespace(execute=AsyncMock(return_value=result), scalar=AsyncMock(return_value=1))

    @asynccontextmanager
    async def transaction(*args):
        yield connection

    monkeypatch.setattr(identity_access, "tenant_transaction", transaction)
    monkeypatch.setattr(identity_access, "authorize_mutation", AsyncMock(return_value=owner))
    with pytest.raises(AccessError) as error:
        await identity_access.update_membership(object(), owner, target, MembershipUpdate(status="disabled"), deactivate_only=True)
    assert error.value.code == expected
    assert not any("UPDATE crm.organization_memberships" in str(call.args[0]) for call in connection.execute.await_args_list)


def test_organization_schema_remains_strict():
    from pydantic import ValidationError

    assert (
        OrganizationInput(name="Test", timezone="Asia/Kolkata").timezone
        == "Asia/Kolkata"
    )
    with pytest.raises(ValidationError):
        OrganizationInput(name="Test", timezone="invalid/timezone")
    with pytest.raises(ValidationError):
        OrganizationInput.model_validate(
            {"name": "Test", "timezone": "Asia/Kolkata", "unexpected": True}
        )
