import asyncio
import os
import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.modules.leads.form_schema import (
    FormCondition,
    FormField,
    LeadFormSchema,
    answered,
    default_form,
    field_visible,
    validate_answer,
)
from app.core.settings import Settings
from app.main import create_app
from app.modules.leads.routes import apply_status_rules, validate_custom_field_values
from app.modules.leads.schemas import LeadCreateInput
from app.modules.identity.service import AccessError, Principal
from app.modules.leads.forms import form_for_team, validate_form_answers
from app.modules.leads.section_access import protect_section_update, restrict_lead_rows


def test_default_form_keeps_empty_and_filled_fields_together():
    schema = default_form(
        [
            {
                "field_key": "budget",
                "label": "Budget",
                "field_type": "number",
                "options": [],
            }
        ]
    )
    assert len(schema.sections) == 1
    assert "custom:budget" in schema.sections[0].fields
    assert "builtin:email" in schema.sections[0].fields
    assert LeadFormSchema.model_validate(schema.model_dump()) == schema


def test_lead_create_accepts_optional_copy_source():
    source_id = uuid4()
    copied = LeadCreateInput(name="Copied lead", copy_from_lead_id=source_id)
    regular = LeadCreateInput(name="Regular lead")
    assert copied.copy_from_lead_id == source_id
    assert regular.copy_from_lead_id is None


def test_lead_input_rejects_copy_source():
    from app.modules.leads.schemas import LeadInput

    with pytest.raises(ValidationError):
        LeadInput.model_validate({"name": "Buyer", "copy_from_lead_id": str(uuid4())})


@pytest.mark.asyncio
async def test_new_team_draft_does_not_inherit_organization_section_restrictions(monkeypatch):
    from app.modules.leads.forms import read_draft

    team_id = uuid4()
    schema = default_form([]).model_dump(mode="json")
    schema["sections"].append({
        "id": "restricted", "label": "Restricted", "fields": [],
        "team_ids": [str(uuid4())],
    })
    result = MagicMock()
    result.mappings.return_value.first.return_value = None
    connection = SimpleNamespace(scalar=AsyncMock(return_value=1), execute=AsyncMock(return_value=result))
    current = SimpleNamespace(org_id=uuid4())

    @asynccontextmanager
    async def fake_access(*args):
        yield connection, current

    monkeypatch.setattr("app.modules.leads.forms.access", fake_access)
    monkeypatch.setattr(
        "app.modules.leads.forms.current_form",
        AsyncMock(return_value={"definition": schema}),
    )
    draft = await read_draft(None, None, team_id)
    assert draft["definition"]["sections"][1]["team_ids"] == []


def test_team_sections_are_visible_only_to_their_assigned_teams():
    marketing_team = uuid4()
    office_team = uuid4()
    schema = default_form([]).model_dump(mode="json")
    schema["fields"].extend(
        [
            FormField(
                source="custom",
                key="field_marketing_notes",
                label="Marketing notes",
                field_type="textarea",
            ).model_dump(mode="json"),
            FormField(
                source="custom",
                key="field_office_notes",
                label="Office notes",
                field_type="textarea",
            ).model_dump(mode="json"),
        ]
    )
    schema["sections"][0]["fields"].remove("builtin:company")
    schema["sections"].extend(
        [
            {
                "id": "marketing",
                "label": "Marketing only",
                "fields": ["custom:field_marketing_notes"],
                "team_ids": [str(marketing_team)],
            },
            {
                "id": "office",
                "label": "Office only",
                "fields": ["builtin:company", "custom:field_office_notes"],
                "team_ids": [str(office_team)],
            },
        ]
    )
    assert [
        section["id"] for section in form_for_team(schema, marketing_team)["sections"]
    ] == ["lead", "marketing"]
    assert [section["id"] for section in form_for_team(schema, office_team)["sections"]] == [
        "lead",
        "office",
    ]
    assert [section["id"] for section in form_for_team(schema, None)["sections"]] == [
        "lead"
    ]


