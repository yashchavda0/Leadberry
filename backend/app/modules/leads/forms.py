import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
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
from .field_conversion import plan_changes
from .queries import access

router = APIRouter(prefix="/api/v1", tags=["Lead forms"])


class FormDraftInput(FormModel):
    version: int = Field(ge=0)
    definition: LeadFormSchema


class FormVersionInput(FormModel):
    version: int = Field(ge=1)


OptionMappings = dict[str, dict[str, str | None]]


class FormPreviewInput(FormModel):
    option_mappings: OptionMappings = Field(default_factory=dict, max_length=200)


class FormPublishInput(FormVersionInput):
    option_mappings: OptionMappings = Field(default_factory=dict, max_length=200)
    retire: list[str] = Field(default_factory=list, max_length=200)


class EnquiryDisplayFieldsInput(FormModel):
    fields: list[str] = Field(default_factory=list, max_length=200)


async def enquiry_display_form(connection, org_id, team_id):
    if team_id is None:
        return await current_form(connection, org_id)
    revision = await connection.scalar(
        text(
            "SELECT published_revision FROM crm.team_lead_form_drafts WHERE org_id=:org AND team_id=:team"
        ),
        {"org": org_id, "team": team_id},
    )
    if not revision:
        return {"revision": 0, "definition": {"fields": []}}
    return await current_form(connection, org_id, team_id=team_id, revision=revision)


@router.get("/lead-form/enquiry-fields")
async def get_enquiry_display_fields(
    request: Request, user: User, team_id: UUID | None = Query(None)
):
    async with access(request, user, "settings.view") as (connection, current):
        form = await enquiry_display_form(connection, current.org_id, team_id)
        selected = (
            (
                await connection.execute(
                    text(
                        "SELECT field_key FROM crm.enquiry_display_fields WHERE org_id=:org AND form_scope=:scope ORDER BY field_key"
                    ),
                    {
                        "org": current.org_id,
                        "scope": str(team_id) if team_id else "organization",
                    },
                )
            )
            .scalars()
            .all()
        )
        return {
            "fields": [
                field
                for field in form["definition"]["fields"]
                if field["source"] == "custom"
            ],
            "selected": selected,
        }


@router.put("/lead-form/enquiry-fields")
async def set_enquiry_display_fields(
    body: EnquiryDisplayFieldsInput,
    request: Request,
    user: User,
    team_id: UUID | None = Query(None),
):
    async with access(request, user, "settings.manage") as (connection, current):
        form = await enquiry_display_form(connection, current.org_id, team_id)
        allowed = {
            field["key"]
            for field in form["definition"]["fields"]
            if field["source"] == "custom"
        }
        selected = set(body.fields)
        if not selected.issubset(allowed):
            raise AccessError(422, "invalid_enquiry_display_fields")
        scope = str(team_id) if team_id else "organization"
        await connection.execute(
            text(
                "DELETE FROM crm.enquiry_display_fields WHERE org_id=:org AND form_scope=:scope"
            ),
            {"org": current.org_id, "scope": scope},
        )
        if selected:
            await connection.execute(
                text(
                    "INSERT INTO crm.enquiry_display_fields(org_id,form_scope,field_key) VALUES(:org,:scope,:key)"
                ),
                [
                    {"org": current.org_id, "scope": scope, "key": key}
                    for key in sorted(selected)
                ],
            )
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead_form.enquiry_fields_updated",
            None,
        )
        return {"selected": sorted(selected)}


async def assigned_team_form(connection, org_id, team_id: UUID | None):
    if team_id is None:
        return None
    return await connection.scalar(
        text(
            "SELECT form_team_id FROM crm.team_lead_form_assignments "
            "WHERE org_id=:org AND team_id=:team"
        ),
        {"org": org_id, "team": team_id},
    )


