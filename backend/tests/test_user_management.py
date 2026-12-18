import asyncio
import itertools
import os
import sys
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.core.settings import Settings
from app.main import create_app

OWNER_ADDRESSES = itertools.count(1)


@pytest.fixture
def owner():
    runtime = os.environ.get("TEST_RUNTIME_DATABASE_URL")
    identity = os.environ.get("TEST_AUTH_DATABASE_URL")
    if not runtime or not identity:
        pytest.skip("Requires the disposable PostgreSQL test runner")
    app = create_app(
        Settings(
            database_url=runtime, auth_database_url=identity, app_environment="test"
        )
    )
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        app,
        backend_options=options,
        client=(f"198.18.0.{next(OWNER_ADDRESSES)}", 50000),
    ) as client:
        response = client.post(
            "/api/v1/organizations/onboard",
            json={
                "organization_slug": f"management-{uuid4()}",
                "organization_name": "Management test",
                "full_name": "Owner",
                "email": f"{uuid4()}@example.com",
                "password": f"test-password-{uuid4()}",
            },
        )
        assert response.status_code == 201, response.text
        client.headers["X-CSRF-Token"] = client.cookies["crm_csrf"]
        yield client


def create_role(client, name, parent=None, permissions=None):
    response = client.post(
        "/api/v1/roles",
        json={
            "name": name,
            "reports_to_role_id": parent,
            "permissions": permissions or [],
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_initial_lead_enquiry_snapshot_and_tenant_isolation(owner):
    from sqlalchemy import text

    identity = owner.get("/api/v1/auth/me").json()

    async def verify_owner_email():
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": identity["user_id"]},
            )

    owner.portal.call(verify_owner_email)
    created = owner.post(
        "/api/v1/leads",
        json={
            "name": "Buyer",
            "email": "buyer@example.com",
            "product": "First product",
            "enquiry": "First requirement",
        },
    )
    assert created.status_code == 201, created.text
    lead = created.json()

    async def snapshots(org):
        async with owner.app.state.database_engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.org_id', :org, true)"), {"org": str(org)}
            )
            return (
                (
                    await connection.execute(
                        text(
                            "SELECT product,enquiry,source_provider,reviewed_at,answers,form_revision FROM crm.lead_enquiries WHERE lead_id=:lead ORDER BY created_at,id"
                        ),
                        {"lead": lead["id"]},
                    )
                )
                .mappings()
                .all()
            )

    rows = owner.portal.call(snapshots, identity["organization_id"])
    assert len(rows) == 1
    assert rows[0]["product"] == "First product"
    assert rows[0]["enquiry"] == "First requirement"
    assert rows[0]["source_provider"] == "manual"
    assert rows[0]["reviewed_at"] is not None
    assert rows[0]["answers"]["name"] == "Buyer"
    assert rows[0]["answers"]["custom_fields"] == {}
    returning = owner.post(
        "/api/v1/leads",
        json={
            "name": "Returning buyer",
            "email": "buyer@example.com",
            "product": "Next product",
        },
    )
    assert returning.status_code == 201, returning.text
    assert returning.json()["returning"] is True
    rows = owner.portal.call(snapshots, identity["organization_id"])
    assert len(rows) == 2
    assert rows[1]["answers"]["name"] == "Returning buyer"
    assert rows[1]["answers"]["product"] == "Next product"
    form = owner.get("/api/v1/lead-form").json()
    office = owner.post(
        f"/api/v1/leads/{lead['id']}/enquiries",
        headers={"X-Lead-Form-Revision": str(form["revision"])},
        json={
            "name": "Office visitor",
            "email": "different@example.com",
            "product": "Office product",
        },
    )
    assert office.status_code == 201, office.text
    rows = owner.portal.call(snapshots, identity["organization_id"])
    assert len(rows) == 3
    assert rows[-1]["answers"]["name"] == "Office visitor"
    assert rows[-1]["source_provider"] == "office_visit"
    stale = owner.post(
        f"/api/v1/leads/{lead['id']}/enquiries",
        headers={"X-Lead-Form-Revision": str(form["revision"] + 1)},
        json={"name": "Office visitor"},
    )
    assert stale.status_code == 409
    assert owner.get(f"/api/v1/leads/{lead['id']}").json()["name"] == "Buyer"
    assert owner.portal.call(snapshots, uuid4()) == []


def test_configured_enquiry_fields_keep_historical_answers(owner):
    from sqlalchemy import text
    from app.modules.leads.form_schema import FormField

    identity = owner.get("/api/v1/auth/me").json()

    async def verify_owner():
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": identity["user_id"]},
            )

    owner.portal.call(verify_owner)
    draft = owner.get("/api/v1/lead-form/draft").json()
    definition = draft["definition"]
    definition["fields"].append(
        FormField(
            source="custom", key="budget", label="Budget", field_type="text"
        ).model_dump(mode="json")
    )
    definition["sections"][0]["fields"].append("custom:budget")
    saved = owner.put(
        "/api/v1/lead-form/draft",
        json={"version": draft["version"], "definition": definition},
    )
    assert saved.status_code == 200, saved.text
    published = owner.post(
        "/api/v1/lead-form/publish",
        json={"version": saved.json()["version"], "option_mappings": {}, "retire": []},
    )
    assert published.status_code == 200, published.text
    settings = owner.put(
        "/api/v1/lead-form/enquiry-fields", json={"fields": ["budget"]}
    )
    assert settings.status_code == 200, settings.text
    assert owner.get("/api/v1/lead-form/enquiry-fields").json()["selected"] == [
        "budget"
    ]
    assert (
        owner.put(
            "/api/v1/lead-form/enquiry-fields", json={"fields": ["unknown"]}
        ).status_code
        == 422
    )
    headers = {"X-Lead-Form-Revision": str(published.json()["revision"])}
    first = owner.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "name": "Buyer",
            "email": "buyer@example.com",
            "custom_fields": {"budget": "100"},
        },
    )
    assert first.status_code == 201, first.text
    lead_id = first.json()["id"]
    visit = owner.post(
        f"/api/v1/leads/{lead_id}/enquiries",
        headers=headers,
        json={"name": "Buyer", "custom_fields": {"budget": "200"}},
    )
    assert visit.status_code == 201, visit.text
    history = owner.get(f"/api/v1/leads/{lead_id}/enquiries")
    assert history.status_code == 200, history.text
    entries = history.json()["data"]
    assert [entry["custom_fields"][0]["value"] for entry in entries] == ["200", "100"]
    assert all(entry["custom_fields"][0]["label"] == "Budget" for entry in entries)
    assert all("answers" not in entry for entry in entries)
    assert (
        owner.get(f"/api/v1/leads/{lead_id}").json()["custom_fields"]["budget"] == "100"
    )
    intake_key = owner.post("/api/v1/intake/keys", json={"name": "Website"})
    assert intake_key.status_code == 201, intake_key.text
    intake_headers = {
        **headers,
        "Authorization": f"Bearer {intake_key.json()['token']}",
        "Idempotency-Key": "budget-enquiry",
    }
    intake_body = {
        "name": "Buyer",
        "email": "buyer@example.com",
        "custom_fields": {"budget": "300"},
    }
    intake = owner.post(
        "/api/v1/intake/leads", headers=intake_headers, json=intake_body
    )
    assert intake.status_code == 201, intake.text
    assert intake.json()["returning"] is True
    assert (
        owner.post(
            "/api/v1/intake/leads", headers=intake_headers, json=intake_body
        ).status_code
        == 200
    )
    entries = owner.get(f"/api/v1/leads/{lead_id}/enquiries").json()["data"]
    assert [entry["custom_fields"][0]["value"] for entry in entries] == [
        "300",
        "200",
        "100",
    ]

    changed = owner.get("/api/v1/lead-form/draft").json()
    next(
        field for field in changed["definition"]["fields"] if field["key"] == "budget"
    )["label"] = "New budget label"
    changed = owner.put(
        "/api/v1/lead-form/draft",
        json={"version": changed["version"], "definition": changed["definition"]},
    )
    assert changed.status_code == 200, changed.text
    renamed = owner.post(
        "/api/v1/lead-form/publish",
        json={
            "version": changed.json()["version"],
            "option_mappings": {},
            "retire": [],
        },
    )
    assert renamed.status_code == 200, renamed.text
    assert all(
        entry["custom_fields"][0]["label"] == "Budget"
        for entry in owner.get(f"/api/v1/leads/{lead_id}/enquiries").json()["data"]
    )

    role = create_role(
        owner, "Enquiry viewer", permissions=["leads.view", "leads.create"]
    )
    invite = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Viewer",
            "email": f"{uuid4()}@example.com",
            "role_ids": [role],
            "landing_page": "/leads",
        },
    ).json()
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        accepted = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invite["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert accepted.status_code == 200, accepted.text
        agent.headers["X-CSRF-Token"] = agent.cookies["crm_csrf"]
        agent_id = agent.get("/api/v1/auth/me").json()["user_id"]

        async def verify_agent():
            async with owner.app.state.identity_engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"
                    ),
                    {"user": agent_id},
                )

        owner.portal.call(verify_agent)
        assert agent.get(f"/api/v1/leads/{lead_id}/enquiries").status_code == 404
        grant = owner.put(f"/api/v1/leads/{lead_id}/access/{invite['membership_id']}")
        assert grant.status_code == 200, grant.text
        restricted = agent.get(f"/api/v1/leads/{lead_id}/enquiries")
        assert restricted.status_code == 200, restricted.text
        assert all(
            entry["custom_fields"] == [] and entry["enquiry"] is None
            for entry in restricted.json()["data"]
        )
        assert (
            agent.put(
                "/api/v1/lead-form/enquiry-fields", json={"fields": []}
            ).status_code
            == 403
        )
        forbidden = agent.post(
            f"/api/v1/leads/{lead_id}/enquiries",
            headers={"X-Lead-Form-Revision": str(renamed.json()["revision"])},
            json={"name": "Buyer", "custom_fields": {"budget": "secret"}},
        )
        assert forbidden.status_code == 403

    async def clear_snapshot(enquiry_id):
        async with owner.app.state.database_engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.org_id', :org, true)"),
                {"org": identity["organization_id"]},
            )
            await connection.execute(
                text("UPDATE crm.lead_enquiries SET answers=NULL WHERE id=:id"),
                {"id": enquiry_id},
            )

    owner.portal.call(clear_snapshot, entries[-1]["id"])
    legacy = owner.get(f"/api/v1/leads/{lead_id}/enquiries").json()["data"][-1]
    assert legacy["snapshot_available"] is False
    assert legacy["custom_fields"] == []