@pytest.mark.asyncio
async def test_team_restricted_answers_are_rejected_for_other_team(monkeypatch):
    team_id = uuid4()
    schema = default_form([]).model_dump(mode="json")
    schema["fields"].append(
        FormField(
            source="custom",
            key="field_marketing_notes",
            label="Marketing notes",
            field_type="text",
        ).model_dump(mode="json")
    )
    schema["sections"][0]["fields"].remove("builtin:company")
    schema["sections"].append(
        {
            "id": "marketing",
            "label": "Marketing only",
            "fields": ["builtin:company", "custom:field_marketing_notes"],
            "team_ids": [str(team_id)],
        }
    )
    monkeypatch.setattr(
        "app.modules.leads.forms.current_form",
        AsyncMock(
            return_value={
                "revision": 1,
                "definition": schema,
                "form_team_id": None,
            }
        ),
    )
    request = SimpleNamespace(headers={"X-Lead-Form-Revision": "1"})
    with pytest.raises(AccessError) as error:
        await validate_form_answers(
            None,
            uuid4(),
            request,
            {"name": "Buyer", "custom_fields": {"field_marketing_notes": "secret"}},
            team_id=uuid4(),
        )
    assert error.value.code == "form_section_team_access_required"


@pytest.mark.asyncio
@pytest.mark.parametrize("is_team_member", [False, True])
async def test_team_section_answers_are_redacted_from_lead_payloads(monkeypatch, is_team_member):
    organization_id = uuid4()
    member_id = uuid4()
    team_id = uuid4()
    schema = default_form([]).model_dump(mode="json")
    schema["fields"].append(
        FormField(
            source="custom",
            key="field_marketing_notes",
            label="Marketing notes",
            field_type="text",
        ).model_dump(mode="json")
    )
    schema["sections"][0]["fields"].remove("builtin:company")
    schema["sections"].append(
        {
            "id": "marketing",
            "label": "Marketing only",
            "fields": ["builtin:company", "custom:field_marketing_notes"],
            "team_ids": [str(team_id)],
        }
    )
    monkeypatch.setattr(
        "app.modules.leads.section_access.current_form",
        AsyncMock(
            return_value={"revision": 1, "definition": schema, "form_team_id": None}
        ),
    )
    connection = SimpleNamespace(
        scalar=AsyncMock(return_value=team_id if is_team_member else None)
    )
    principal = Principal(
        org_id=organization_id,
        member_id=member_id,
        session_id=uuid4(),
        user_id=uuid4(),
        is_owner=False,
        permissions=frozenset({"leads.view"}),
        data_scope="own",
    )
    lead = {
        "id": uuid4(),
        "team_id": team_id,
        "form_team_id": None,
        "form_revision": 1,
        "name": "Buyer",
        "company": "Restricted company",
        "custom_fields": {"field_marketing_notes": "Restricted notes"},
    }
    result = await restrict_lead_rows(connection, principal, [lead])
    if is_team_member:
        assert result[0]["company"] == "Restricted company"
        assert result[0]["custom_fields"]["field_marketing_notes"] == "Restricted notes"
    else:
        assert result[0]["company"] == ""
        assert result[0]["custom_fields"] == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("pii", [False, True])