def form_for_team(definition: dict, team_id: UUID | None) -> dict:
    schema = LeadFormSchema.model_validate(definition)
    visible_sections = [
        section
        for section in schema.sections
        if not section.team_ids or team_id in section.team_ids
    ]
    visible_keys = {key for section in visible_sections for key in section.fields}
    fields_by_identity = {
        f"{field.source}:{field.key}": field for field in schema.fields
    }
    while True:
        invalid = {
            key
            for key in visible_keys
            if fields_by_identity[key].visible_when
            and fields_by_identity[key].visible_when.field not in visible_keys
        }
        if not invalid:
            break
        visible_keys -= invalid
    return {
        "fields": [
            field.model_dump(mode="json")
            for key, field in fields_by_identity.items()
            if key in visible_keys
        ],
        "sections": [
            {
                "id": section.id,
                "label": section.label,
                "fields": [key for key in section.fields if key in visible_keys],
            }
            for section in visible_sections
        ],
    }


async def current_form(
    connection,
    org_id,
    lock=False,
    team_id: UUID | None = None,
    revision: int | None = None,
):
    if revision is not None and revision > 0:
        if team_id is not None:
            row = await connection.execute(
                text(
                    "SELECT definition FROM crm.team_lead_form_revisions "
                    "WHERE org_id=:org AND team_id=:team AND revision=:revision"
                ),
                {"org": org_id, "team": team_id, "revision": revision},
            )
        else:
            row = await connection.execute(
                text(
                    "SELECT definition FROM crm.lead_form_revisions "
                    "WHERE org_id=:org AND revision=:revision"
                ),
                {"org": org_id, "revision": revision},
            )
        definition = row.scalar_one_or_none()
        if definition is None:
            raise AccessError(409, "lead_form_revision_unavailable")
        return {
            "revision": revision,
            "definition": definition,
            "form_team_id": team_id,
        }
    if team_id is not None:
        assigned_team = await assigned_team_form(connection, org_id, team_id)
        if assigned_team == team_id:
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT d.published_revision,r.definition FROM crm.team_lead_form_drafts d "
                            "LEFT JOIN crm.team_lead_form_revisions r ON r.org_id=d.org_id AND r.team_id=d.team_id AND r.revision=d.published_revision "
                            "WHERE d.org_id=:org AND d.team_id=:team"
                            + (" FOR SHARE OF d" if lock else "")
                        ),
                        {"org": org_id, "team": team_id},
                    )
                )
                .mappings()
                .first()
            )
            if row and row["definition"] is not None:
                return {
                    "revision": row["published_revision"],
                    "definition": row["definition"],
                    "form_team_id": team_id,
                }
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
        return {
            "revision": row["published_revision"],
            "definition": row["definition"],
            "form_team_id": None,
        }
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
    return {
        "revision": 0,
        "definition": default_form(fields).model_dump(),
        "form_team_id": None,
    }