def test_enquiry_fields_respect_team_sections(owner):
    from sqlalchemy import text
    from app.modules.leads.form_schema import FormField

    identity = owner.get("/api/v1/auth/me").json()

    async def verify_user(user_id):
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": user_id},
            )

    owner.portal.call(verify_user, identity["user_id"])
    team = owner.post(
        "/api/v1/teams",
        json={
            "name": "Private team",
            "is_active": True,
            "membership_ids": [],
            "routing_membership_ids": [],
        },
    )
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]
    draft = owner.get("/api/v1/lead-form/draft").json()
    definition = draft["definition"]
    definition["fields"].append(
        FormField(
            source="custom", key="private_note", label="Private note", field_type="text"
        ).model_dump(mode="json")
    )
    definition["sections"].append(
        {
            "id": "private",
            "label": "Private",
            "fields": ["custom:private_note"],
            "team_ids": [team_id],
        }
    )
    saved = owner.put(
        "/api/v1/lead-form/draft",
        json={"version": draft["version"], "definition": definition},
    )
    assert saved.status_code == 200, saved.text
    published = owner.post(
        "/api/v1/lead-form/publish",
        json={"version": saved.json()["version"], "option_mappings": {}, "retire": []},
    )
    assert published.status_code == 200, published.text
    assert (
        owner.put(
            "/api/v1/lead-form/enquiry-fields", json={"fields": ["private_note"]}
        ).status_code
        == 200
    )
    headers = {"X-Lead-Form-Revision": str(published.json()["revision"])}
    lead = owner.post(
        "/api/v1/leads",
        headers=headers,
        json={
            "name": "Team lead",
            "team_id": team_id,
            "custom_fields": {"private_note": "Confidential"},
        },
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]
    assert (
        owner.get(f"/api/v1/leads/{lead_id}/enquiries").json()["data"][0][
            "custom_fields"
        ][0]["value"]
        == "Confidential"
    )

    role = create_role(
        owner,
        "Team outsider",
        permissions=["leads.view", "leads.create", "leads.pii.view"],
    )
    invite = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Outsider",
            "email": f"{uuid4()}@example.com",
            "role_ids": [role],
            "landing_page": "/leads",
        },
    ).json()
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        accepted = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invite["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert accepted.status_code == 200, accepted.text
        agent.headers["X-CSRF-Token"] = agent.cookies["crm_csrf"]
        owner.portal.call(verify_user, agent.get("/api/v1/auth/me").json()["user_id"])
        assert (
            owner.put(
                f"/api/v1/leads/{lead_id}/access/{invite['membership_id']}"
            ).status_code
            == 200
        )
        history = agent.get(f"/api/v1/leads/{lead_id}/enquiries")
        assert history.status_code == 200, history.text
        assert history.json()["data"][0]["custom_fields"] == []
        assert "Confidential" not in history.text
        denied = agent.post(
            f"/api/v1/leads/{lead_id}/enquiries",
            headers=headers,
            json={"name": "Team lead"},
        )
        assert denied.status_code == 403


def test_existing_lead_links_remain_visible_without_copy_creation(owner):
    from sqlalchemy import text

    from app.core.database import tenant_transaction

    identity = owner.get("/api/v1/auth/me").json()
    org_id = UUID(identity["organization_id"])

    async def verify_owner():
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": identity["user_id"]},
            )

    owner.portal.call(verify_owner)
    first = owner.post("/api/v1/leads", json={"name": "Buyer", "phone": "9876543210"})
    second = owner.post("/api/v1/leads", json={"name": "Buyer", "phone": "9123456789"})
    assert first.status_code == second.status_code == 201
    first_id = UUID(first.json()["id"])
    second_id = UUID(second.json()["id"])

    async def link_existing():
        async with tenant_transaction(
            owner.app.state.database_engine, org_id
        ) as connection:
            await connection.execute(
                text(
                    "UPDATE crm.leads SET copy_group_id=:group_id WHERE org_id=:org AND id=:id"
                ),
                {"org": org_id, "id": second_id, "group_id": first_id},
            )

    owner.portal.call(link_existing)
    related = owner.get(f"/api/v1/leads/{first_id}/related")
    assert related.status_code == 200, related.text
    assert any(row["id"] == str(second_id) for row in related.json()["data"])
    rejected = owner.post(
        "/api/v1/leads", json={"name": "Buyer", "copy_from_lead_id": str(first_id)}
    )
    assert rejected.status_code == 422


def test_returning_lead_contact_matching(owner):
    from sqlalchemy import text

    from app.core.database import tenant_transaction
    from app.modules.leads.matching import match_contact

    identity = owner.get("/api/v1/auth/me").json()

    async def verify_owner_email():
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": identity["user_id"]},
            )

    owner.portal.call(verify_owner_email)
    first = owner.post("/api/v1/leads", json={"name": "First", "phone": "9876543210"})
    second = owner.post(
        "/api/v1/leads", json={"name": "Second", "email": "buyer@example.com"}
    )
    assert first.status_code == second.status_code == 201

    async def matches(org, phone, email):
        async with tenant_transaction(
            owner.app.state.database_engine, UUID(str(org))
        ) as connection:
            return await match_contact(connection, UUID(str(org)), phone, email)

    org = identity["organization_id"]
    phone_match = owner.portal.call(matches, org, "+91 98765 43210", "")
    assert [str(row["id"]) for row in phone_match] == [first.json()["id"]]
    email_match = owner.portal.call(matches, org, "", "  BUYER@EXAMPLE.COM  ")
    assert [str(row["id"]) for row in email_match] == [second.json()["id"]]
    conflict = owner.portal.call(matches, org, "9876543210", "buyer@example.com")
    assert {str(row["id"]) for row in conflict} == {
        first.json()["id"],
        second.json()["id"],
    }
    assert owner.portal.call(matches, org, "123", "") == []
    assert owner.portal.call(matches, uuid4(), "9876543210", "buyer@example.com") == []


def test_related_leads_preserve_historical_enquiries(owner):
    from sqlalchemy import text

    identity = owner.get("/api/v1/auth/me").json()

    async def insert_leads():
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": identity["user_id"]},
            )
        async with owner.app.state.database_engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.org_id', :org, true)"),
                {"org": identity["organization_id"]},
            )
            status = await connection.scalar(
                text(
                    "SELECT id FROM crm.lead_statuses WHERE org_id=:org AND is_default AND is_active"
                ),
                {"org": identity["organization_id"]},
            )
            ids = []
            for email, enquiry in [
                ("buyer@example.com", "Earlier requirement"),
                (" BUYER@example.com ", "New requirement"),
                ("other@example.com", "Unrelated"),
            ]:
                ids.append(
                    await connection.scalar(
                        text(
                            "INSERT INTO crm.leads(org_id,created_by,name,email,enquiry,source_provider,status_id) "
                            "VALUES(:org,:member,'Buyer',:email,:enquiry,'manual',:status) RETURNING id"
                        ),
                        {
                            "org": identity["organization_id"],
                            "member": identity["membership_id"],
                            "email": email,
                            "enquiry": enquiry,
                            "status": status,
                        },
                    )
                )
            return ids

    first, second, unrelated = owner.portal.call(insert_leads)
    response = owner.get(f"/api/v1/leads/{second}/related")
    assert response.status_code == 200, response.text
    assert [row["id"] for row in response.json()["data"]] == [str(first)]
    assert response.json()["data"][0]["email_match"] is True
    assert response.json()["data"][0]["email"] == "buyer@example.com"
    assert response.json()["data"][0]["enquiry"] == "Earlier requirement"
    assert response.json()["data"][0]["status"]
    assert response.json()["data"][0]["status_changed_at"]
    assert response.json()["data"][0]["source_provider"] == "manual"
    assert owner.get(f"/api/v1/leads/{unrelated}/related").json()["data"] == []
    history = owner.get(f"/api/v1/leads/{first}/enquiries")
    assert history.status_code == 200, history.text
    assert history.json()["data"][0]["enquiry"] == "Earlier requirement"

    role = create_role(
        owner, "Related lead reader", permissions=["leads.view", "leads.pii.view"]
    )
    invite = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Scoped reader",
            "email": f"{uuid4()}@example.com",
            "role_ids": [role],
            "landing_page": "/leads",
        },
    )
    assert invite.status_code == 201, invite.text
    member = invite.json()["membership_id"]

    async def assign_first():
        async with owner.app.state.database_engine.begin() as connection:
            await connection.execute(
                text("SELECT set_config('app.org_id', :org, true)"),
                {"org": identity["organization_id"]},
            )
            await connection.execute(
                text(
                    "UPDATE crm.leads SET assigned_membership_id=:member WHERE org_id=:org AND id=:lead"
                ),
                {"org": identity["organization_id"], "member": member, "lead": first},
            )

    owner.portal.call(assign_first)
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        accepted = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invite.json()["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert accepted.status_code == 200, accepted.text

        async def verify_agent():
            async with owner.app.state.identity_engine.begin() as connection:
                await connection.execute(
                    text(
                        "UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"
                    ),
                    {"user": agent.get("/api/v1/auth/me").json()["user_id"]},
                )

        owner.portal.call(verify_agent)
        scoped = agent.get(f"/api/v1/leads/{first}/related")
        assert scoped.status_code == 200, scoped.text
        assert scoped.json()["data"] == []
        assert agent.get(f"/api/v1/leads/{second}/related").status_code == 404


def test_website_intake_key_idempotency_and_revocation(owner, monkeypatch):
    monkeypatch.setattr(
        "app.modules.leads.intake.secrets.token_urlsafe", lambda _: "_" + "a" * 42
    )
    response = owner.post("/api/v1/intake/keys", json={"name": "Website"})
    assert response.status_code == 201, response.text
    key = response.json()
    headers = {
        "Authorization": f"Bearer {key['token']}",
        "Idempotency-Key": "submission-001",
    }
    payload = {
        "name": "Website enquiry",
        "email": "buyer@example.com",
        "enquiry": "Please contact me",
    }
    first = owner.post("/api/v1/intake/leads", headers=headers, json=payload)
    assert first.status_code == 201, first.text
    retry = owner.post("/api/v1/intake/leads", headers=headers, json=payload)
    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] == first.json()["id"]
    assert (
        owner.post(
            "/api/v1/intake/leads",
            headers=headers,
            json={**payload, "name": "Different"},
        ).status_code
        == 409
    )
    lead = owner.get(f"/api/v1/leads/{first.json()['id']}").json()
    assert lead["source_provider"] == "website"
    assert lead["assigned_membership_id"] is None
    assert owner.delete(f"/api/v1/intake/keys/{key['id']}").status_code == 204
    assert (
        owner.post("/api/v1/intake/leads", headers=headers, json=payload).status_code
        == 401
    )