async def test_related_lead_custom_fields_respect_permissions_and_form_scope(monkeypatch, pii):
    from app.modules.leads.routes import related_leads

    organization_id, member_id, team_id, other_team_id = uuid4(), uuid4(), uuid4(), uuid4()
    principal = Principal(organization_id, member_id, uuid4(), uuid4(), False,
                          frozenset({"leads.view", *(["leads.pii.view"] if pii else [])}), "own")
    schema = default_form([
        {"field_key": "budget", "label": "Budget", "field_type": "text", "options": []},
        {"field_key": "private_note", "label": "Private note", "field_type": "text", "options": []},
    ]).model_dump(mode="json")
    schema["fields"].append(FormField(source="custom", key="show_budget", label="Show budget", field_type="boolean").model_dump(mode="json"))
    schema["sections"][0]["fields"].append("custom:show_budget")
    next(field for field in schema["fields"] if field["key"] == "budget")["visible_when"] = {"field": "custom:show_budget", "operator": "equals", "value": True}
    schema["sections"][0]["fields"].remove("custom:private_note")
    schema["sections"].append({"id": "private", "label": "Private", "fields": ["custom:private_note"], "team_ids": [str(team_id)]})
    rows = [
        {"id": uuid4(), "team_id": team_id, "form_team_id": None, "form_revision": 1,
         "custom_fields": {"budget": "100", "show_budget": False, "private_note": "secret"} if pii else {}},
        {"id": uuid4(), "team_id": other_team_id, "form_team_id": other_team_id, "form_revision": 1,
         "custom_fields": {"budget": "other form"} if pii else {}},
        {"id": uuid4(), "team_id": None, "form_team_id": None, "form_revision": 1,
         "custom_fields": {"budget": "200", "show_budget": True} if pii else {}},
    ]
    result = MagicMock()
    result.mappings.return_value.all.return_value = rows
    connection = SimpleNamespace(execute=AsyncMock(return_value=result), scalar=AsyncMock(return_value=None))

    @asynccontextmanager
    async def fake_access(*args):
        yield connection, principal

    monkeypatch.setattr("app.modules.leads.routes.access", fake_access)
    monkeypatch.setattr("app.modules.leads.routes.get_lead", AsyncMock(return_value={"form_team_id": None, "phone": "", "email": ""}))
    monkeypatch.setattr("app.modules.leads.section_access.current_form", AsyncMock(return_value={"definition": schema}))
    response = await related_leads(uuid4(), None, None, limit=25, after=None)
    assert response["data"][0]["custom_fields"] == ({"show_budget": False} if pii else {})
    assert response["data"][1]["custom_fields"] == {}
    assert response["data"][2]["custom_fields"] == ({"budget": "200", "show_budget": True} if pii else {})
    query = str(connection.execute.call_args.args[0])
    assert ("l.custom_fields" in query) is pii
    assert ("'{}'::jsonb AS custom_fields" in query) is not pii


@pytest.mark.asyncio
async def test_edit_preserves_hidden_answers_and_rejects_cross_team_writes(monkeypatch):
    team_id = uuid4()
    schema = default_form([]).model_dump(mode="json")
    schema["fields"].append(
        FormField(source="custom", key="field_private", label="Private").model_dump(mode="json")
    )
    schema["sections"][0]["fields"].remove("builtin:company")
    schema["sections"].append({
        "id": "private", "label": "Private",
        "fields": ["builtin:company", "custom:field_private"],
        "team_ids": [str(team_id)],
    })
    monkeypatch.setattr(
        "app.modules.leads.section_access.current_form",
        AsyncMock(return_value={"revision": 1, "definition": schema}),
    )
    principal = Principal(uuid4(), uuid4(), uuid4(), uuid4(), False, frozenset({"leads.edit"}), "all")
    stored = {
        "name": "Buyer", "company": "Confidential", "phone": "", "email": "",
        "city": "", "state": "", "address": "", "product": "", "enquiry": "",
        "tags": [], "custom_fields": {"field_private": "Secret"},
    }
    query = MagicMock()
    query.mappings.return_value.one.return_value = stored
    connection = SimpleNamespace(scalar=AsyncMock(return_value=None), execute=AsyncMock(return_value=query))
    existing = {"id": uuid4(), "team_id": team_id, "form_team_id": None, "form_revision": 1}
    values = {**stored, "company": "", "custom_fields": {}, "team_id": team_id}
    await protect_section_update(connection, principal, existing, values)
    assert values["company"] == "Confidential"
    assert values["custom_fields"] == {"field_private": "Secret"}

    values["company"] = "Unauthorized"
    with pytest.raises(AccessError) as error:
        await protect_section_update(connection, principal, existing, values)
    assert error.value.code == "form_section_team_access_required"