@router.get("/lead-form")
async def published_form(
    request: Request,
    user: User,
    team_id: UUID | None = Query(None),
    revision: int | None = Query(None, ge=0),
    form_scope: Literal["effective", "organization", "team"] = Query("effective"),
    form_team_id: UUID | None = Query(None),
):
    async with access(request, user, "leads.view") as (connection, current):
        if team_id is not None and form_scope == "effective":
            team = await connection.scalar(
                text("SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team"),
                {"org": current.org_id, "team": team_id},
            )
            if team is None:
                raise AccessError(404, "team_not_found")
            if not current.is_owner and "settings.manage" not in current.permissions:
                if not await connection.scalar(
                    text(
                        "SELECT 1 FROM crm.team_memberships WHERE org_id=:org "
                        "AND team_id=:team AND membership_id=:member"
                    ),
                    {
                        "org": current.org_id,
                        "team": team_id,
                        "member": current.member_id,
                    },
                ):
                    raise AccessError(403, "team_form_access_required")
        scope_team_id = (
            form_team_id
            if form_scope == "team"
            else None if form_scope == "organization" else team_id
        )
        if form_scope == "team" and scope_team_id is None:
            raise AccessError(422, "team_form_scope_required")
        if scope_team_id is not None and not await connection.scalar(
            text("SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team"),
            {"org": current.org_id, "team": scope_team_id},
        ):
            raise AccessError(404, "team_not_found")
        if (
            scope_team_id is not None
            and not current.is_owner
            and "settings.manage" not in current.permissions
            and not await connection.scalar(
                text(
                    "SELECT 1 FROM crm.team_memberships WHERE org_id=:org "
                    "AND team_id=:team AND membership_id=:member"
                ),
                {
                    "org": current.org_id,
                    "team": scope_team_id,
                    "member": current.member_id,
                },
            )
        ):
            raise AccessError(403, "team_form_access_required")
        published = await current_form(
            connection,
            current.org_id,
            team_id=scope_team_id,
            revision=revision,
        )
        section_team_id = team_id
        if (
            form_scope == "organization"
            and team_id is not None
            and not current.is_owner
            and "settings.manage" not in current.permissions
        ):
            is_member = await connection.scalar(
                text(
                    "SELECT 1 FROM crm.team_memberships WHERE org_id=:org "
                    "AND team_id=:team AND membership_id=:member"
                ),
                {
                    "org": current.org_id,
                    "team": team_id,
                    "member": current.member_id,
                },
            )
            if not is_member:
                section_team_id = None
        return {
            **published,
            "definition": form_for_team(published["definition"], section_team_id),
        }


@router.get("/lead-form/draft")
async def read_draft(request: Request, user: User, team_id: UUID | None = Query(None)):
    async with access(request, user, "settings.view") as (connection, current):
        if team_id is not None:
            team = await connection.scalar(
                text("SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team"),
                {"org": current.org_id, "team": team_id},
            )
            if team is None:
                raise AccessError(404, "team_not_found")
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT version,published_revision,definition FROM crm.team_lead_form_drafts "
                            "WHERE org_id=:org AND team_id=:team"
                        ),
                        {"org": current.org_id, "team": team_id},
                    )
                )
                .mappings()
                .first()
            )
            if row:
                return dict(row)
            published = await current_form(connection, current.org_id, team_id=team_id)
            definition = LeadFormSchema.model_validate(published["definition"])
            for section in definition.sections:
                section.team_ids = []
            return {
                "version": 0,
                "published_revision": 0,
                "definition": definition.model_dump(mode="json"),
            }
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
async def save_draft(
    body: FormDraftInput,
    request: Request,
    user: User,
    team_id: UUID | None = Query(None),
):
    async with access(request, user, "settings.manage") as (connection, current):
        if team_id is not None:
            team = await connection.scalar(
                text("SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team"),
                {"org": current.org_id, "team": team_id},
            )
            if team is None:
                raise AccessError(404, "team_not_found")
            params = {
                "org": current.org_id,
                "team": team_id,
                "version": body.version,
                "definition": body.definition.model_dump_json(),
            }
            if body.version == 0:
                version = await connection.scalar(
                    text(
                        "INSERT INTO crm.team_lead_form_drafts(org_id,team_id,version,definition) "
                        "VALUES(:org,:team,1,CAST(:definition AS jsonb)) "
                        "ON CONFLICT(org_id,team_id) DO NOTHING RETURNING version"
                    ),
                    params,
                )
            else:
                version = await connection.scalar(
                    text(
                        "UPDATE crm.team_lead_form_drafts SET version=version+1,definition=CAST(:definition AS jsonb),updated_at=now() "
                        "WHERE org_id=:org AND team_id=:team AND version=:version RETURNING version"
                    ),
                    params,
                )
            if version is None:
                raise AccessError(409, "lead_form_version_conflict")
            await audit(
                connection,
                current.org_id,
                current.member_id,
                "lead_form.draft_saved",
                team_id,
            )
            return {"version": version}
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


