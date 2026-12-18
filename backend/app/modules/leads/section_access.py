from collections.abc import Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from ..identity.service import AccessError, Principal
from .form_schema import LeadFormSchema, answered
from .forms import current_form, form_for_team

BUILTIN_RESPONSE_FIELDS = {
    "name": "",
    "company": "",
    "phone": None,
    "email": None,
    "city": "",
    "state": "",
    "address": None,
    "product": "",
    "enquiry": None,
    "tags": [],
}


async def accessible_team_id(
    connection: AsyncConnection, principal: Principal, team_id
):
    if team_id is None:
        return None
    if principal.is_owner or "settings.manage" in principal.permissions:
        return team_id
    membership = await connection.scalar(
        text(
            "SELECT 1 FROM crm.team_memberships tm "
            "JOIN crm.teams t ON t.org_id=tm.org_id AND t.id=tm.team_id AND t.is_active "
            "WHERE tm.org_id=:org AND tm.membership_id=:member AND tm.team_id=:team"
        ),
        {
            "org": principal.org_id,
            "member": principal.member_id,
            "team": team_id,
        },
    )
    return team_id if membership else None


async def restrict_lead_rows(
    connection: AsyncConnection, principal: Principal, rows: Iterable,
    definitions: dict | None = None,
) -> list[dict]:
    results = [dict(row) for row in rows]
    if not results:
        return results


    if definitions is None:
        definitions = {}
    accessible_teams = {}
    for row in results:
        form_team_id = row.get("form_team_id")
        revision = int(row.get("form_revision") or 0)
        key = (form_team_id, revision)
        if key not in definitions:
            published = await current_form(
                connection,
                principal.org_id,
                team_id=form_team_id,
                revision=revision if revision > 0 else None,
            )
            definitions[key] = LeadFormSchema.model_validate(published["definition"])

        lead_team_id = row.get("team_id")
        definition = definitions[key]
        access_target = form_team_id if form_team_id is not None else lead_team_id
        if access_target not in accessible_teams:
            accessible_teams[access_target] = await accessible_team_id(
                connection, principal, access_target
            )
        access_team_id = accessible_teams[access_target]
        can_access_team = access_team_id is not None
        if form_team_id is not None and not can_access_team:
            visible_keys = {"builtin:name"}
        else:
            filtered = form_for_team(definition.model_dump(mode="json"), access_team_id)
            visible_keys = {
                key for section in filtered["sections"] for key in section["fields"]
            }
        custom_fields = row.get("custom_fields")
        if isinstance(custom_fields, dict):
            row["custom_fields"] = {
                key: value
                for key, value in custom_fields.items()
                if f"custom:{key}" in visible_keys
            }
        for field in definition.fields:
            if field.source == "builtin" and f"builtin:{field.key}" not in visible_keys:
                row[field.key] = BUILTIN_RESPONSE_FIELDS.get(field.key)
    return results


async def protect_section_update(
    connection: AsyncConnection, principal: Principal, existing: dict, values: dict
) -> dict:
    """Preserve answers the editor is not allowed to see or change."""
    form_team_id = existing.get("form_team_id")
    revision = existing.get("form_revision") or 0
    published = await current_form(
        connection, principal.org_id, team_id=form_team_id,
        revision=revision if revision > 0 else None,
    )
    target_team = form_team_id or values.get("team_id")
    accessible_team = await accessible_team_id(connection, principal, target_team)
    if form_team_id is not None and accessible_team is None:
        raise AccessError(403, "team_form_access_required")

    projected = form_for_team(published["definition"], accessible_team)
    visible_keys = {
        f"{field['source']}:{field['key']}" for field in projected["fields"]
    }
    definition = LeadFormSchema.model_validate(published["definition"])
    hidden = [
        field for field in definition.fields
        if f"{field.source}:{field.key}" not in visible_keys
    ]
    stored = (
        await connection.execute(
            text(
                "SELECT name,company,phone,email,city,state,address,product,enquiry,tags,custom_fields "
                "FROM crm.leads WHERE org_id=:org AND id=:id"
            ),
            {"org": principal.org_id, "id": existing["id"]},
        )
    ).mappings().one()
    custom = dict(values.get("custom_fields") or {})
    stored_custom = stored["custom_fields"] or {}
    visible_custom = {
        field["key"] for field in projected["fields"] if field["source"] == "custom"
    }
    for field in hidden:
        if field.source == "builtin":
            submitted = values.get(field.key)
            if answered(submitted) and submitted != stored[field.key]:
                raise AccessError(403, "form_section_team_access_required")
            values[field.key] = stored[field.key]
        elif field.key in custom and custom[field.key] != stored_custom.get(field.key):
            raise AccessError(403, "form_section_team_access_required")
    for key, value in stored_custom.items():
        if key not in visible_custom:
            custom[key] = value
    values["custom_fields"] = custom
    return dict(stored)