def test_website_intake_security_and_concurrent_retries(owner):
    from concurrent.futures import ThreadPoolExecutor

    key = owner.post("/api/v1/intake/keys", json={"name": "Private site"}).json()
    headers = {
        "Authorization": f"Bearer {key['token']}",
        "Idempotency-Key": "same-event",
    }
    payload = {"name": "Concurrent enquiry"}
    assert key["token"] not in owner.get("/api/v1/intake/keys").text
    assert (
        owner.post(
            "/api/v1/intake/leads",
            headers={**headers, "Origin": "https://example.com"},
            json=payload,
        ).status_code
        == 403
    )
    assert (
        owner.post(
            "/api/v1/intake/leads",
            headers={**headers, "Authorization": "Bearer invalid"},
            json=payload,
        ).status_code
        == 401
    )
    assert (
        owner.post(
            "/api/v1/intake/leads",
            headers={**headers, "Idempotency-Key": "invalid key"},
            json=payload,
        ).status_code
        == 422
    )
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(
            executor.map(
                lambda _: owner.post(
                    "/api/v1/intake/leads", headers=headers, json=payload
                ),
                range(4),
            )
        )
    assert sorted(result.status_code for result in results) == [200, 200, 200, 201]
    assert len({result.json()["id"] for result in results}) == 1
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as other:
        response = other.post(
            "/api/v1/organizations/onboard",
            json={
                "organization_slug": f"other-intake-{uuid4()}",
                "organization_name": "Other",
                "full_name": "Owner",
                "email": f"{uuid4()}@example.com",
                "password": f"test-password-{uuid4()}",
            },
        )
        assert response.status_code == 201
        other.headers["X-CSRF-Token"] = other.cookies["crm_csrf"]
        assert other.get("/api/v1/intake/keys").json()["data"] == []
        assert other.delete(f"/api/v1/intake/keys/{key['id']}").status_code == 404
        forged = key["token"].split("_", 3)
        forged[1] = (
            other.get("/api/v1/auth/me").json()["organization_id"].replace("-", "")
        )
        assert (
            other.post(
                "/api/v1/intake/leads",
                headers={**headers, "Authorization": "Bearer " + "_".join(forged)},
                json=payload,
            ).status_code
            == 401
        )


def test_website_intake_enforces_key_rate_limit(owner):
    from sqlalchemy import text
    from app.core.database import tenant_transaction

    key = owner.post("/api/v1/intake/keys", json={"name": "Limited"}).json()
    org_id = UUID(owner.get("/api/v1/auth/me").json()["organization_id"])

    async def fill_window():
        async with tenant_transaction(
            owner.app.state.database_engine, org_id
        ) as connection:
            await connection.execute(
                text(
                    "UPDATE crm.intake_keys SET window_count=60,window_started_at=now() WHERE org_id=:org AND id=:id"
                ),
                {"org": org_id, "id": UUID(key["id"])},
            )

    owner.portal.call(fill_window)
    response = owner.post(
        "/api/v1/intake/leads",
        headers={
            "Authorization": f"Bearer {key['token']}",
            "Idempotency-Key": "rate-test",
        },
        json={"name": "Limited lead"},
    )
    assert response.status_code == 429
    assert response.json()["code"] == "intake_rate_limited"
    assert owner.get("/api/v1/leads", params={"q": "Limited lead"}).json()["data"] == []