@pytest.mark.parametrize(
    "invalid", ["duplicate", "missing", "identity", "cycle", "unknown"]
)
def test_layout_rejects_invalid_placements_and_rules(invalid):
    payload = default_form([]).model_dump()
    if invalid == "duplicate":
        payload["sections"][0]["fields"].append("builtin:name")
    elif invalid == "missing":
        payload["sections"][0]["fields"].remove("builtin:company")
    elif invalid == "identity":
        payload["sections"][0]["fields"].remove("builtin:email")
        payload["sections"].append(
            {"id": "other", "label": "Other", "fields": ["builtin:email"]}
        )
    else:
        payload["fields"].append(
            {
                "key": "answer",
                "source": "custom",
                "label": "Answer",
                "visible_when": {
                    "field": (
                        "custom:answer" if invalid == "cycle" else "custom:unknown"
                    ),
                    "operator": "empty",
                },
            }
        )
        payload["sections"][0]["fields"].append("custom:answer")
    with pytest.raises(ValidationError):
        LeadFormSchema.model_validate(payload)


@pytest.mark.parametrize("value", ["Best case", "", True, False, 0, 1.5, None])
def test_visibility_condition_accepts_comparison_values(value):
    assert FormCondition(field="custom:scenario", operator="equals", value=value).value == value


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_visibility_condition_rejects_nonfinite_numbers(value):
    with pytest.raises(ValidationError):
        FormCondition(field="custom:scenario", operator="equals", value=value)


def test_duplicate_field_labels_are_rejected():
    schema = default_form([]).model_dump()
    schema["fields"] += [
        {"source": "custom", "key": "first", "label": "Budget", "field_type": "text", "options": []},
        {"source": "custom", "key": "second", "label": " budget ", "field_type": "text", "options": []},
    ]
    schema["sections"][0]["fields"] += ["custom:first", "custom:second"]
    with pytest.raises(ValidationError):
        LeadFormSchema.model_validate(schema)


def test_choice_fields_support_more_than_100_options():
    choices = [f"Option {index}" for index in range(120)]
    field = FormField(source="custom", key="choices", label="Choices", field_type="checkboxes", options=choices)
    validate_answer(field, choices)
    assert len(field.options) == 120


def test_choice_fields_reject_more_than_1000_selections():
    options = [f"Option {index}" for index in range(1000)]
    selections = [f"Option {index}" for index in range(1001)]
    field = FormField(source="custom", key="choices", label="Choices", field_type="multiselect", options=options)
    with pytest.raises(ValueError):
        validate_answer(field, selections)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,value", [("radio", "Powder-Free"), ("checkboxes", ["Powder-Free"])])
async def test_custom_field_validation_accepts_configured_choices(kind, value):
    result = MagicMock()
    result.mappings.return_value.all.return_value = [
        {"field_key": "choice", "label": "Choice", "field_type": kind, "options": ["Powder-Free"]}
    ]
    connection = MagicMock()
    connection.execute = AsyncMock(return_value=result)
    await validate_custom_field_values(connection, uuid4(), {"choice": value})
    with pytest.raises(AccessError) as error:
        await validate_custom_field_values(connection, uuid4(), {"choice": "Other"})
    assert error.value.code == "invalid_custom_field_value"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "revision,values,expected",
    [
        ("2", {"choice": "Powder-Free", "quantity": 5}, None),
        ("2", {"choice": "Other", "quantity": 5}, "invalid_custom_field_value"),
        ("2", {"choice": "Powder-Free", "quantity": 2}, "invalid_custom_field_value"),
        ("2", {"quantity": 5}, "lead_form_required_fields_missing"),
        ("1", {"choice": "Powder-Free", "quantity": 5}, "lead_form_revision_conflict"),
    ],
)
async def test_published_form_enforces_configured_rules(monkeypatch, revision, values, expected):
    definition = default_form([]).model_dump()
    definition["fields"].extend([
        {"source": "custom", "key": "choice", "label": "Choice", "field_type": "radio", "options": ["Powder-Free"], "required": True},
        {"source": "custom", "key": "quantity", "label": "Quantity", "field_type": "number", "minimum": 5},
    ])
    definition["sections"][0]["fields"].extend(["custom:choice", "custom:quantity"])
    monkeypatch.setattr(
        "app.modules.leads.forms.current_form",
        AsyncMock(return_value={"revision": 2, "definition": definition}),
    )
    request = SimpleNamespace(headers={"X-Lead-Form-Revision": revision})
    answers = {"name": "Buyer", "custom_fields": values}
    if expected:
        with pytest.raises(AccessError) as error:
            await validate_form_answers(None, uuid4(), request, answers)
        assert error.value.code == expected
    else:
        await validate_form_answers(None, uuid4(), request, answers)


