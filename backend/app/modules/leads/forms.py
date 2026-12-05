import json

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import text

from ..identity.dependencies import User
from ..identity.service import AccessError, audit
from .form_schema import (
    FormField,
    FormModel,
    LeadFormSchema,
    answered,
    default_form,
    field_value,
    field_visible,
    validate_answer,
)
from .queries import access

router = APIRouter(prefix="/api/v1", tags=["Lead forms"])


class FormDraftInput(FormModel):
    version: int = Field(ge=0)
    definition: LeadFormSchema


class FormVersionInput(FormModel):
    version: int = Field(ge=1)


async def current_form(connection, org_id, lock=False):
    row = (
        (
            await connection.execute(
                text(
                    "SELECT d.published_revision,r.definition FROM crm.lead_form_drafts d "
                    "LEFT JOIN crm.lead_form_revisions r ON r.org_id=d.org_id AND r.revision=d.published_revision "
                    "WHERE d.org_id=:org" + (" FOR SHARE OF d" if lock else "")
                ),
                {"org": org_id},
            )
        )
        .mappings()
        .first()
    )
    if row and row["definition"] is not None:
        return {"revision": row["published_revision"], "definition": row["definition"]}
    fields = (
        (
            await connection.execute(
                text(
                    "SELECT field_key,label,field_type,options FROM crm.lead_custom_fields "
                    "WHERE org_id=:org AND is_active ORDER BY position,label"
                ),
                {"org": org_id},
            )
        )
        .mappings()
        .all()
    )
    return {"revision": 0, "definition": default_form(fields).model_dump()}


@router.get("/lead-form")
async def published_form(request: Request, user: User):
    async with access(request, user, "leads.view") as (connection, current):
        return await current_form(connection, current.org_id)


@router.get("/lead-form/draft")
async def read_draft(request: Request, user: User):
    async with access(request, user, "settings.view") as (connection, current):
        row = (
            (
                await connection.execute(
                    text(
                        "SELECT version,published_revision,definition FROM crm.lead_form_drafts WHERE org_id=:org"
                    ),
                    {"org": current.org_id},
                )
            )
            .mappings()
            .first()
        )
        if row:
            return dict(row)
        published = await current_form(connection, current.org_id)
        return {
            "version": 0,
            "published_revision": 0,
            "definition": published["definition"],
        }


@router.put("/lead-form/draft")
async def save_draft(body: FormDraftInput, request: Request, user: User):
    async with access(request, user, "settings.manage") as (connection, current):
        params = {
            "org": current.org_id,
            "version": body.version,
            "definition": body.definition.model_dump_json(),
        }
        if body.version == 0:
            version = await connection.scalar(
                text(
                    "INSERT INTO crm.lead_form_drafts(org_id,version,definition) VALUES(:org,1,CAST(:definition AS jsonb)) "
                    "ON CONFLICT(org_id) DO NOTHING RETURNING version"
                ),
                params,
            )
        else:
            version = await connection.scalar(
                text(
                    "UPDATE crm.lead_form_drafts SET version=version+1,definition=CAST(:definition AS jsonb),updated_at=now() "
                    "WHERE org_id=:org AND version=:version RETURNING version"
                ),
                params,
            )
        if version is None:
            raise AccessError(409, "lead_form_version_conflict")
        await audit(
            connection, current.org_id, current.member_id, "lead_form.draft_saved", None
        )
        return {"version": version}


async def sync_definitions(connection, org_id, definition: LeadFormSchema):
    existing = {
        row["field_key"]: row
        for row in (
            await connection.execute(
                text(
                    "SELECT field_key,field_type,options,is_active FROM crm.lead_custom_fields WHERE org_id=:org FOR UPDATE"
                ),
                {"org": org_id},
            )
        ).mappings()
    }
    custom = [field for field in definition.fields if field.source == "custom"]
    keys = {field.key for field in custom}
    if any(row["is_active"] and key not in keys for key, row in existing.items()):
        raise AccessError(422, "lead_form_existing_fields_required")
    if len({field.label.casefold() for field in custom}) != len(custom):
        raise AccessError(422, "lead_form_duplicate_labels")
    required = set(
        (
            await connection.execute(
                text(
                    "SELECT DISTINCT field_key FROM crm.lead_status_required_fields WHERE org_id=:org"
                ),
                {"org": org_id},
            )
        ).scalars()
    )
    for field in definition.fields:
        if field.key in required and field.visible_when:
            raise AccessError(422, "lead_form_status_field_hidden")
    for position, field in enumerate(custom):
        old = existing.get(field.key)
        if old and (
            old["field_type"] != field.field_type
            or not set(old["options"]) <= set(field.options)
        ):
            used = await connection.scalar(
                text(
                    "SELECT 1 FROM crm.leads WHERE org_id=:org AND custom_fields ? :key LIMIT 1"
                ),
                {"org": org_id, "key": field.key},
            )
            if used:
                raise AccessError(409, "custom_field_values_in_use")
        await connection.execute(
            text(
                "INSERT INTO crm.lead_custom_fields(org_id,field_key,label,field_type,options,position,is_active) "
                "VALUES(:org,:key,:label,:type,CAST(:options AS jsonb),:position,true) "
                "ON CONFLICT(org_id,field_key) DO UPDATE SET label=excluded.label,field_type=excluded.field_type,"
                "options=excluded.options,position=excluded.position,is_active=true,updated_at=now()"
            ),
            {
                "org": org_id,
                "key": field.key,
                "label": field.label,
                "type": field.field_type,
                "options": json.dumps(field.options),
                "position": position,
            },
        )