def test_website_intake_requires_active_key_issuer_permissions(owner):
    permissions = ["api_keys.manage", "leads.create", "leads.pii.view"]
    response = owner.post(
        "/api/v1/roles",
        json={
            "name": "Integration manager",
            "data_scope": "all",
            "permissions": permissions,
        },
    )
    assert response.status_code == 201, response.text
    role = response.json()["id"]
    invitation = owner.post(
        "/api/v1/invitations",
        json={
            "email": f"{uuid4()}@example.com",
            "display_name": "Integration manager",
            "role_ids": [role],
        },
    ).json()
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as manager:
        response = manager.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invitation["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert response.status_code == 200
        manager.headers["X-CSRF-Token"] = manager.cookies["crm_csrf"]
        response = manager.post("/api/v1/intake/keys", json={"name": "Service"})
        assert response.status_code == 201, response.text
        headers = {
            "Authorization": f"Bearer {response.json()['token']}",
            "Idempotency-Key": "first",
        }
        assert (
            owner.post(
                "/api/v1/intake/leads",
                headers=headers,
                json={"name": "Before revocation"},
            ).status_code
            == 201
        )
        response = owner.put(
            f"/api/v1/memberships/{invitation['membership_id']}",
            json={
                "status": "active",
                "role_ids": [role],
                "permission_overrides": {"api_keys.manage": False},
                "landing_page": "/account",
            },
        )
        assert response.status_code == 200, response.text
        headers["Idempotency-Key"] = "second"
        assert (
            owner.post(
                "/api/v1/intake/leads",
                headers=headers,
                json={"name": "After revocation"},
            ).status_code
            == 401
        )


def test_website_intake_round_robin_and_unassigned_fallback(owner):
    from concurrent.futures import ThreadPoolExecutor

    role = create_role(owner, "Routing agent", permissions=["leads.view"])
    invitation = owner.post(
        "/api/v1/invitations",
        json={
            "email": f"{uuid4()}@example.com",
            "display_name": "Agent",
            "role_ids": [role],
        },
    ).json()
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        assert (
            agent.post(
                "/api/v1/auth/accept-invite",
                json={
                    "invitation_token": invitation["invitation_token"],
                    "password": f"test-password-{uuid4()}",
                },
            ).status_code
            == 200
        )
    member = owner.get("/api/v1/auth/me").json()["membership_id"]
    team = owner.post(
        "/api/v1/teams",
        json={
            "name": "Website sales",
            "membership_ids": [member, invitation["membership_id"]],
        },
    ).json()["id"]
    response = owner.put(
        "/api/v1/assignment-rules/website", json={"team_id": team, "enabled": True}
    )
    assert response.status_code == 200, response.text
    preview = owner.get("/api/v1/assignment-rules/website/preview").json()
    assert preview["reason"] == "assigned"
    token = owner.post("/api/v1/intake/keys", json={"name": "Website"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}
    assigned = []
    for index in range(2):
        response = owner.post(
            "/api/v1/intake/leads",
            headers={**headers, "Idempotency-Key": f"round-{index}"},
            json={"name": f"Website {index}"},
        )
        assert response.status_code == 201, response.text
        lead = owner.get(f"/api/v1/leads/{response.json()['id']}").json()
        assigned.append(lead["assigned_membership_id"])
        assert lead["team_id"] == team
    assert set(assigned) == {member, invitation["membership_id"]}

    def submit(index):
        response = owner.post(
            "/api/v1/intake/leads",
            headers={**headers, "Idempotency-Key": f"concurrent-{index}"},
            json={"name": f"Concurrent {index}"},
        )
        assert response.status_code == 201, response.text
        return owner.get(f"/api/v1/leads/{response.json()['id']}").json()[
            "assigned_membership_id"
        ]

    with ThreadPoolExecutor(max_workers=4) as executor:
        concurrent = list(executor.map(submit, range(4)))
    assert (
        concurrent.count(member) == concurrent.count(invitation["membership_id"]) == 2
    )
    assert (
        owner.put(
            f"/api/v1/teams/{team}",
            json={"name": "Website sales", "membership_ids": [], "is_active": True},
        ).status_code
        == 200
    )
    assert (
        owner.get("/api/v1/assignment-rules/website/preview").json()["reason"]
        == "no_eligible_member"
    )
    assert (
        owner.put(
            f"/api/v1/teams/{team}",
            json={"name": "Website sales", "membership_ids": [], "is_active": False},
        ).status_code
        == 200
    )
    assert (
        owner.get("/api/v1/assignment-rules/website/preview").json()["reason"]
        == "team_inactive"
    )
    response = owner.post(
        "/api/v1/intake/leads",
        headers={**headers, "Idempotency-Key": "no-team"},
        json={"name": "Unassigned"},
    )
    assert response.status_code == 201, response.text
    lead = owner.get(f"/api/v1/leads/{response.json()['id']}").json()
    assert lead["assigned_membership_id"] is None
    assert lead["team_id"] is None


def test_follow_up_queue_completion_preserves_lead_status(owner):
    due = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    response = owner.post(
        "/api/v1/leads", json={"name": "Follow-up lead", "next_follow_up_at": due}
    )
    assert response.status_code == 201, response.text
    lead = response.json()

    response = owner.get("/api/v1/follow-ups")
    assert response.status_code == 200, response.text
    tasks = response.json()["data"]
    task = next(item for item in tasks if item["lead_id"] == lead["id"])
    assert task["state"] == "open"

    rescheduled = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    response = owner.post(
        f"/api/v1/follow-ups/{task['id']}/reschedule",
        json={"row_version": task["row_version"], "due_at": rescheduled},
    )
    assert response.status_code == 200, response.text
    updated = owner.get(f"/api/v1/leads/{lead['id']}").json()
    assert datetime.fromisoformat(
        updated["next_follow_up_at"]
    ) == datetime.fromisoformat(rescheduled)
    stale = owner.post(
        f"/api/v1/follow-ups/{task['id']}/complete",
        json={"row_version": task["row_version"]},
    )
    assert stale.status_code == 409
    task = owner.get("/api/v1/follow-ups").json()["data"][0]

    response = owner.post(
        f"/api/v1/follow-ups/{task['id']}/complete",
        json={"row_version": task["row_version"], "note": "Spoke with customer"},
    )
    assert response.status_code == 200, response.text
    updated = owner.get(f"/api/v1/leads/{lead['id']}").json()
    assert updated["status_id"] == lead["status_id"]
    assert updated["next_follow_up_at"] is None
    assert all(
        item["id"] != task["id"]
        for item in owner.get("/api/v1/follow-ups").json()["data"]
    )
    history = owner.get(f"/api/v1/leads/{lead['id']}/follow-ups").json()["data"]
    assert history[0]["state"] == "completed"
    assert history[0]["note"] == "Spoke with customer"
    target = next(
        item
        for item in owner.get("/api/v1/lead-statuses").json()["data"]
        if item["id"] != lead["status_id"] and item["type"] != "pending"
    )
    response = owner.post(
        f"/api/v1/leads/{lead['id']}/status",
        json={
            "status_id": target["id"],
            "note": "Status update",
            "row_version": updated["row_version"],
        },
    )
    assert response.status_code == 200, response.text
    report = owner.get("/api/v1/reports/leads").json()
    assert sum(row["completed"] for row in report["follow_up"]) == 1


def test_follow_up_pending_edit_archive_and_tenant_scope(owner):
    pending = next(
        item
        for item in owner.get("/api/v1/lead-statuses").json()["data"]
        if item["type"] == "pending"
    )
    due = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    lead = owner.post(
        "/api/v1/leads",
        json={
            "name": "Pending follow-up",
            "status_id": pending["id"],
            "next_follow_up_at": due,
        },
    ).json()
    task = owner.get("/api/v1/follow-ups?period=overdue").json()["data"][0]
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as other:
        response = other.post(
            "/api/v1/organizations/onboard",
            json={
                "organization_slug": f"other-follow-up-{uuid4()}",
                "organization_name": "Other",
                "full_name": "Other Owner",
                "email": f"{uuid4()}@example.com",
                "password": f"test-password-{uuid4()}",
            },
        )
        assert response.status_code == 201, response.text
        other.headers["X-CSRF-Token"] = other.cookies["crm_csrf"]
        assert other.get("/api/v1/follow-ups").json()["data"] == []
        assert (
            other.post(
                f"/api/v1/follow-ups/{task['id']}/complete",
                json={"row_version": task["row_version"]},
            ).status_code
            == 404
        )
        assert other.get(f"/api/v1/leads/{lead['id']}/follow-ups").status_code == 404
    assert (
        owner.post(
            f"/api/v1/follow-ups/{task['id']}/complete",
            json={"row_version": task["row_version"]},
        ).status_code
        == 200
    )
    updated = owner.get(f"/api/v1/leads/{lead['id']}").json()
    response = owner.put(
        f"/api/v1/leads/{lead['id']}",
        json={
            "name": "Pending follow-up edited",
            "status_id": pending["id"],
            "assigned_membership_id": updated["assigned_membership_id"],
            "row_version": updated["row_version"],
        },
    )
    assert response.status_code == 200, response.text
    version = response.json()["row_version"]
    response = owner.put(
        f"/api/v1/leads/{lead['id']}",
        json={
            "name": "Pending follow-up edited",
            "status_id": pending["id"],
            "next_follow_up_at": due,
            "assigned_membership_id": updated["assigned_membership_id"],
            "row_version": version,
        },
    )
    assert response.status_code == 200, response.text
    archived = owner.post(
        f"/api/v1/leads/{lead['id']}/archive",
        json={"row_version": response.json()["row_version"]},
    )
    assert archived.status_code == 200
    assert owner.get("/api/v1/follow-ups").json()["data"] == []
    restored = owner.post(
        f"/api/v1/leads/{lead['id']}/restore",
        json={"row_version": archived.json()["row_version"]},
    )
    assert restored.status_code == 200
    assert len(owner.get("/api/v1/follow-ups").json()["data"]) == 1
    history = owner.get(f"/api/v1/leads/{lead['id']}/follow-ups").json()["data"]
    assert sorted(item["state"] for item in history) == [
        "cancelled",
        "completed",
        "open",
    ]


def test_lead_update_preserves_preexisting_missing_status_requirements(owner):
    created = owner.post("/api/v1/leads", json={"name": "Existing lead"})
    assert created.status_code == 201, created.text
    lead = created.json()
    status = next(
        item
        for item in owner.get("/api/v1/lead-statuses").json()["data"]
        if item["id"] == lead["status_id"]
    )
    rules = owner.put(
        f"/api/v1/lead-statuses/{status['id']}/rules",
        json={
            "tag_on_entry": status["tag_on_entry"],
            "auto_assign": status["auto_assign"],
            "member_ids": status["member_ids"],
            "role_ids": status["role_ids"],
            "required_fields": list(set(status["required_fields"]) | {"phone"}),
        },
    )
    assert rules.status_code == 200, rules.text
    payload = {
        "name": lead["name"],
        "company": "Updated company",
        "status_id": lead["status_id"],
        "assigned_membership_id": lead["assigned_membership_id"],
        "row_version": lead["row_version"],
    }
    saved = owner.put(f"/api/v1/leads/{lead['id']}", json=payload)
    assert saved.status_code == 200, saved.text
    payload.update(phone="9876543210", row_version=saved.json()["row_version"])
    completed = owner.put(f"/api/v1/leads/{lead['id']}", json=payload)
    assert completed.status_code == 200, completed.text
    payload.update(phone="", row_version=completed.json()["row_version"])
    cleared = owner.put(f"/api/v1/leads/{lead['id']}", json=payload)
    assert cleared.status_code == 422, cleared.text
    assert cleared.json()["code"] == "lead_required_fields_missing"


def test_follow_up_date_requirement_is_configurable_per_status(owner):
    from sqlalchemy import text

    identity = owner.get("/api/v1/auth/me").json()

    async def verify_owner_email():
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": identity["user_id"]},
            )

    owner.portal.call(verify_owner_email)
    statuses = owner.get("/api/v1/lead-statuses").json()["data"]
    targets = [
        next(status for status in statuses if status["type"] == category)
        for category in ("pending", "working")
    ]

    def save_rules(status, required_fields):
        response = owner.put(
            f"/api/v1/lead-statuses/{status['id']}/rules",
            json={
                "tag_on_entry": status["tag_on_entry"],
                "auto_assign": status["auto_assign"],
                "member_ids": status["member_ids"],
                "role_ids": status["role_ids"],
                "required_fields": required_fields,
            },
        )
        assert response.status_code == 200, response.text

    def create_without_date(status):
        return owner.post(
            "/api/v1/leads",
            json={"name": f"Optional date {status['type']}", "status_id": status["id"]},
        )

    for status in targets:
        save_rules(
            status,
            [key for key in status["required_fields"] if key != "next_follow_up_at"],
        )
        created = create_without_date(status)
        assert created.status_code == 201, created.text

    source = next(status for status in statuses if status["is_default"])
    source_lead = owner.post(
        "/api/v1/leads", json={"name": "Move into date-required status"}
    )
    assert source_lead.status_code == 201, source_lead.text
    optional_transition = owner.post(
        f"/api/v1/leads/{source_lead.json()['id']}/status",
        json={
            "status_id": targets[0]["id"],
            "note": "Date is optional for this status",
            "row_version": source_lead.json()["row_version"],
        },
    )
    assert optional_transition.status_code == 200, optional_transition.text

    for status in targets:
        save_rules(status, [*status["required_fields"], "next_follow_up_at"])
        missing = create_without_date(status)
        assert missing.status_code == 422, missing.text
        assert missing.json()["code"] == "lead_required_fields_missing"

    required_transition_source = owner.post(
        "/api/v1/leads", json={"name": "Move into required-date status"}
    )
    assert (
        required_transition_source.status_code == 201
    ), required_transition_source.text
    transition = owner.post(
        f"/api/v1/leads/{required_transition_source.json()['id']}/status",
        json={
            "status_id": targets[0]["id"],
            "note": "Date should be required by the selected status rule",
            "row_version": required_transition_source.json()["row_version"],
        },
    )
    assert transition.status_code == 422, transition.text
    assert transition.json()["code"] == "lead_required_fields_missing"
    scheduled = owner.post(
        f"/api/v1/leads/{required_transition_source.json()['id']}/status",
        json={
            "status_id": targets[0]["id"],
            "note": "Date provided for the required status rule",
            "next_follow_up_at": "2027-01-15T10:30:00Z",
            "row_version": required_transition_source.json()["row_version"],
        },
    )
    assert scheduled.status_code == 200, scheduled.text
    updated = owner.get(f"/api/v1/leads/{required_transition_source.json()['id']}")
    assert updated.status_code == 200, updated.text
    assert datetime.fromisoformat(
        updated.json()["next_follow_up_at"].replace("Z", "+00:00")
    ) == datetime(2027, 1, 15, 10, 30, tzinfo=timezone.utc)


def test_lead_can_be_assigned_to_user_and_team_with_version_check(owner):
    from sqlalchemy import text

    identity = owner.get("/api/v1/auth/me").json()

    async def verify_owner_email():
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": identity["user_id"]},
            )

    owner.portal.call(verify_owner_email)
    lead = owner.post(
        "/api/v1/leads",
        json={
            "name": "Quick assignment",
            "company": "Example Search Company",
            "phone": "9876543210",
            "email": "searchable-lead@example.com",
            "assigned_membership_id": None,
        },
    )
    assert lead.status_code == 201, lead.text
    for query in (
        "Quick assignment",
        "Search Company",
        "searchable-lead@example.com",
        "98765",
    ):
        matches = owner.get("/api/v1/leads", params={"q": query}).json()["data"]
        assert any(item["id"] == lead.json()["id"] for item in matches), query
    team = owner.post(
        "/api/v1/teams",
        json={
            "name": f"Assignment team {uuid4()}",
            "membership_ids": [identity["membership_id"]],
        },
    )
    assert team.status_code == 201, team.text

    assigned = owner.put(
        f"/api/v1/leads/{lead.json()['id']}/assignment",
        json={
            "assigned_membership_id": identity["membership_id"],
            "team_id": team.json()["id"],
            "row_version": lead.json()["row_version"],
        },
    )
    assert assigned.status_code == 200, assigned.text
    updated = owner.get(f"/api/v1/leads/{lead.json()['id']}").json()
    assert updated["assigned_membership_id"] == identity["membership_id"]
    assert updated["team_id"] == team.json()["id"]
    assert updated["row_version"] == assigned.json()["row_version"]

    team_only = owner.post(
        "/api/v1/leads",
        json={
            "name": "Team-only assignment",
            "assigned_membership_id": None,
            "team_id": team.json()["id"],
        },
    )
    assert team_only.status_code == 201, team_only.text

    mine = owner.get("/api/v1/leads", params={"assigned_to": "me"}).json()["data"]
    my_teams = owner.get("/api/v1/leads", params={"assigned_to": "my_teams"}).json()[
        "data"
    ]
    mine_or_teams = owner.get(
        "/api/v1/leads", params={"assigned_to": "me_or_my_teams"}
    ).json()["data"]
    assert {item["id"] for item in mine} == {lead.json()["id"]}
    assert {item["id"] for item in my_teams} == {
        lead.json()["id"],
        team_only.json()["id"],
    }
    assert {item["id"] for item in mine_or_teams} == {
        lead.json()["id"],
        team_only.json()["id"],
    }

    stale = owner.put(
        f"/api/v1/leads/{lead.json()['id']}/assignment",
        json={
            "assigned_membership_id": None,
            "team_id": None,
            "row_version": lead.json()["row_version"],
        },
    )
    assert stale.status_code == 409, stale.text
    assert stale.json()["code"] == "lead_version_conflict"

    for field, code in (
        ("assigned_membership_id", "invalid_assignee"),
        ("team_id", "invalid_team"),
    ):
        invalid = owner.put(
            f"/api/v1/leads/{lead.json()['id']}/assignment",
            json={
                "assigned_membership_id": identity["membership_id"],
                "team_id": team.json()["id"],
                "row_version": updated["row_version"],
                field: str(uuid4()),
            },
        )
        assert invalid.status_code == 422, invalid.text
        assert invalid.json()["code"] == code

    archived = owner.post(
        f"/api/v1/leads/{lead.json()['id']}/archive",
        json={"row_version": updated["row_version"]},
    )
    assert archived.status_code == 200, archived.text
    blocked = owner.put(
        f"/api/v1/leads/{lead.json()['id']}/assignment",
        json={
            "assigned_membership_id": None,
            "team_id": None,
            "row_version": archived.json()["row_version"],
        },
    )
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "lead_archived"


def test_new_status_can_set_follow_up_date_requirement(owner):
    for category, required in (("pending", True), ("working", False)):
        created = owner.post(
            "/api/v1/lead-statuses",
            json={
                "name": f"{category.title()} {uuid4()}",
                "category": category,
                "color": "#147d64",
                "position": 40,
                "is_active": True,
                "next_follow_up_required": required,
            },
        )
        assert created.status_code == 201, created.text
        statuses = owner.get("/api/v1/lead-statuses").json()["data"]
        status = next(item for item in statuses if item["id"] == created.json()["id"])
        assert ("next_follow_up_at" in status["required_fields"]) is required