async def sync_definitions(
    connection,
    org_id,
    actor,
    definition: LeadFormSchema,
    mappings: OptionMappings,
    retire: list[str],
    team_id: UUID | None = None,
):
    section_team_ids = {
        scoped_team
        for section in definition.sections
        for scoped_team in section.team_ids
    }
    if section_team_ids:
        valid_team_ids = set(
            (
                await connection.execute(
                    text(
                        "SELECT id FROM crm.teams WHERE org_id=:org AND is_active AND id=ANY(:teams)"
                    ),
                    {"org": org_id, "teams": list(section_team_ids)},
                )
            ).scalars()
        )
        if valid_team_ids != section_team_ids:
            raise AccessError(422, "invalid_form_section_team")
    if team_id is not None and section_team_ids:
        raise AccessError(422, "team_form_sections_cannot_be_team_restricted")
    existing = {
        row["field_key"]: row
        for row in (
            await connection.execute(
                text(
                    (
                        "SELECT field_key,field_type,options,is_active FROM crm.team_lead_custom_fields "
                        "WHERE org_id=:org AND team_id=:team FOR UPDATE"
                        if team_id is not None
                        else "SELECT field_key,field_type,options,is_active FROM crm.lead_custom_fields "
                        "WHERE org_id=:org FOR UPDATE"
                    )
                ),
                {"org": org_id, **({"team": team_id} if team_id is not None else {})},
            )
        ).mappings()
    }
    custom = [field for field in definition.fields if field.source == "custom"]
    keys = {field.key for field in custom}
    omitted = {
        key for key, row in existing.items() if row["is_active"] and key not in keys
    }
    if omitted - set(retire):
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
    if omitted & required:
        raise AccessError(409, "custom_field_required_by_status")
    for field in definition.fields:
        if field.key in required and field.visible_when:
            raise AccessError(422, "lead_form_status_field_hidden")
    changes, _ = await plan_changes(
        connection, org_id, definition, mappings, lock=True, team_id=team_id
    )
    if any(change.failing_count for change in changes):
        raise AccessError(409, "field_conversion_unresolved")
    for change in changes:
        if change.updates:
            await connection.execute(
                text(
                    "UPDATE crm.leads SET custom_fields=CASE WHEN :remove THEN custom_fields-CAST(:key AS text) "
                    "ELSE jsonb_set(custom_fields,ARRAY[CAST(:key AS text)],CAST(:value AS jsonb)) END,"
                    "row_version=row_version+1,updated_at=now() WHERE org_id=:org AND id=:id"
                    + (" AND team_id=:team" if team_id is not None else "")
                ),
                [
                    {
                        "org": org_id,
                        "id": lead_id,
                        "key": change.key,
                        "remove": value is None,
                        "value": json.dumps(value),
                        **({"team": team_id} if team_id is not None else {}),
                    }
                    for lead_id, value in change.updates
                ],
            )
        await audit(connection, org_id, actor, "lead_form.field_converted", None)
    for position, field in enumerate(custom):
        if team_id is not None:
            await connection.execute(
                text(
                    "INSERT INTO crm.team_lead_custom_fields(org_id,team_id,field_key,label,field_type,options,position,is_active) "
                    "VALUES(:org,:team,:key,:label,:type,CAST(:options AS jsonb),:position,true) "
                    "ON CONFLICT(org_id,team_id,field_key) DO UPDATE SET label=excluded.label,field_type=excluded.field_type,"
                    "options=excluded.options,position=excluded.position,is_active=true,updated_at=now()"
                ),
                {
                    "org": org_id,
                    "team": team_id,
                    "key": field.key,
                    "label": field.label,
                    "type": field.field_type,
                    "options": json.dumps(field.options),
                    "position": position,
                },
            )
        else:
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
    if omitted:
        await connection.execute(
            text(
                (
                    "UPDATE crm.team_lead_custom_fields SET is_active=false,updated_at=now() "
                    "WHERE org_id=:org AND team_id=:team AND field_key=ANY(:keys)"
                    if team_id is not None
                    else "UPDATE crm.lead_custom_fields SET is_active=false,updated_at=now() "
                    "WHERE org_id=:org AND field_key=ANY(:keys)"
                )
            ),
            {
                "org": org_id,
                "keys": sorted(omitted),
                **({"team": team_id} if team_id is not None else {}),
            },
        )
        await audit(connection, org_id, actor, "lead_form.field_retired", None)