@router.post("/lead-form/publish")
async def publish_form(body: FormVersionInput, request: Request, user: User):
    async with access(request, user, "settings.manage") as (connection, current):
        row = (
            (
                await connection.execute(
                    text(
                        "SELECT version,published_revision,definition FROM crm.lead_form_drafts WHERE org_id=:org FOR UPDATE"
                    ),
                    {"org": current.org_id},
                )
            )
            .mappings()
            .first()
        )
        if not row or row["version"] != body.version:
            raise AccessError(409, "lead_form_version_conflict")
        definition = LeadFormSchema.model_validate(row["definition"])
        await sync_definitions(connection, current.org_id, definition)
        revision = row["published_revision"] + 1
        await connection.execute(
            text(
                "INSERT INTO crm.lead_form_revisions(org_id,revision,definition,published_by) "
                "VALUES(:org,:revision,CAST(:definition AS jsonb),:member)"
            ),
            {
                "org": current.org_id,
                "revision": revision,
                "definition": definition.model_dump_json(),
                "member": current.member_id,
            },
        )
        await connection.execute(
            text(
                "UPDATE crm.lead_form_drafts SET published_revision=:revision,version=version+1,updated_at=now() WHERE org_id=:org"
            ),
            {"org": current.org_id, "revision": revision},
        )
        await audit(
            connection, current.org_id, current.member_id, "lead_form.published", None
        )
        return {"revision": revision, "version": body.version + 1}


@router.post("/lead-form/discard")
async def discard_draft(body: FormVersionInput, request: Request, user: User):
    async with access(request, user, "settings.manage") as (connection, current):
        row = (
            (
                await connection.execute(
                    text(
                        "SELECT version FROM crm.lead_form_drafts WHERE org_id=:org FOR UPDATE"
                    ),
                    {"org": current.org_id},
                )
            )
            .mappings()
            .first()
        )
        if not row or row["version"] != body.version:
            raise AccessError(409, "lead_form_version_conflict")
        published = await current_form(connection, current.org_id)
        await connection.execute(
            text(
                "UPDATE crm.lead_form_drafts SET definition=CAST(:definition AS jsonb),version=version+1,updated_at=now() WHERE org_id=:org"
            ),
            {"org": current.org_id, "definition": json.dumps(published["definition"])},
        )
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead_form.draft_discarded",
            None,
        )
        return {"version": body.version + 1}


async def validate_form_answers(
    connection, org_id, request: Request, values: dict, previous: dict | None = None
):
    published = await current_form(connection, org_id, lock=True)
    revision = request.headers.get("X-Lead-Form-Revision")
    if revision is not None and revision != str(published["revision"]):
        raise AccessError(409, "lead_form_revision_conflict")
    if not published["revision"]:
        return
    definition = LeadFormSchema.model_validate(published["definition"])
    by_key = {f"{field.source}:{field.key}": field for field in definition.fields}
    changed_sections = {
        section.id
        for section in definition.sections
        if previous is None
        or any(
            field_value(key, values) != field_value(key, previous)
            for key in section.fields
        )
    }
    for section in definition.sections:
        for key in section.fields:
            field = by_key[key]
            value = field_value(key, values)
            if field.source == "custom" and (
                previous is None or value != field_value(key, previous)
            ):
                try:
                    validate_answer(field, value)
                except ValueError:
                    raise AccessError(422, "invalid_custom_field_value") from None
            if (
                section.id in changed_sections
                and field.required
                and field_visible(field, by_key, values)
                and not answered(value)
            ):
                raise AccessError(422, "lead_form_required_fields_missing")


async def require_unmanaged_form(connection, org_id):
    if await connection.scalar(
        text("SELECT 1 FROM crm.lead_form_drafts WHERE org_id=:org"), {"org": org_id}
    ):
        raise AccessError(409, "lead_form_use_builder")