def test_follow_up_queue_respects_lead_scope_and_note_redaction(owner):
    role = create_role(
        owner, "Follow-up agent", permissions=["leads.view", "leads.edit"]
    )
    email = f"{uuid4()}@example.com"
    password = f"test-password-{uuid4()}"
    invitation = owner.post(
        "/api/v1/invitations",
        json={
            "email": email,
            "display_name": "Agent",
            "role_ids": [role],
        },
    ).json()
    member = invitation["membership_id"]
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        response = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invitation["invitation_token"],
                "password": password,
            },
        )
        assert response.status_code == 200, response.text
    due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    visible = owner.post(
        "/api/v1/leads",
        json={
            "name": "Agent lead",
            "assigned_membership_id": member,
            "next_follow_up_at": due,
        },
    ).json()
    private = owner.post(
        "/api/v1/leads", json={"name": "Owner lead", "next_follow_up_at": due}
    ).json()
    tasks = owner.get("/api/v1/follow-ups?period=upcoming&limit=1").json()
    assert len(tasks["data"]) == 1 and tasks["next_cursor"]
    assert (
        len(
            owner.get(
                "/api/v1/follow-ups",
                params={"period": "upcoming", "after": tasks["next_cursor"]},
            ).json()["data"]
        )
        == 1
    )
    assert owner.get("/api/v1/follow-ups?period=today").status_code == 200
    private_task = next(
        item
        for item in owner.get("/api/v1/follow-ups").json()["data"]
        if item["lead_id"] == private["id"]
    )
    visible_task = next(
        item
        for item in owner.get("/api/v1/follow-ups").json()["data"]
        if item["lead_id"] == visible["id"]
    )
    assert (
        owner.post(
            f"/api/v1/follow-ups/{visible_task['id']}/complete",
            json={"row_version": visible_task["row_version"], "note": "Private note"},
        ).status_code
        == 200
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        response = agent.post(
            "/api/v1/auth/login",
            json={
                "organization_slug": owner.get("/api/v1/organizations/me").json()[
                    "slug"
                ],
                "email": email,
                "password": password,
            },
        )
        assert response.status_code == 200, response.text
        agent.headers["X-CSRF-Token"] = agent.cookies["crm_csrf"]
        assert agent.get("/api/v1/follow-ups").json()["data"] == []
        assert (
            agent.post(
                f"/api/v1/follow-ups/{private_task['id']}/cancel",
                json={"row_version": private_task["row_version"]},
            ).status_code
            == 404
        )
        history = agent.get(f"/api/v1/leads/{visible['id']}/follow-ups").json()["data"]
        assert history[0]["note"] is None


def test_hierarchy_levels_reparenting_cycles_and_tenant_boundary(owner):
    director = create_role(owner, "Director", permissions=["dashboard.view"])
    manager = create_role(owner, "Manager", director)
    agent = create_role(owner, "Agent", manager, ["leads.view"])
    rows = {row["id"]: row for row in owner.get("/api/v1/roles").json()["data"]}
    assert [rows[role]["level"] for role in (director, manager, agent)] == [1, 2, 3]
    assert rows[director]["role_type"] == "Parent"
    assert rows[agent]["role_type"] == "Child"
    assert rows[agent]["reports_to_name"] == "Manager"
    assert rows[manager]["permissions"] == []
    for parent in (director, agent):
        response = owner.put(
            f"/api/v1/roles/{director}",
            json={"name": "Director", "reports_to_role_id": parent},
        )
        assert response.status_code == 422
        assert response.json()["code"] == "role_hierarchy_cycle"
    with TestClient(
        create_app(owner.app.state.configuration),
        backend_options=(
            {"loop_factory": asyncio.SelectorEventLoop}
            if sys.platform == "win32"
            else {}
        ),
    ) as other:
        other.post(
            "/api/v1/organizations/onboard",
            json={
                "organization_slug": f"other-{uuid4()}",
                "organization_name": "Other",
                "full_name": "Other Owner",
                "email": f"{uuid4()}@example.com",
                "password": f"test-password-{uuid4()}",
            },
        )
        other.headers["X-CSRF-Token"] = other.cookies["crm_csrf"]
        foreign = create_role(other, "Foreign")
        foreign_member = other.get("/api/v1/auth/me").json()["membership_id"]
        foreign_email = other.get("/api/v1/memberships").json()["data"][0]["email"]
        assert foreign_email not in {
            row["email"] for row in owner.get("/api/v1/memberships").json()["data"]
        }
    assert owner.delete(f"/api/v1/memberships/{foreign_member}").status_code == 404
    response = owner.put(
        f"/api/v1/roles/{manager}",
        json={"name": "Manager", "reports_to_role_id": foreign},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_reporting_role"
    response = owner.put(f"/api/v1/roles/{manager}", json={"name": "Manager"})
    assert response.status_code == 200
    rows = {row["id"]: row for row in owner.get("/api/v1/roles").json()["data"]}
    assert rows[manager]["level"] == 1
    assert rows[agent]["level"] == 2
    assert rows[agent]["reports_to_role_id"] == manager
    assert rows[agent]["permissions"] == ["leads.view"]
    assert owner.get("/api/v1/health/ready").status_code == 200


def test_lead_visibility_assignment_team_and_individual_grants(owner):
    from io import BytesIO
    from openpyxl import load_workbook
    from pypdf import PdfReader
    from sqlalchemy import text

    async def verify_email(user_id):
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": user_id},
            )

    owner.portal.call(verify_email, owner.get("/api/v1/auth/me").json()["user_id"])
    role = create_role(
        owner,
        "Scoped lead reader",
        permissions=["leads.view", "leads.export", "users.view"],
    )
    scoped_email = f"{uuid4()}@example.com"
    invite = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Scoped agent",
            "email": scoped_email,
            "role_ids": [role],
            "landing_page": "/leads",
        },
    )
    assert invite.status_code == 201, invite.text
    member = invite.json()["membership_id"]
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        accepted = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invite.json()["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert accepted.status_code == 200, accepted.text
        agent.headers["X-CSRF-Token"] = agent.cookies["crm_csrf"]
        owner.portal.call(verify_email, agent.get("/api/v1/auth/me").json()["user_id"])
        empty_leads = agent.get("/api/v1/leads?limit=25")
        assert empty_leads.status_code == 200, empty_leads.text
        assert empty_leads.json()["data"] == []
        team_response = owner.post(
            "/api/v1/teams", json={"name": "Scoped team", "membership_ids": [member]}
        )
        assert team_response.status_code == 201, team_response.text
        team = team_response.json()["id"]
        own = owner.post(
            "/api/v1/leads",
            json={
                "name": "Own",
                "email": "private@example.com",
                "assigned_membership_id": member,
            },
        ).json()["id"]
        unassigned = owner.post(
            "/api/v1/leads", json={"name": "Unassigned", "assigned_membership_id": None}
        ).json()["id"]
        team_lead = owner.post(
            "/api/v1/leads",
            json={"name": "Team lead", "assigned_membership_id": None, "team_id": team},
        ).json()["id"]
        shared = owner.post(
            "/api/v1/leads", json={"name": "Shared", "assigned_membership_id": None}
        ).json()["id"]
        assert agent.get(f"/api/v1/leads/{own}").status_code == 200
        related = agent.get(f"/api/v1/leads/{own}/related")
        assert related.status_code == 200 and related.json()["data"] == []
        assert "private@example.com" not in related.text
        assert agent.get(f"/api/v1/leads/{own}/export?format=pdf").status_code == 403
        assert agent.get("/api/v1/leads/export").status_code == 200
        granted = owner.put(
            f"/api/v1/memberships/{member}",
            json={
                "status": "active",
                "role_ids": [role],
                "permission_overrides": {"leads.download": True, "leads.export": False},
                "landing_page": "/leads",
            },
        )
        assert granted.status_code == 200, granted.text
        assert agent.get("/api/v1/leads/export").status_code == 403
        for format in ("pdf", "xlsx"):
            exported = agent.get(f"/api/v1/leads/{own}/export?format={format}")
            assert exported.status_code == 200, exported.text
            assert "no-store" in exported.headers["cache-control"]
            assert f"lead-{own}.{format}" in exported.headers["content-disposition"]
            if format == "pdf":
                assert exported.headers["content-type"] == "application/pdf"
                content = " ".join(
                    page.extract_text()
                    for page in PdfReader(BytesIO(exported.content)).pages
                )
            else:
                assert exported.headers["content-type"].startswith(
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                )
                content = str(
                    list(load_workbook(BytesIO(exported.content)).active.values)
                )
            assert "Own" in content
            assert "private@example.com" not in content
            assert (
                agent.get(
                    f"/api/v1/leads/{unassigned}/export?format={format}"
                ).status_code
                == 404
            )
        owner_pdf = owner.get(f"/api/v1/leads/{own}/export?format=pdf")
        assert owner_pdf.status_code == 200, owner_pdf.text
        assert "private@example.com" in " ".join(
            page.extract_text() for page in PdfReader(BytesIO(owner_pdf.content)).pages
        )
        assert agent.get(f"/api/v1/leads/{own}/export?format=csv").status_code == 422
        revoked = owner.put(
            f"/api/v1/memberships/{member}",
            json={
                "status": "active",
                "role_ids": [role],
                "permission_overrides": {"leads.download": False},
                "landing_page": "/leads",
            },
        )
        assert revoked.status_code == 200, revoked.text
        assert agent.get(f"/api/v1/leads/{own}/export?format=pdf").status_code == 403
        assert agent.get(f"/api/v1/leads/{own}/export?format=xlsx").status_code == 403
        assert agent.get("/api/v1/leads/export").status_code == 200
        restored = owner.put(
            f"/api/v1/memberships/{member}",
            json={
                "status": "active",
                "role_ids": [role],
                "permission_overrides": {"leads.download": True},
                "landing_page": "/leads",
            },
        )
        assert restored.status_code == 200, restored.text
        for lead in (unassigned, team_lead, shared):
            assert agent.get(f"/api/v1/leads/{lead}").status_code == 404
        assert agent.get("/api/v1/leads/shareable-users").status_code == 403
        assert agent.get(f"/api/v1/leads/{shared}/access").status_code == 403
        candidates = owner.get("/api/v1/leads/shareable-users", params={"q": "Scoped"})
        assert candidates.status_code == 200, candidates.text
        assert member in {str(item["id"]) for item in candidates.json()["data"]}
        by_email = owner.get(
            "/api/v1/leads/shareable-users", params={"q": scoped_email.upper()}
        )
        assert by_email.status_code == 200, by_email.text
        assert any(
            str(item["id"]) == member and item["email"] == scoped_email
            for item in by_email.json()["data"]
        )
        assert (
            owner.get(
                "/api/v1/leads/shareable-users", params={"q": "No such member"}
            ).json()["data"]
            == []
        )
        first_page = owner.get(
            "/api/v1/leads/shareable-users", params={"limit": 1}
        ).json()
        assert first_page["next_cursor"]
        second_page = owner.get(
            "/api/v1/leads/shareable-users",
            params={"limit": 1, "after": first_page["next_cursor"]},
        ).json()
        assert first_page["data"][0]["id"] != second_page["data"][0]["id"]
        assert owner.get(f"/api/v1/leads/{uuid4()}/access").status_code == 404
        assert owner.get(f"/api/v1/leads/{shared}/access").json()["data"] == []
        assert agent.put(f"/api/v1/leads/{shared}/access/{member}").status_code == 403
        assert owner.put(f"/api/v1/leads/{shared}/access/{member}").status_code == 200
        access_list = owner.get(f"/api/v1/leads/{shared}/access")
        assert access_list.status_code == 200, access_list.text
        assert member in {str(item["id"]) for item in access_list.json()["data"]}
        assert any(
            str(item["id"]) == member and item["email"] == scoped_email
            for item in access_list.json()["data"]
        )
        assert agent.get(f"/api/v1/leads/{shared}").status_code == 200
        assert (
            agent.put(
                f"/api/v1/leads/{shared}", json={"name": "Modified", "row_version": 1}
            ).status_code
            == 403
        )
        assert (
            owner.delete(f"/api/v1/leads/{shared}/access/{member}").status_code == 200
        )
        assert owner.get(f"/api/v1/leads/{shared}/access").json()["data"] == []
        assert agent.get(f"/api/v1/leads/{shared}").status_code == 404
        assert agent.get("/api/v1/memberships?include_deleted=true").status_code == 403
        updated = owner.put(
            f"/api/v1/memberships/{member}",
            json={
                "status": "active",
                "role_ids": [role],
                "visibility_override": "team",
                "landing_page": "/leads",
            },
        )
        assert updated.status_code == 200, updated.text
        assert agent.get(f"/api/v1/leads/{team_lead}").status_code == 200
        assert agent.get(f"/api/v1/leads/{unassigned}").status_code == 404
        deleted = owner.delete(f"/api/v1/memberships/{member}")
        assert deleted.status_code == 200, deleted.text
        assert deleted.json()["status"] == "deleted"
        assert agent.get("/api/v1/auth/me").status_code == 401
        assert member not in {
            row["id"]
            for row in owner.get("/api/v1/memberships?include_disabled=false").json()[
                "data"
            ]
        }
        assert member not in {
            row["id"]
            for row in owner.get("/api/v1/memberships?include_disabled=true").json()[
                "data"
            ]
        }
        retained = {
            row["id"]: row
            for row in owner.get("/api/v1/memberships?include_deleted=true").json()[
                "data"
            ]
        }
        assert retained[member]["status"] == "deleted"
        assert retained[member]["role_ids"] == [role]
        assert (
            owner.get(f"/api/v1/leads/{own}").json()["assigned_membership_id"] == member
        )
        assert (
            owner.put(
                f"/api/v1/memberships/{member}", json={"status": "active"}
            ).status_code
            == 409
        )


def test_landing_page_invite_membership_overrides_and_owner(owner):
    role = create_role(owner, "Agent", permissions=["leads.view"])
    body = {
        "display_name": "Agent",
        "email": f"{uuid4()}@example.com",
        "role_ids": [role],
        "landing_page": "/",
    }
    response = owner.post("/api/v1/invitations", json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "landing_page_not_allowed"
    body["landing_page"] = "/leads"
    response = owner.post("/api/v1/invitations", json=body)
    assert response.status_code == 201, response.text
    invited = response.json()
    member = invited["membership_id"]
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        response = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invited["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert response.status_code == 200, response.text
        me = agent.get("/api/v1/auth/me").json()
        assert me["landing_page"] == "/leads"
        assert me["permissions"] == ["leads.view"]
        assert me["data_scope"] == "own"
        agent.headers["X-CSRF-Token"] = agent.cookies["crm_csrf"]
        assert agent.delete(f"/api/v1/memberships/{member}").status_code == 403
        update = {
            "status": "active",
            "role_ids": [role],
            "landing_page": "/",
            "permission_overrides": {"dashboard.view": True},
        }
        response = owner.put(f"/api/v1/memberships/{member}", json=update)
        assert response.status_code == 200, response.text
        assert agent.get("/api/v1/auth/me").json()["landing_page"] == "/"
        update["permission_overrides"] = {"dashboard.view": False}
        response = owner.put(f"/api/v1/memberships/{member}", json=update)
        assert response.status_code == 422
        assert response.json()["code"] == "landing_page_not_allowed"
        update["landing_page"] = "/account"
        assert (
            owner.put(f"/api/v1/memberships/{member}", json=update).status_code == 200
        )
        assert agent.get("/api/v1/auth/me").json()["landing_page"] == "/account"
        update["display_name"] = "Updated Agent"
        assert (
            owner.put(f"/api/v1/memberships/{member}", json=update).status_code == 200
        )
        assert (
            owner.put(
                f"/api/v1/memberships/{member}",
                json={**update, "email": "changed@example.com"},
            ).status_code
            == 422
        )
        assert agent.get("/api/v1/leads/assignees").status_code == 403
        update["permission_overrides"] = {"leads.assign": True}
        assert (
            owner.put(f"/api/v1/memberships/{member}", json=update).status_code == 200
        )
        assert agent.get("/api/v1/leads/assignees").status_code == 200
        lead = owner.post(
            "/api/v1/leads",
            json={"name": "Preserved lead", "assigned_membership_id": member},
        ).json()["id"]
        assert owner.delete(f"/api/v1/memberships/{uuid4()}").status_code == 404
        assert (
            owner.put(
                f"/api/v1/memberships/{member}", json={**update, "status": "disabled"}
            ).status_code
            == 200
        )
        assert agent.get("/api/v1/auth/me").status_code == 401
        assert (
            owner.get(f"/api/v1/leads/{lead}").json()["assigned_membership_id"]
            == member
        )
        rows = {
            row["id"]: row for row in owner.get("/api/v1/memberships").json()["data"]
        }
        assert rows[member]["email"] == body["email"]
        assert rows[member]["display_name"] == "Updated Agent"
        assert rows[member]["status"] == "disabled"
        assert rows[member]["role_ids"] == [role]
        assert rows[member]["permission_overrides"] == {"leads.assign": True}
        assert (
            owner.put(f"/api/v1/memberships/{member}", json=update).status_code == 200
        )
    rows = {row["id"]: row for row in owner.get("/api/v1/memberships").json()["data"]}
    assert rows[member]["landing_page"] == "/account"
    own = owner.get("/api/v1/auth/me").json()["membership_id"]
    assert (
        owner.put(
            f"/api/v1/memberships/{own}",
            json={
                "status": "active",
                "role_ids": [],
                "landing_page": "/users",
            },
        ).status_code
        == 200
    )
    assert owner.get("/api/v1/auth/me").json()["landing_page"] == "/users"


def test_invitation_recovery_and_personal_profiles(owner):
    assert owner.get("/api/v1/auth/me").json()["display_name"] == "Owner"
    assert (
        owner.put(
            "/api/v1/auth/profile", json={"display_name": "Workspace Owner"}
        ).status_code
        == 204
    )
    assert owner.get("/api/v1/auth/me").json()["display_name"] == "Workspace Owner"

    body = {"display_name": "Invited Agent", "email": f"{uuid4()}@example.com"}
    original_response = owner.post("/api/v1/invitations", json=body)
    assert original_response.status_code == 201, original_response.text
    original = original_response.json()
    path = f"/api/v1/memberships/{original['membership_id']}/invitation"
    recovered = owner.get(path)
    assert recovered.status_code == 200, recovered.text
    assert recovered.headers["Cache-Control"] == "no-store"
    assert recovered.json()["invitation_token"] == original["invitation_token"]
    assert "invitation_token" not in owner.get("/api/v1/memberships").text

    reissued = owner.post("/api/v1/invitations", json=body).json()
    assert owner.get(path).json()["invitation_token"] == reissued["invitation_token"]
    assert reissued["invitation_token"] != original["invitation_token"]
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        password = f"test-password-{uuid4()}"
        accept_path = "/api/v1/auth/accept-invite"
        assert (
            agent.post(
                accept_path,
                json={
                    "invitation_token": original["invitation_token"],
                    "password": password,
                },
            ).status_code
            == 401
        )
        accepted = agent.post(
            accept_path,
            json={
                "invitation_token": reissued["invitation_token"],
                "password": password,
            },
        )
        assert accepted.status_code == 200, accepted.text
        assert owner.get(path).status_code == 404
        pending = owner.post(
            "/api/v1/invitations", json={**body, "email": f"{uuid4()}@example.com"}
        ).json()
        assert (
            agent.get(
                f"/api/v1/memberships/{pending['membership_id']}/invitation"
            ).status_code
            == 403
        )
        assert (
            agent.get("/api/v1/auth/me").json()["display_name"] == body["display_name"]
        )
        profile_path = "/api/v1/auth/profile"
        assert agent.get(profile_path).json() == {
            **body,
            "phone": None,
            "job_title": None,
        }
        updated = {
            "display_name": "Renamed Agent",
            "phone": "+1 202 555 0110",
            "job_title": "Sales specialist",
        }
        assert agent.put(profile_path, json=updated).status_code == 403
        agent.headers["X-CSRF-Token"] = agent.cookies["crm_csrf"]
        assert agent.put(profile_path, json={"display_name": "  "}).status_code == 422
        assert agent.put(profile_path, json=updated).status_code == 204
        assert agent.get(profile_path).json() == {**updated, "email": body["email"]}
        assert (
            agent.get("/api/v1/auth/me").json()["display_name"]
            == updated["display_name"]
        )
        assert owner.get("/api/v1/auth/me").json()["display_name"] == "Workspace Owner"


def test_invitation_recovery_stops_at_expiry(owner):
    from sqlalchemy import text
    from app.core.database import tenant_transaction

    invitation = owner.post(
        "/api/v1/invitations",
        json={"display_name": "Pending", "email": f"{uuid4()}@example.com"},
    ).json()
    org_id = UUID(owner.get("/api/v1/auth/me").json()["organization_id"])

    async def expire():
        async with tenant_transaction(
            owner.app.state.identity_service.engine, org_id
        ) as connection:
            await connection.execute(
                text(
                    "UPDATE crm.organization_invitations SET expires_at=now()-interval '1 second' "
                    "WHERE org_id=:org AND membership_id=:member"
                ),
                {"org": org_id, "member": UUID(invitation["membership_id"])},
            )

    owner.portal.call(expire)
    assert (
        owner.get(
            f"/api/v1/memberships/{invitation['membership_id']}/invitation"
        ).status_code
        == 404
    )
    assert owner.delete(f"/api/v1/memberships/{own}").status_code == 409
    assert owner.get("/api/v1/auth/me").status_code == 200
    pending = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Pending",
            "email": f"{uuid4()}@example.com",
        },
    ).json()
    assert (
        owner.delete(f"/api/v1/memberships/{pending['membership_id']}").status_code
        == 200
    )
    assert (
        owner.put(
            f"/api/v1/memberships/{pending['membership_id']}", json={"status": "active"}
        ).status_code
        == 409
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as pending_client:
        assert (
            pending_client.post(
                "/api/v1/auth/accept-invite",
                json={
                    "invitation_token": pending["invitation_token"],
                    "password": f"test-password-{uuid4()}",
                },
            ).status_code
            == 401
        )


def test_lead_sort_is_global_across_cursor_pages(owner):
    import base64
    import json

    companies = ["Zulu", "Alpha", "Echo", "Alpha", "Delta", "Bravo"]
    for index, company in enumerate(companies):
        response = owner.post(
            "/api/v1/leads", json={"name": f"Sortbatch {index}", "company": company}
        )
        assert response.status_code == 201, response.text
    for direction in ("asc", "desc"):
        cursor = None
        results = []
        while True:
            params = {
                "q": "Sortbatch",
                "limit": 2,
                "sort_by": "company",
                "sort_dir": direction,
            }
            if cursor:
                params["after"] = cursor
            response = owner.get("/api/v1/leads", params=params)
            assert response.status_code == 200, response.text
            body = response.json()
            results.extend(body["data"])
            cursor = body["next_cursor"]
            if not cursor:
                break
        assert [lead["company"] for lead in results] == sorted(
            companies, reverse=direction == "desc"
        )
        assert len({lead["id"] for lead in results}) == len(companies)
    response = owner.get(
        "/api/v1/leads",
        params={"q": "Sortbatch", "limit": 2, "sort_by": "company", "sort_dir": "asc"},
    )
    cursor = response.json()["next_cursor"]
    assert (
        owner.get(
            "/api/v1/leads",
            params={"after": cursor, "sort_by": "company", "sort_dir": "desc"},
        ).status_code
        == 422
    )
    altered = json.loads(base64.urlsafe_b64decode(cursor))
    altered["id"] = 123
    malformed = base64.urlsafe_b64encode(json.dumps(altered).encode()).decode()
    assert (
        owner.get(
            "/api/v1/leads",
            params={"after": malformed, "sort_by": "company", "sort_dir": "asc"},
        ).status_code
        == 422
    )
    assert (
        owner.get(
            "/api/v1/leads", params={"sort_by": "name; DROP TABLE crm.leads"}
        ).status_code
        == 422
    )
    assert owner.get("/api/v1/leads", params={"limit": 101}).status_code == 422
    for sort_by in (
        "name",
        "company",
        "email",
        "phone",
        "city",
        "state",
        "address",
        "product",
        "enquiry",
        "status_changed_at",
        "status",
        "source_name",
        "source_provider",
        "source_record_id",
        "received_at",
        "assignee",
        "team_name",
        "tags",
        "next_follow_up_at",
        "updated_at",
        "archived_at",
    ):
        response = owner.get(
            "/api/v1/leads", params={"q": "Sortbatch", "limit": 2, "sort_by": sort_by}
        )
        assert response.status_code == 200, (sort_by, response.text)
        next_page = owner.get(
            "/api/v1/leads",
            params={
                "q": "Sortbatch",
                "limit": 2,
                "sort_by": sort_by,
                "after": response.json()["next_cursor"],
            },
        )
        assert next_page.status_code == 200, (sort_by, next_page.text)
        assert not {lead["id"] for lead in response.json()["data"]} & {
            lead["id"] for lead in next_page.json()["data"]
        }


def test_lead_sort_custom_numbers_and_nulls(owner):
    field = owner.post(
        "/api/v1/lead-custom-fields",
        json={
            "field_key": "budget",
            "label": "Budget",
            "field_type": "number",
            "options": [],
            "position": 0,
            "is_active": True,
        },
    )
    assert field.status_code == 201, field.text
    field = owner.post(
        "/api/v1/lead-custom-fields",
        json={
            "field_key": "consent",
            "label": "Consent",
            "field_type": "boolean",
            "options": [],
            "position": 1,
            "is_active": True,
        },
    )
    assert field.status_code == 201, field.text
    for index, value in enumerate([10, None, 2, 1, None]):
        custom = {} if value is None else {"budget": value, "consent": value != 2}
        response = owner.post(
            "/api/v1/leads",
            json={"name": f"Budgetbatch {index}", "custom_fields": custom},
        )
        assert response.status_code == 201, response.text
    for sort_by, direction, expected in (
        ("budget", "asc", [1, 2, 10, None, None]),
        ("budget", "desc", [10, 2, 1, None, None]),
        ("consent", "asc", [False, True, True, None, None]),
        ("consent", "desc", [True, True, False, None, None]),
    ):
        cursor = None
        results = []
        while True:
            params = {
                "q": "Budgetbatch",
                "limit": 2,
                "sort_by": f"custom:{sort_by}",
                "sort_dir": direction,
            }
            if cursor:
                params["after"] = cursor
            response = owner.get("/api/v1/leads", params=params)
            assert response.status_code == 200, response.text
            body = response.json()
            results.extend(body["data"])
            cursor = body["next_cursor"]
            if not cursor:
                break
        assert [lead["custom_fields"].get(sort_by) for lead in results] == expected
        assert len({lead["id"] for lead in results}) == 5


def test_repeat_customer_requires_an_earlier_conversion(owner):
    from sqlalchemy import text
    from app.core.database import tenant_transaction

    statuses = owner.get("/api/v1/lead-statuses").json()["data"]
    won = next(status["id"] for status in statuses if status["type"] == "won")
    email = f"returning-{uuid4()}@example.com"
    first = owner.post(
        "/api/v1/leads",
        json={"name": "First enquiry", "email": email, "phone": "+919876543210"},
    ).json()
    before_conversion = owner.post(
        "/api/v1/leads", json={"name": "Earlier enquiry", "email": email.upper()}
    ).json()
    assert before_conversion["is_repeat_customer"] is False
    changed = owner.post(
        f"/api/v1/leads/{first['id']}/status",
        json={
            "status_id": won,
            "note": "Order received",
            "row_version": first["row_version"],
        },
    )
    assert changed.status_code == 200, changed.text
    org = UUID(owner.get("/api/v1/auth/me").json()["organization_id"])

    async def set_legacy_phone():
        async with tenant_transaction(
            owner.app.state.database_engine, org
        ) as connection:
            await connection.execute(
                text(
                    "UPDATE crm.leads SET phone='+91 98765 43210' WHERE org_id=:org AND id=:id"
                ),
                {"org": org, "id": UUID(first["id"])},
            )
            assert (
                await connection.scalar(
                    text("SELECT crm.repeat_phone_key('9876543210 ext 1')")
                )
                is None
            )

    owner.portal.call(set_legacy_phone)
    after_conversion = owner.post(
        "/api/v1/leads", json={"name": "Returning enquiry", "phone": "9876543210"}
    ).json()
    assert after_conversion["is_repeat_customer"] is True
    assert (
        owner.get(f"/api/v1/leads/{before_conversion['id']}").json()[
            "is_repeat_customer"
        ]
        is False
    )
    assert (
        owner.get(f"/api/v1/leads/{after_conversion['id']}").json()[
            "is_repeat_customer"
        ]
        is True
    )
    lost = next(status["id"] for status in statuses if status["type"] == "lost")
    changed_again = owner.post(
        f"/api/v1/leads/{first['id']}/status",
        json={
            "status_id": lost,
            "note": "Order closed",
            "row_version": changed.json()["row_version"],
        },
    )
    assert changed_again.status_code == 200, changed_again.text
    email_repeat = owner.post(
        "/api/v1/leads", json={"name": "Email enquiry", "email": email.upper()}
    ).json()
    assert email_repeat["is_repeat_customer"] is True
    won_email = f"won-on-create-{uuid4()}@example.com"
    assert (
        owner.post(
            "/api/v1/leads",
            json={"name": "Won directly", "email": won_email, "status_id": won},
        ).status_code
        == 201
    )
    assert (
        owner.post(
            "/api/v1/leads", json={"name": "Direct won repeat", "email": won_email}
        ).json()["is_repeat_customer"]
        is True
    )
    edit_email = f"won-on-edit-{uuid4()}@example.com"
    editable = owner.post(
        "/api/v1/leads", json={"name": "Edit conversion", "email": edit_email}
    ).json()
    updated = owner.put(
        f"/api/v1/leads/{editable['id']}",
        json={
            "name": "Edit conversion",
            "email": edit_email,
            "status_id": won,
            "assigned_membership_id": editable["assigned_membership_id"],
            "row_version": editable["row_version"],
        },
    )
    assert updated.status_code == 200, updated.text
    assert (
        owner.post(
            "/api/v1/leads", json={"name": "Edit won repeat", "email": edit_email}
        ).json()["is_repeat_customer"]
        is True
    )


def test_repeat_customer_respects_scope_and_contact_permission(owner):
    role = create_role(
        owner, "Scoped lead reader", permissions=["leads.view", "leads.pii.view"]
    )
    invite = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Scoped agent",
            "email": f"{uuid4()}@example.com",
            "role_ids": [role],
            "landing_page": "/leads",
        },
    ).json()
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        accepted = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invite["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert accepted.status_code == 200, accepted.text
        statuses = owner.get("/api/v1/lead-statuses").json()["data"]
        won = next(status["id"] for status in statuses if status["type"] == "won")
        email = f"scoped-{uuid4()}@example.com"
        prior = owner.post(
            "/api/v1/leads",
            json={"name": "Owner conversion", "email": email, "status_id": won},
        )
        assert prior.status_code == 201, prior.text
        later = owner.post(
            "/api/v1/leads",
            json={
                "name": "Agent enquiry",
                "email": email,
                "assigned_membership_id": invite["membership_id"],
            },
        ).json()
        assert later["is_repeat_customer"] is True
        assert (
            agent.get(f"/api/v1/leads/{later['id']}").json()["is_repeat_customer"]
            is False
        )
        assert (
            next(
                row
                for row in agent.get("/api/v1/leads").json()["data"]
                if row["id"] == later["id"]
            )["is_repeat_customer"]
            is False
        )
        update = {
            "status": "active",
            "role_ids": [role],
            "landing_page": "/leads",
            "permission_overrides": {"leads.pii.view": False},
        }
        assert (
            owner.put(
                f"/api/v1/memberships/{invite['membership_id']}", json=update
            ).status_code
            == 200
        )
        assert (
            agent.get(f"/api/v1/leads/{later['id']}").json()["is_repeat_customer"]
            is None
        )
        assert (
            agent.get("/api/v1/leads", params={"sort_by": "phone"}).status_code == 403
        )
        assert (
            agent.get("/api/v1/leads", params={"sort_by": "custom:budget"}).status_code
            == 403
        )


def test_lead_activities_report_response_time_without_counting_status_updates(owner):
    statuses = owner.get("/api/v1/lead-statuses").json()["data"]
    won = next(status["id"] for status in statuses if status["type"] == "won")
    first = owner.post(
        "/api/v1/leads", json={"name": "Activity lead", "source_provider": "website"}
    ).json()
    converted = owner.post(
        "/api/v1/leads",
        json={
            "name": "Converted source lead",
            "source_provider": "website",
            "status_id": won,
        },
    ).json()

    response = owner.post(
        f"/api/v1/leads/{first['id']}/activities",
        json={
            "activity_type": "call",
            "outcome": "no_answer",
            "note": "Tried the number",
        },
    )
    assert response.status_code == 201, response.text
    response = owner.post(
        f"/api/v1/leads/{first['id']}/activities",
        json={
            "activity_type": "email",
            "outcome": "connected",
            "note": "Customer replied",
        },
    )
    assert response.status_code == 201, response.text

    activities = owner.get(f"/api/v1/leads/{first['id']}/activities").json()["data"]
    assert [item["activity_type"] for item in activities] == ["email", "call"]
    assert activities[0]["actor_name"] == "Owner"
    assert (
        len(owner.get(f"/api/v1/leads/{first['id']}/status-history").json()["data"])
        == 0
    )

    report = owner.get("/api/v1/reports/leads").json()
    row = next(
        item
        for item in report["activity_by_user"]
        if item["member_id"] == owner.get("/api/v1/auth/me").json()["membership_id"]
    )
    assert row["activities"] == 2
    assert row["leads_touched"] == 1
    assert row["connected_activities"] == 1
    assert row["leads_connected"] == 1
    assert row["median_first_activity_hours"] is not None
    source = next(
        item for item in report["source_conversion"] if item["name"] == "website"
    )
    assert source["total"] == 2
    assert source["converted"] == 1
    assert source["conversion_rate"] == 50.0

    dashboard = owner.get("/api/v1/dashboard").json()
    assert dashboard["response_activity"]["activities"] == 2
    assert dashboard["response_activity"]["leads_with_activity"] == 1
    assert dashboard["response_activity"]["connected_activities"] == 1
    assert dashboard["update_speed"]["updated"] == 0
    assert converted["id"] != first["id"]


def test_lead_activity_notes_follow_contact_permission(owner):
    role = create_role(owner, "Activity reader", permissions=["leads.view"])
    invitation = owner.post(
        "/api/v1/invitations",
        json={
            "email": f"{uuid4()}@example.com",
            "display_name": "Reader",
            "role_ids": [role],
        },
    ).json()
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as reader:
        response = reader.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invitation["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert response.status_code == 200, response.text
        reader.headers["X-CSRF-Token"] = reader.cookies["crm_csrf"]
        lead = owner.post(
            "/api/v1/leads",
            json={
                "name": "Scoped activity",
                "assigned_membership_id": invitation["membership_id"],
            },
        ).json()
        activity = owner.post(
            f"/api/v1/leads/{lead['id']}/activities",
            json={
                "activity_type": "call",
                "outcome": "connected",
                "note": "Sensitive customer note",
            },
        )
        assert activity.status_code == 201, activity.text
        history = reader.get(f"/api/v1/leads/{lead['id']}/activities")
        assert history.status_code == 200
        assert history.json()["data"][0]["note"] is None
        assert history.json()["data"][0]["actor_name"] == "Owner"
        assert (
            reader.post(
                f"/api/v1/leads/{lead['id']}/activities",
                json={"activity_type": "call", "outcome": "no_answer"},
            ).status_code
            == 403
        )


def test_dashboard_response_activity_respects_visible_leads(owner):
    from sqlalchemy import text

    async def verify_email(user_id):
        async with owner.app.state.identity_engine.begin() as connection:
            await connection.execute(
                text("UPDATE crm.app_users SET email_verified_at=now() WHERE id=:user"),
                {"user": user_id},
            )

    owner_identity = owner.get("/api/v1/auth/me").json()
    owner.portal.call(verify_email, owner_identity["user_id"])
    role = create_role(
        owner, "Activity dashboard reader", permissions=["dashboard.view"]
    )
    invite = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Reader",
            "email": f"{uuid4()}@example.com",
            "role_ids": [role],
        },
    )
    assert invite.status_code == 201, invite.text
    member = invite.json()["membership_id"]
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as agent:
        accepted = agent.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invite.json()["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert accepted.status_code == 200, accepted.text
        owner.portal.call(verify_email, agent.get("/api/v1/auth/me").json()["user_id"])
        empty = agent.get("/api/v1/dashboard")
        assert empty.status_code == 200, empty.text
        assert empty.json()["response_activity"] == {
            "activities": 0,
            "leads_with_activity": 0,
            "connected_activities": 0,
            "leads_connected": 0,
            "median_first_activity_hours": None,
            "median_first_connected_hours": None,
        }
        visible = owner.post(
            "/api/v1/leads", json={"name": "Visible", "assigned_membership_id": member}
        )
        hidden = owner.post(
            "/api/v1/leads",
            json={
                "name": "Hidden",
                "assigned_membership_id": owner_identity["membership_id"],
            },
        )
        assert visible.status_code == hidden.status_code == 201
        for lead_id, outcome in (
            (visible.json()["id"], "no_answer"),
            (visible.json()["id"], "connected"),
            (hidden.json()["id"], "connected"),
        ):
            activity = owner.post(
                f"/api/v1/leads/{lead_id}/activities",
                json={"activity_type": "call", "outcome": outcome, "note": ""},
            )
            assert activity.status_code == 201, activity.text
        response = agent.get("/api/v1/dashboard")
        assert response.status_code == 200, response.text
        activity = response.json()["response_activity"]
        assert activity["activities"] == 2
        assert activity["leads_with_activity"] == 1
        assert activity["connected_activities"] == activity["leads_connected"] == 1
        assert activity["median_first_activity_hours"] is not None
        assert activity["median_first_connected_hours"] is not None
        old_period = agent.get("/api/v1/dashboard?start=2000-01-01&end=2000-01-31")
        assert old_period.status_code == 200, old_period.text
        assert old_period.json()["response_activity"]["activities"] == 0
        assert (
            old_period.json()["response_activity"]["median_first_activity_hours"]
            is None
        )


def test_dashboard_analytics_outcomes_dates_repeats_and_visibility(owner):
    statuses = {
        row["type"]: row["id"]
        for row in owner.get("/api/v1/lead-statuses").json()["data"]
    }
    owner_id = owner.get("/api/v1/auth/me").json()["membership_id"]
    role = create_role(owner, "Dashboard analyst", permissions=["dashboard.view"])
    invite = owner.post(
        "/api/v1/invitations",
        json={
            "display_name": "Analyst",
            "email": f"{uuid4()}@example.com",
            "role_ids": [role],
        },
    ).json()
    options = (
        {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    )
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as accepting:
        accepted = accepting.post(
            "/api/v1/auth/accept-invite",
            json={
                "invitation_token": invite["invitation_token"],
                "password": f"test-password-{uuid4()}",
            },
        )
        assert accepted.status_code == 200, accepted.text
        analyst_cookies = dict(accepting.cookies)
    now = datetime.now(timezone.utc)
    contact = f"repeat-{uuid4()}@example.com"
    payloads = [
        {
            "name": "Won",
            "status_id": statuses["won"],
            "phone": "+919876543210",
            "email": contact,
        },
        {
            "name": "Cancelled",
            "status_id": statuses["lost"],
            "phone": "+91 98765 43210",
            "email": contact.upper(),
        },
        {"name": "Overdue", "next_follow_up_at": (now - timedelta(days=1)).isoformat()},
        {
            "name": "Upcoming",
            "assigned_membership_id": None,
            "next_follow_up_at": (now + timedelta(days=1)).isoformat(),
        },
        {
            "name": "Analyst lead",
            "assigned_membership_id": invite["membership_id"],
            "email": contact,
        },
        {"name": "Archived", "phone": "+919876543210"},
    ]
    created = []
    for payload in payloads:
        response = owner.post(
            "/api/v1/leads", json={"assigned_membership_id": owner_id, **payload}
        )
        assert response.status_code == 201, response.text
        created.append(response.json())
    changed = owner.post(
        f"/api/v1/leads/{created[4]['id']}/status",
        json={
            "status_id": statuses["won"],
            "note": "Converted during dashboard test",
            "row_version": created[4]["row_version"],
        },
    )
    assert changed.status_code == 200, changed.text
    assert (
        owner.post(
            f"/api/v1/leads/{created[-1]['id']}/archive",
            json={"row_version": created[-1]["row_version"]},
        ).status_code
        == 200
    )
    response = owner.get("/api/v1/dashboard")
    assert response.status_code == 200, response.text
    data = response.json()
    assert {
        key: data[key]
        for key in (
            "total",
            "converted",
            "lost",
            "open",
            "overdue",
            "upcoming",
            "unscheduled",
            "unassigned",
            "repeat_leads",
            "repeat_contacts",
        )
    } == {
        "total": 5,
        "converted": 2,
        "lost": 1,
        "open": 2,
        "overdue": 1,
        "upcoming": 1,
        "unscheduled": 0,
        "unassigned": 1,
        "repeat_leads": 3,
        "repeat_contacts": 2,
    }
    assert sum(row["count"] for row in data["statuses"]) == data["total"]
    assert sum(row["count"] for row in data["sources"]) == data["total"]
    assert sum(row["total"] for row in data["people"]) == data["total"]
    assert len(data["trend"]) == 30
    assert sum(row["received"] for row in data["trend"]) == 5
    assert sum(row["converted"] for row in data["trend"]) == 2
    assert sum(row["won_events"] for row in data["trend"]) == 1
    assert sum(row["lost_events"] for row in data["trend"]) == 0
    assert all(row["converted"] <= row["received"] for row in data["trend"])
    assert data["period"]["received"] == 5
    assert data["period"]["converted"] == 2
    assert data["period"]["previous_received"] == 0
    assert data["aging"]["days_0_3"] == 2
    assert data["quality"]["no_contact"] == 2
    assert data["update_speed"]["updated"] == 1
    assert data["response_activity"]["activities"] == 0
    assert data["response_activity"]["leads_with_activity"] == 0
    assert data["outcomes"]["converted_leads"] == 1
    assert data["outcomes"]["conversion_events"] == 1
    assert data["stage_activity"] == [
        {"name": "Converted", "leads": 1, "transitions": 1}
    ]
    assert (
        owner.get("/api/v1/dashboard?start=2025-02-02&end=2025-02-01").status_code
        == 422
    )
    assert (
        owner.get("/api/v1/dashboard?start=2020-01-01&end=2025-01-01").status_code
        == 422
    )
    empty = owner.get("/api/v1/dashboard?start=2000-01-01&end=2000-01-31").json()
    assert empty["total"] == empty["repeat_leads"] == 0
    assert len(empty["trend"]) == 30
    assert not any(row["received"] for row in empty["trend"])
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as analyst:
        analyst.cookies.update(analyst_cookies)
        scoped = analyst.get("/api/v1/dashboard").json()
        assert scoped["total"] == 2
        assert scoped["open"] == scoped["converted"] == 1
        assert scoped["repeat_leads"] == scoped["repeat_contacts"] == 0
        assert scoped["recent"] == []
        assert {row["id"] for row in scoped["people"]} == {
            None,
            invite["membership_id"],
        }
    with TestClient(
        create_app(owner.app.state.configuration), backend_options=options
    ) as other:
        response = other.post(
            "/api/v1/organizations/onboard",
            json={
                "organization_slug": f"dashboard-{uuid4()}",
                "organization_name": "Other dashboard",
                "full_name": "Other",
                "email": f"{uuid4()}@example.com",
                "password": f"test-password-{uuid4()}",
            },
        )
        assert response.status_code == 201, response.text
        isolated = other.get("/api/v1/dashboard").json()
        assert isolated["total"] == isolated["repeat_leads"] == 0