@router.post("/lead-form/field-changes/preview")
async def preview_field_changes(
    body: FormPreviewInput,
    request: Request,
    user: User,
    team_id: UUID | None = Query(None),
):
    async with access(request, user, "settings.manage") as (connection, current):
        if team_id is not None:
            if not await connection.scalar(
                text(
                    "SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team AND is_active"
                ),
                {"org": current.org_id, "team": team_id},
            ):
                raise AccessError(404, "team_not_found")
            row = await connection.scalar(
                text(
                    "SELECT definition FROM crm.team_lead_form_drafts WHERE org_id=:org AND team_id=:team"
                ),
                {"org": current.org_id, "team": team_id},
            )
        else:
            row = await connection.scalar(
                text("SELECT definition FROM crm.lead_form_drafts WHERE org_id=:org"),
                {"org": current.org_id},
            )
        if row is None:
            raise AccessError(409, "lead_form_version_conflict")
        changes, retiring = await plan_changes(
            connection,
            current.org_id,
            LeadFormSchema.model_validate(row),
            body.option_mappings,
            team_id=team_id,
        )
        return {
            "changes": [
                {
                    "field_key": change.key,
                    "label": change.label,
                    "old_type": change.old_type,
                    "new_type": change.new_type,
                    "with_values": change.with_values,
                    "failing_count": change.failing_count,
                    "failing": change.failing,
                    "removed_options": [
                        {"option": option, "count": count}
                        for option, count in sorted(change.removed_options.items())
                    ],
                }
                for change in changes
            ],
            "retiring": [
                {"field_key": item["field_key"], "label": item["label"]}
                for item in retiring
            ],
        }