@pytest.mark.asyncio
async def test_published_form_required_rule_respects_visibility_and_changed_sections(monkeypatch):
    definition = default_form([]).model_dump()
    definition["fields"].extend([
        {"source": "custom", "key": "show_details", "label": "Show details", "field_type": "boolean"},
        {"source": "custom", "key": "details", "label": "Details", "required": True,
         "visible_when": {"field": "custom:show_details", "operator": "equals", "value": True}},
    ])
    definition["sections"][0]["fields"].extend(["custom:show_details", "custom:details"])
    monkeypatch.setattr(
        "app.modules.leads.forms.current_form",
        AsyncMock(return_value={"revision": 2, "definition": definition}),
    )
    request = SimpleNamespace(headers={"X-Lead-Form-Revision": "2"})
    hidden = {"name": "Buyer", "custom_fields": {"show_details": False}}
    await validate_form_answers(None, uuid4(), request, hidden)
    visible = {"name": "Buyer", "custom_fields": {"show_details": True}}
    with pytest.raises(AccessError) as error:
        await validate_form_answers(None, uuid4(), request, visible, hidden)
    assert error.value.code == "lead_form_required_fields_missing"
    await validate_form_answers(None, uuid4(), request, visible, visible)


@pytest.mark.parametrize("value", [False, 0, "0", ["a"]])
def test_false_and_zero_are_answers(value):
    assert answered(value)


@pytest.mark.parametrize(
    "kind,value,options",
    [
        ("number", True, []),
        ("integer", 1.5, []),
        ("number", float("inf"), []),
        ("date", "2026-02-30", []),
        ("datetime", "2026-12-03T10:00", []),
        ("url", "javascript:alert(1)", []),
        ("email", "not-an-email", []),
        ("multiselect", ["a", "a"], ["a"]),
        ("checkboxes", ["b"], ["a"]),
    ],
)
def test_typed_answers_reject_invalid_values(kind, value, options):
    field = FormField(
        source="custom", key="answer", label="Answer", field_type=kind, options=options
    )
    with pytest.raises(ValueError):
        validate_answer(field, value)