@router.post("/lead-form/publish")
async def publish_form(
    body: FormPublishInput,
    request: Request,
    user: User,
    team_id: UUID | None = Query(None),
):
    async with access(request, user, "settings.manage") as (connection, current):
        if team_id is not None:
            if not await connection.scalar(
                text(
                    "SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team AND is_active"
                ),
                {"org": current.org_id, "team": team_id},
            ):
                raise AccessError(404, "team_not_found")
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT version,published_revision,definition FROM crm.team_lead_form_drafts WHERE org_id=:org AND team_id=:team FOR UPDATE"
                        ),
                        {"org": current.org_id, "team": team_id},
                    )
                )
                .mappings()
                .first()
            )
            if not row or row["version"] != body.version:
                raise AccessError(409, "lead_form_version_conflict")
            definition = LeadFormSchema.model_validate(row["definition"])
            await sync_definitions(
                connection,
                current.org_id,
                current.member_id,
                definition,
                body.option_mappings,
                body.retire,
                team_id,
            )
            revision = row["published_revision"] + 1
            await connection.execute(
                text(
                    "INSERT INTO crm.team_lead_form_revisions(org_id,team_id,revision,definition,published_by) VALUES(:org,:team,:revision,CAST(:definition AS jsonb),:member)"
                ),
                {
                    "org": current.org_id,
                    "team": team_id,
                    "revision": revision,
                    "definition": definition.model_dump_json(),
                    "member": current.member_id,
                },
            )
            await connection.execute(
                text(
                    "UPDATE crm.team_lead_form_drafts SET published_revision=:revision,version=version+1,updated_at=now() WHERE org_id=:org AND team_id=:team"
                ),
                {"org": current.org_id, "team": team_id, "revision": revision},
            )
            await audit(
                connection,
                current.org_id,
                current.member_id,
                "lead_form.published",
                team_id,
            )
            return {"revision": revision, "version": body.version + 1}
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
        await sync_definitions(
            connection,
            current.org_id,
            current.member_id,
            definition,
            body.option_mappings,
            body.retire,
        )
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
async def discard_draft(
    body: FormVersionInput,
    request: Request,
    user: User,
    team_id: UUID | None = Query(None),
):
    async with access(request, user, "settings.manage") as (connection, current):
        if team_id is not None:
            if not await connection.scalar(
                text(
                    "SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team AND is_active"
                ),
                {"org": current.org_id, "team": team_id},
            ):
                raise AccessError(404, "team_not_found")
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT version FROM crm.team_lead_form_drafts WHERE org_id=:org AND team_id=:team FOR UPDATE"
                        ),
                        {"org": current.org_id, "team": team_id},
                    )
                )
                .mappings()
                .first()
            )
            if not row or row["version"] != body.version:
                raise AccessError(409, "lead_form_version_conflict")
            published_revision = await connection.scalar(
                text(
                    "SELECT published_revision FROM crm.team_lead_form_drafts "
                    "WHERE org_id=:org AND team_id=:team"
                ),
                {"org": current.org_id, "team": team_id},
            )
            published = await current_form(
                connection,
                current.org_id,
                team_id=team_id if published_revision else None,
                revision=published_revision or None,
            )
            definition = LeadFormSchema.model_validate(published["definition"])
            for section in definition.sections:
                section.team_ids = []
            await connection.execute(
                text(
                    "UPDATE crm.team_lead_form_drafts SET definition=CAST(:definition AS jsonb),version=version+1,updated_at=now() WHERE org_id=:org AND team_id=:team"
                ),
                {
                    "org": current.org_id,
                    "team": team_id,
                    "definition": definition.model_dump_json(),
                },
            )
            await audit(
                connection,
                current.org_id,
                current.member_id,
                "lead_form.draft_discarded",
                team_id,
            )
            return {"version": body.version + 1}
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
    connection,
    org_id,
    request: Request,
    values: dict,
    previous: dict | None = None,
    team_id: UUID | None = None,
    revision: int | None = None,
    form_team_id: UUID | None = None,
    require_fields: bool = True,
):
    scope_team_id = form_team_id if revision is not None else team_id
    published = await current_form(
        connection, org_id, lock=True, team_id=scope_team_id, revision=revision
    )
    revision = request.headers.get("X-Lead-Form-Revision")
    if revision is not None and revision != str(published["revision"]):
        raise AccessError(409, "lead_form_revision_conflict")
    form_team_id = published.get("form_team_id")
    if not published["revision"]:
        return {"revision": published["revision"], "form_team_id": form_team_id}
    definition = LeadFormSchema.model_validate(published["definition"])
    by_key = {f"{field.source}:{field.key}": field for field in definition.fields}
    visible_sections = [
        section
        for section in definition.sections
        if not section.team_ids or team_id in section.team_ids
    ]
    visible_keys = {key for section in visible_sections for key in section.fields}
    while True:
        invalid = {
            key
            for key in visible_keys
            if by_key[key].visible_when
            and by_key[key].visible_when.field not in visible_keys
        }
        if not invalid:
            break
        visible_keys -= invalid
    for key, field in by_key.items():
        if key in visible_keys:
            continue
        value = field_value(key, values)
        old_value = field_value(key, previous) if previous is not None else None
        if (previous is None and answered(value)) or (
            previous is not None and value != old_value
        ):
            raise AccessError(403, "form_section_team_access_required")
    changed_sections = {
        section.id
        for section in visible_sections
        if previous is None
        or any(
            field_value(key, values) != field_value(key, previous)
            for key in section.fields
        )
    }
    for section in visible_sections:
        for key in section.fields:
            if key not in visible_keys:
                continue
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
                require_fields
                and section.id in changed_sections
                and field.required
                and field_visible(field, by_key, values)
                and not answered(value)
            ):
                raise AccessError(422, "lead_form_required_fields_missing")
    return {"revision": published["revision"], "form_team_id": form_team_id}


async def require_unmanaged_form(connection, org_id):
    if await connection.scalar(
        text("SELECT 1 FROM crm.lead_form_drafts WHERE org_id=:org"), {"org": org_id}
    ):
        raise AccessError(409, "lead_form_use_builder")