def test_team_form_assignment_publish_and_default_fallback():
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
        )
    )
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    with TestClient(app, backend_options=options) as client:
        onboard = client.post(
            "/api/v1/organizations/onboard",
            json={
                "organization_slug": f"team-form-{uuid4()}",
                "organization_name": "Team Forms",
                "full_name": "Owner",
                "email": f"{uuid4()}@example.com",
                "password": "team-form-password-123",
            },
        )
        assert onboard.status_code == 201, onboard.text
        client.headers["X-CSRF-Token"] = client.cookies["crm_csrf"]
        current = client.get("/api/v1/auth/me").json()
        with psycopg.connect(
            admin.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            connection.execute(
                "UPDATE crm.app_users SET email_verified_at=now() WHERE id=%s",
                (current["user_id"],),
            )

        team = client.post(
            "/api/v1/teams",
            json={
                "name": "Marketing",
                "is_active": True,
                "membership_ids": [],
                "routing_membership_ids": [],
            },
        )
        assert team.status_code == 201, team.text
        team_id = team.json()["id"]

        unpublished = client.put(
            f"/api/v1/teams/{team_id}/lead-form",
            json={"form_scope": "team"},
        )
        assert unpublished.status_code == 409, unpublished.text

        default_published = client.get("/api/v1/lead-form")
        assert default_published.status_code == 200, default_published.text

        team_draft = client.get("/api/v1/lead-form/draft", params={"team_id": team_id})
        assert team_draft.status_code == 200, team_draft.text

        definition = team_draft.json()["definition"]
        team_field = FormField(
            source="custom",
            key="field_marketing_campaign",
            label="Campaign",
            field_type="text",
            options=[],
        ).model_dump(mode="json")
        definition["fields"].append(team_field)
        definition["sections"][0]["fields"].append("custom:field_marketing_campaign")
        definition["sections"].append(
            {"id": "marketing", "label": "Marketing details", "fields": []}
        )
        saved = client.put(
            "/api/v1/lead-form/draft",
            params={"team_id": team_id},
            json={"version": team_draft.json()["version"], "definition": definition},
        )
        assert saved.status_code == 200, saved.text

        preview = client.post(
            "/api/v1/lead-form/field-changes/preview",
            params={"team_id": team_id},
            json={"option_mappings": {}},
        )
        assert preview.status_code == 200, preview.text

        published = client.post(
            "/api/v1/lead-form/publish",
            params={"team_id": team_id},
            json={"version": saved.json()["version"], "option_mappings": {}, "retire": []},
        )
        assert published.status_code == 200, published.text

        assigned = client.put(
            f"/api/v1/teams/{team_id}/lead-form",
            json={"form_scope": "team"},
        )
        assert assigned.status_code == 200, assigned.text

        team_form = client.get(
            "/api/v1/lead-form",
            params={"team_id": team_id},
        )
        assert team_form.status_code == 200, team_form.text
        assert team_form.json()["revision"] >= 1
        assert any(section["id"] == "marketing" for section in team_form.json()["definition"]["sections"])
        with psycopg.connect(
            admin.replace("postgresql+psycopg://", "postgresql://")
        ) as connection:
            assert connection.execute(
                "SELECT 1 FROM crm.team_lead_custom_fields WHERE org_id=%s AND team_id=%s AND field_key=%s",
                (current["organization_id"], team_id, "field_marketing_campaign"),
            ).fetchone()
            assert connection.execute(
                "SELECT 1 FROM crm.lead_custom_fields WHERE org_id=%s AND field_key=%s",
                (current["organization_id"], "field_marketing_campaign"),
            ).fetchone() is None

        fallback_team = client.post(
            "/api/v1/teams",
            json={
                "name": "Sales",
                "is_active": True,
                "membership_ids": [],
                "routing_membership_ids": [],
            },
        )
        assert fallback_team.status_code == 201, fallback_team.text
        fallback_form = client.get(
            "/api/v1/lead-form",
            params={"team_id": fallback_team.json()["id"]},
        )
        assert fallback_form.status_code == 200, fallback_form.text
        assert fallback_form.json()["revision"] == default_published.json()["revision"]

        second_id = fallback_team.json()["id"]
        second_draft = client.get("/api/v1/lead-form/draft", params={"team_id": second_id}).json()
        second_definition = second_draft["definition"]
        second_definition["sections"].append(
            {"id": "sales", "label": "Sales details", "fields": []}
        )
        second_saved = client.put(
            "/api/v1/lead-form/draft",
            params={"team_id": second_id},
            json={"version": second_draft["version"], "definition": second_definition},
        )
        assert second_saved.status_code == 200, second_saved.text
        second_published = client.post(
            "/api/v1/lead-form/publish",
            params={"team_id": second_id},
            json={"version": second_saved.json()["version"], "option_mappings": {}, "retire": []},
        )
        assert second_published.status_code == 200, second_published.text
        second_assigned = client.put(
            f"/api/v1/teams/{second_id}/lead-form", json={"form_scope": "team"}
        )
        assert second_assigned.status_code == 200, second_assigned.text
        second_form = client.get("/api/v1/lead-form", params={"team_id": second_id})
        first_form = client.get("/api/v1/lead-form", params={"team_id": team_id})
        assert second_form.status_code == first_form.status_code == 200
        assert any(section["id"] == "sales" for section in second_form.json()["definition"]["sections"])
        assert any(section["id"] == "marketing" for section in first_form.json()["definition"]["sections"])

        assert client.put(
            f"/api/v1/teams/{second_id}/lead-form", json={"form_scope": "default"}
        ).status_code == 200
        edited = client.get("/api/v1/lead-form/draft", params={"team_id": second_id}).json()
        edited["definition"]["sections"].append(
            {"id": "unpublished", "label": "Unpublished", "fields": []}
        )
        saved = client.put(
            "/api/v1/lead-form/draft", params={"team_id": second_id},
            json={"version": edited["version"], "definition": edited["definition"]},
        )
        assert saved.status_code == 200
        discarded = client.post(
            "/api/v1/lead-form/discard", params={"team_id": second_id},
            json={"version": saved.json()["version"]},
        )
        assert discarded.status_code == 200, discarded.text
        restored = client.get("/api/v1/lead-form/draft", params={"team_id": second_id}).json()
        assert any(section["id"] == "sales" for section in restored["definition"]["sections"])
        assert all(section["id"] != "unpublished" for section in restored["definition"]["sections"])


def test_hidden_dependency_does_not_reveal_dependent_fields():
    first = FormField(source="custom", key="first", label="First", field_type="boolean")
    second = FormField(
        source="custom",
        key="second",
        label="Second",
        visible_when={"field": "custom:first", "operator": "equals", "value": True},
    )
    third = FormField(
        source="custom",
        key="third",
        label="Third",
        visible_when={"field": "custom:second", "operator": "not_empty"},
    )
    fields = {f"custom:{field.key}": field for field in [first, second, third]}
    assert not field_visible(
        third, fields, {"custom_fields": {"first": False, "second": "historical"}}
    )


def test_single_lead_exports_preserve_visible_sections_and_safe_values():
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from openpyxl import load_workbook
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_excel, single_lead_pdf, single_lead_sections

    definition = default_form([
        {"field_key": "approved", "label": "Approved", "field_type": "boolean", "options": []},
        {"field_key": "note", "label": "Private note", "field_type": "text", "options": []},
    ])
    payload = definition.model_dump()
    payload["fields"][-1]["visible_when"] = {"field": "custom:approved", "operator": "equals", "value": True}
    definition = LeadFormSchema.model_validate(payload)
    lead = {"name": "=HYPERLINK(1)", "email": "private@example.com", "custom_fields": {"approved": False, "note": "hidden secret"}, "tags": []}
    sections = single_lead_sections(lead, definition, pii=True)
    excel = load_workbook(BytesIO(single_lead_excel(sections, ZoneInfo("UTC"))))
    rows = list(excel.active.values)
    assert ("Name", "=HYPERLINK(1)") in rows
    assert ("Approved", "No") in rows
    assert all("hidden secret" not in str(row) for row in rows)
    name_cell = next(row[1] for row in excel.active.iter_rows() if row[0].value == "Name")
    assert name_cell.data_type == "s"
    pdf = PdfReader(BytesIO(single_lead_pdf(sections, ZoneInfo("UTC"))))
    pdf_text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "=HYPERLINK(1)" in pdf_text
    assert "Approved" in pdf_text and "No" in pdf_text
    assert "hidden secret" not in pdf_text
    restricted = single_lead_sections(lead, definition, pii=False)
    assert all(label not in {"Email", "Approved", "Private note"} for _, rows in restricted for label, _ in rows)


def test_single_lead_export_omits_team_restricted_sections():
    from app.modules.leads.export import single_lead_sections

    schema = default_form([]).model_dump(mode="json")
    schema["sections"][0]["fields"].remove("builtin:company")
    schema["sections"].append({
        "id": "private", "label": "Private",
        "fields": ["builtin:company"], "team_ids": [str(uuid4())],
    })
    projected = form_for_team(schema, None)
    sections = single_lead_sections(
        {"name": "Buyer", "company": "Secret", "tags": []},
        LeadFormSchema.model_validate(schema), True,
        {section["id"] for section in projected["sections"]},
        {f"{field['source']}:{field['key']}" for field in projected["fields"]},
    )
    assert all(title != "Private" for title, _ in sections)
    assert all(value != "Secret" for _, rows in sections for _, value in rows)


def test_single_lead_pdf_handles_long_multiline_values():
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_pdf

    content = single_lead_pdf([("Details & notes", [("Enquiry", "<tag>\n" + "Long text " * 1000)])], ZoneInfo("UTC"))
    pages = PdfReader(BytesIO(content)).pages
    assert len(pages) > 1
    assert "Details & notes" in pages[0].extract_text()
    assert "Details & notes" in pages[1].extract_text()
    assert "<tag>" in pages[0].extract_text()


def test_single_lead_pdf_places_sections_side_by_side():
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_pdf

    content = single_lead_pdf([
        ("First section", [("First field", "First value")]),
        ("Second section", [("Second field", "Second value")]),
        ("Third section", [("Third field", "Third value")]),
    ], ZoneInfo("UTC"))
    pages = PdfReader(BytesIO(content)).pages
    positions = {}
    def capture(text, matrix, text_matrix, font, font_size):
        for name in ("First section", "Second section"):
            if name in text:
                positions[name] = (matrix[4] + text_matrix[4], matrix[5] + text_matrix[5])
    first_page = pages[0].extract_text(visitor_text=capture)
    assert positions["Second section"][0] > positions["First section"][0] + 100
    assert abs(positions["Second section"][1] - positions["First section"][1]) < 2
    assert "First field" in first_page and "First value" in first_page
    assert "Second field" in first_page and "Second value" in first_page
    assert "Third section" in "\n".join(page.extract_text() for page in pages[1:])


@pytest.mark.parametrize("count", [1, 2, 5, 9])
def test_single_lead_pdf_handles_variable_sections(count):
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_pdf

    sections = [(f"Section {index}", [(f"Field {index}", f"Value {index}")]) for index in range(count)]
    pages = PdfReader(BytesIO(single_lead_pdf(sections, ZoneInfo("UTC")))).pages
    text = "\n".join(page.extract_text() for page in pages)
    for index in range(count):
        assert f"Section {index}" in text
        assert f"Field {index}" in text
        assert f"Value {index}" in text


@pytest.mark.asyncio
async def test_status_requirements_allow_existing_gaps_but_not_clearing_answers():
    status_id = uuid4()
    result = MagicMock()
    result.scalars.return_value.all.return_value = ["phone", "budget"]
    connection = MagicMock()
    connection.execute = AsyncMock(return_value=result)
    values = {"phone": "", "custom_fields": {"budget": None}}
    await apply_status_rules(
        connection, uuid4(), status_id, values, status_id, previous_values=values
    )
    with pytest.raises(AccessError) as error:
        await apply_status_rules(
            connection,
            uuid4(),
            status_id,
            values,
            status_id,
            previous_values={"phone": "123", "custom_fields": {"budget": 0}},
        )
    assert error.value.code == "lead_required_fields_missing"


@pytest.mark.asyncio
async def test_status_transition_still_requires_all_answers():
    result = MagicMock()
    result.mappings.return_value.first.return_value = None
    result.scalars.return_value.all.return_value = ["phone"]
    connection = MagicMock()
    connection.execute = AsyncMock(return_value=result)
    with pytest.raises(AccessError) as error:
        await apply_status_rules(
            connection,
            uuid4(),
            uuid4(),
            {"phone": ""},
            uuid4(),
            previous_values={"phone": ""},
        )
    assert error.value.code == "lead_required_fields_missing"
