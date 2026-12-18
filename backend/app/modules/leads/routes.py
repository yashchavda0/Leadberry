import base64
import binascii
import json
from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field
from sqlalchemy import text

from ...core.database import tenant_transaction
from ..identity.dependencies import User, identity
from ..identity.schemas import Input
from ..identity.service import AccessError, Principal, audit
from .filters import LeadFilters, filter_conditions, lead_filters
from .form_schema import FormField, LeadFormSchema, field_visible, validate_answer
from .forms import current_form, form_for_team, validate_form_answers
from .queries import JOINS, access, fields, lead_payload, page_duplicate_matches, visibility
from .section_access import (
    accessible_team_id,
    protect_section_update,
    restrict_lead_rows,
)
from .schemas import (
    LeadAssignmentInput,
    LeadCreateInput,
    LeadInput,
    LeadStatusChange,
    LeadUpdate,
    VersionInput,
)
from .configuration import BUILTIN_FIELDS
from .matching import classify_contact, queue_enquiry_review, record_new_enquiry

router = APIRouter(prefix="/api/v1", tags=["Leads"])


class BulkAssignmentInput(Input):
    mode: Literal["team", "user", "round_robin"]
    team_id: UUID | None = None
    assigned_membership_id: UUID | None = None
    expected_count: int = Field(ge=0)


class SelectedLead(Input):
    id: UUID
    row_version: int = Field(ge=1)


class SelectedTeamAssignment(Input):
    team_id: UUID
    leads: list[SelectedLead] = Field(min_length=1, max_length=1000)


def require_share_manager(user: Principal) -> None:
    required = {"leads.view", "leads.share", "users.manage"}
    if not required.issubset(user.permissions):
        raise AccessError(403, "permission_denied")


def encode_cursor(row) -> str:
    return base64.urlsafe_b64encode(
        f"{row['received_at'].isoformat()}|{row['id']}".encode()
    ).decode()


def decode_cursor(value: str) -> tuple[datetime, UUID]:
    try:
        moment, identity = (
            base64.b64decode(value, altchars=b"-_", validate=True).decode().split("|")
        )
        parsed = datetime.fromisoformat(moment)
        if parsed.tzinfo is None:
            raise ValueError("Timezone required")
        return parsed, UUID(identity)
    except (ValueError, UnicodeError, binascii.Error):
        raise AccessError(422, "invalid_cursor") from None


async def get_lead(connection, user: Principal, lead_id: UUID):
    row = (
        (
            await connection.execute(
                text(
                    f"SELECT {fields(user)} {JOINS} WHERE l.org_id=:org AND l.id=:id AND {visibility(user)}"
                ),
                {"org": user.org_id, "id": lead_id, "member": user.member_id},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise AccessError(404, "lead_not_found")
    restricted = await restrict_lead_rows(connection, user, [row])
    return lead_payload(restricted[0])


async def validate_references(connection, user: Principal, body: LeadInput) -> UUID:
    status = body.status_id or await connection.scalar(
        text(
            "SELECT id FROM crm.lead_statuses WHERE org_id=:org AND is_active AND is_default"
        ),
        {"org": user.org_id},
    )
    if not await connection.scalar(
        text(
            "SELECT 1 FROM crm.lead_statuses WHERE org_id=:org AND id=:id AND is_active"
        ),
        {"org": user.org_id, "id": status},
    ):
        raise AccessError(422, "invalid_status")
    await validate_assignment_references(connection, user, body)
    return status


async def validate_assignment_references(
    connection, user: Principal, body: LeadInput | LeadAssignmentInput
) -> None:
    if body.assigned_membership_id is not None:
        if not await connection.scalar(
            text(
                "SELECT 1 FROM crm.organization_memberships WHERE org_id=:org AND id=:id AND status='active'"
            ),
            {"org": user.org_id, "id": body.assigned_membership_id},
        ):
            raise AccessError(422, "invalid_assignee")
    if body.team_id is not None:
        if not await connection.scalar(
            text("SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:id AND is_active"),
            {"org": user.org_id, "id": body.team_id},
        ):
            raise AccessError(422, "invalid_team")


def has_value(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    return True


async def validate_custom_field_values(
    connection,
    org_id: UUID,
    values: dict,
    previous: dict | None = None,
    team_id: UUID | None = None,
) -> None:
    definitions = (
        (
            await connection.execute(
                text(
                    (
                        "SELECT field_key,label,field_type,options FROM crm.team_lead_custom_fields "
                        "WHERE org_id=:org AND team_id=:team AND is_active"
                        if team_id is not None
                        else "SELECT field_key,label,field_type,options FROM crm.lead_custom_fields "
                        "WHERE org_id=:org AND is_active"
                    )
                ),
                {"org": org_id, **({"team": team_id} if team_id is not None else {})},
            )
        )
        .mappings()
        .all()
    )
    by_key = {row["field_key"]: row for row in definitions}
    for key, value in values.items():
        definition = by_key.get(key)
        if definition is None:
            if previous is not None and previous.get(key) == value:
                continue
            raise AccessError(422, "unknown_custom_field")
        if value is None:
            continue
        try:
            field = FormField(
                source="custom",
                key=key,
                label=definition["label"],
                field_type=definition["field_type"],
                options=definition["options"],
            )
            validate_answer(field, value)
        except ValueError:
            raise AccessError(422, "invalid_custom_field_value") from None


async def apply_status_rules(
    connection,
    org_id: UUID,
    status_id: UUID,
    values: dict,
    previous_status_id: UUID | None,
    previous_values: dict | None = None,
) -> None:
    entering = previous_status_id != status_id
    rule = None
    if entering:
        rule = (
            (
                await connection.execute(
                    text(
                        "SELECT tag_on_entry,auto_assign,round_robin_cursor FROM crm.lead_status_rules "
                        "WHERE org_id=:org AND status_id=:status FOR UPDATE"
                    ),
                    {"org": org_id, "status": status_id},
                )
            )
            .mappings()
            .first()
        )
        if rule and rule["tag_on_entry"]:
            tags = values.setdefault("tags", [])
            if rule["tag_on_entry"] not in tags:
                if len(tags) >= 20:
                    raise AccessError(422, "status_tag_limit_reached")
                tags.append(rule["tag_on_entry"])
    required = (
        (
            await connection.execute(
                text(
                    "SELECT field_key FROM crm.lead_status_required_fields WHERE org_id=:org AND status_id=:status"
                ),
                {"org": org_id, "status": status_id},
            )
        )
        .scalars()
        .all()
    )
    custom = values.get("custom_fields") or {}
    previous_custom = (previous_values or {}).get("custom_fields") or {}
    missing = [
        key
        for key in required
        if not has_value(values.get(key) if key in BUILTIN_FIELDS else custom.get(key))
        and (
            entering
            or previous_values is None
            or has_value(
                previous_values.get(key)
                if key in BUILTIN_FIELDS
                else previous_custom.get(key)
            )
        )
    ]
    if missing:
        raise AccessError(422, "lead_required_fields_missing")
    if not entering or rule is None:
        return
    if not rule["auto_assign"]:
        return
    eligible = (
        (
            await connection.execute(
                text(
                    "SELECT rm.membership_id FROM crm.lead_status_rule_members rm "
                    "JOIN crm.organization_memberships m ON m.org_id=rm.org_id AND m.id=rm.membership_id "
                    "WHERE rm.org_id=:org AND rm.status_id=:status AND m.status='active' "
                    "AND (NOT EXISTS(SELECT 1 FROM crm.lead_status_rule_roles rr WHERE rr.org_id=rm.org_id AND rr.status_id=rm.status_id) "
                    "OR EXISTS(SELECT 1 FROM crm.membership_roles mr "
                    "JOIN crm.roles r ON r.org_id=mr.org_id AND r.id=mr.role_id AND r.is_active "
                    "JOIN crm.lead_status_rule_roles rr ON rr.org_id=mr.org_id AND rr.role_id=mr.role_id "
                    "WHERE mr.org_id=rm.org_id AND mr.membership_id=rm.membership_id AND rr.status_id=rm.status_id)) "
                    "ORDER BY rm.position,rm.membership_id"
                ),
                {"org": org_id, "status": status_id},
            )
        )
        .scalars()
        .all()
    )
    if not eligible:
        raise AccessError(409, "status_assignment_pool_empty")
    cursor = rule["round_robin_cursor"] % len(eligible)
    values["assigned_membership_id"] = eligible[cursor]
    await connection.execute(
        text(
            "UPDATE crm.lead_status_rules SET round_robin_cursor=round_robin_cursor+1,updated_at=now() "
            "WHERE org_id=:org AND status_id=:status"
        ),
        {"org": org_id, "status": status_id},
    )


@router.get("/leads")
async def list_leads(
    request: Request,
    user: User,
    filters: Annotated[LeadFilters, Depends(lead_filters)],
    limit: int = Query(25, ge=1, le=100),
    after: str | None = Query(None, max_length=200),
    offset: int = Query(0, ge=0, le=2147483647),
):
    if after and offset:
        raise AccessError(422, "lead_pagination_conflict")
    cursor = decode_cursor(after) if after else None
    async with access(request, user, "leads.view") as (connection, current):
        conditions, parameters = filter_conditions(current, filters)
        total = (
            await connection.scalar(
                text(f"SELECT count(*) {JOINS} WHERE {' AND '.join(conditions)}"),
                parameters,
            )
            if cursor is None and offset == 0
            else None
        )
        parameters.update(limit=limit + 1, offset=offset)
        if cursor:
            conditions.append("(l.received_at,l.id)<(:moment,:id)")
            parameters.update(moment=cursor[0], id=cursor[1])
        pii = "leads.pii.view" in current.permissions
        contact_keys = (
            ",crm.repeat_phone_key({alias}.phone) AS match_phone,"
            "NULLIF(lower(btrim({alias}.email)), '') AS match_email"
            if pii else ""
        )
        matches = page_duplicate_matches(pii)
        rows = (
            (
                await connection.execute(
                    text(
                        "WITH lead_page AS MATERIALIZED ("
                        "SELECT l.org_id,l.id,COALESCE(l.copy_group_id,l.id) AS match_copy"
                        f"{contact_keys.format(alias='l')} {JOINS} WHERE {' AND '.join(conditions)} "
                        "ORDER BY l.received_at DESC,l.id DESC LIMIT :limit OFFSET :offset), "
                        "candidates AS MATERIALIZED ("
                        "SELECT duplicate.id,COALESCE(duplicate.copy_group_id,duplicate.id) AS match_copy"
                        f"{contact_keys.format(alias='duplicate')} FROM crm.leads duplicate "
                        "WHERE duplicate.org_id=:org AND duplicate.archived_at IS NULL AND "
                        f"{visibility(current).replace('l.', 'duplicate.')}), "
                        f"matches AS ({matches}), "
                        "duplicate_counts AS (SELECT lead_id,count(*) AS total FROM matches GROUP BY lead_id) "
                        f"SELECT {fields(current, 'COALESCE(duplicate_counts.total,0)')} {JOINS} "
                        "JOIN lead_page page ON page.org_id=l.org_id AND page.id=l.id "
                        "LEFT JOIN duplicate_counts ON duplicate_counts.lead_id=l.id "
                        "ORDER BY l.received_at DESC,l.id DESC"
                    ),
                    parameters,
                )
            )
            .mappings()
            .all()
        )
        restricted_rows = await restrict_lead_rows(connection, current, rows[:limit])
        return {
            "data": [lead_payload(row) for row in restricted_rows],
            "next_cursor": (
                encode_cursor(rows[limit - 1]) if len(rows) > limit else None
            ),
            "total": total,
        }


@router.get("/leads/options")
async def lead_options(request: Request, user: User):
    async with access(request, user, "leads.view") as (connection, current):
        statuses = (
            (
                await connection.execute(
                    text(
                        "SELECT s.id,s.name,s.color,s.category AS type,s.is_default, "
                        "COALESCE((SELECT array_agg(r.field_key ORDER BY r.field_key) FROM crm.lead_status_required_fields r "
                        "WHERE r.org_id=s.org_id AND r.status_id=s.id),ARRAY[]::text[]) AS required_fields "
                        "FROM crm.lead_statuses s WHERE s.org_id=:org AND s.is_active ORDER BY s.position,s.name"
                    ),
                    {"org": current.org_id},
                )
            )
            .mappings()
            .all()
        )
        custom_fields = (
            (
                await connection.execute(
                    text(
                        "SELECT field_key,label,field_type,options,position,is_active FROM crm.lead_custom_fields "
                        "WHERE org_id=:org AND is_active ORDER BY position,label"
                    ),
                    {"org": current.org_id},
                )
            )
            .mappings()
            .all()
        )
        sources = (
            (
                await connection.execute(
                    text(
                        "SELECT DISTINCT source_provider FROM crm.leads WHERE org_id=:org ORDER BY source_provider"
                    ),
                    {"org": current.org_id},
                )
            )
            .scalars()
            .all()
        )
        accounts = (
            (
                await connection.execute(
                    text(
                        "SELECT id,name FROM crm.marketplace_accounts WHERE org_id=:org AND status<>'retired' ORDER BY name,id"
                    ),
                    {"org": current.org_id},
                )
            )
            .mappings()
            .all()
        )
        return {
            "statuses": [dict(row) for row in statuses],
            "custom_fields": [dict(row) for row in custom_fields],
            "sources": list(sources),
            "accounts": [dict(row) for row in accounts],
        }


@router.get("/leads/assignees")
async def assignees(
    request: Request,
    user: User,
    limit: int = Query(25, ge=1, le=100),
    after: UUID | None = None,
    q: str = Query("", max_length=200),
):
    async with access(request, user, "leads.assign") as (connection, current):
        rows = (
            (
                await connection.execute(
                    text(
                        "SELECT id,display_name,status FROM crm.organization_memberships WHERE org_id=:org AND status='active' "
                        "AND strpos(lower(display_name),lower(:q))>0 "
                        "AND (CAST(:after AS uuid) IS NULL OR id>:after) ORDER BY id LIMIT :limit"
                    ),
                    {
                        "org": current.org_id,
                        "after": after,
                        "limit": limit + 1,
                        "q": q.strip(),
                    },
                )
            )
            .mappings()
            .all()
        )
        return {
            "data": [dict(row) for row in rows[:limit]],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        }


@router.get("/leads/shareable-users")
async def shareable_users(
    request: Request,
    user: User,
    limit: int = Query(25, ge=1, le=100),
    after: UUID | None = None,
    q: str = Query("", max_length=200),
):
    async with access(request, user, "leads.share") as (connection, current):
        require_share_manager(current)
        async with tenant_transaction(
            identity(request).engine, current.org_id, current.member_id
        ) as identity_connection:
            rows = (
                (
                    await identity_connection.execute(
                        text(
                            "SELECT m.id,m.display_name,m.status,u.email FROM crm.organization_memberships m "
                            "JOIN crm.app_users u ON u.id=m.user_id "
                            "WHERE m.org_id=:org AND m.status='active' "
                            "AND (strpos(lower(m.display_name),lower(:q))>0 OR strpos(lower(u.email),lower(:q))>0) "
                            "AND (CAST(:after AS uuid) IS NULL OR m.id>:after) ORDER BY m.id LIMIT :limit"
                        ),
                        {
                            "org": current.org_id,
                            "after": after,
                            "limit": limit + 1,
                            "q": q.strip(),
                        },
                    )
                )
                .mappings()
                .all()
            )
        return {
            "data": [dict(row) for row in rows[:limit]],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
        }


@router.post("/leads/bulk-assignment/selected")
async def assign_selected_team(
    body: SelectedTeamAssignment, request: Request, user: User
):
    async with access(request, user, "leads.assign") as (connection, current):
        if "leads.view" not in current.permissions or current.data_scope != "all":
            raise AccessError(403, "permission_denied")
        versions = {lead.id: lead.row_version for lead in body.leads}
        if len(versions) != len(body.leads):
            raise AccessError(422, "invalid_selection")
        team = await connection.scalar(
            text(
                "SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team AND is_active"
            ),
            {"org": current.org_id, "team": body.team_id},
        )
        if not team:
            raise AccessError(422, "invalid_team")
        rows = (
            (
                await connection.execute(
                    text(
                        "SELECT id,row_version,archived_at FROM crm.leads WHERE org_id=:org AND id=ANY(:ids) ORDER BY id FOR UPDATE"
                    ),
                    {"org": current.org_id, "ids": list(versions)},
                )
            )
            .mappings()
            .all()
        )
        if len(rows) != len(versions) or any(
            row["archived_at"] is not None or row["row_version"] != versions[row["id"]]
            for row in rows
        ):
            raise AccessError(409, "bulk_assignment_selection_changed")
        await connection.execute(
            text(
                "UPDATE crm.leads SET team_id=:team,row_version=row_version+1,updated_at=now() WHERE org_id=:org AND id=ANY(:ids)"
            ),
            {"org": current.org_id, "ids": list(versions), "team": body.team_id},
        )
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead.bulk_assigned",
            body.team_id,
        )
        return {"count": len(rows)}


@router.get("/leads/bulk-assignment/unassigned")
async def unassigned_count(request: Request, user: User):
    async with access(request, user, "leads.assign") as (connection, current):
        if "leads.view" not in current.permissions or current.data_scope != "all":
            raise AccessError(403, "permission_denied")
        count = await connection.scalar(
            text(
                "SELECT count(*) FROM crm.leads WHERE org_id=:org AND archived_at IS NULL AND assigned_membership_id IS NULL"
            ),
            {"org": current.org_id},
        )
        return {"count": count}


@router.post("/leads/bulk-assignment/unassigned")
async def bulk_assign_unassigned(
    body: BulkAssignmentInput, request: Request, user: User
):
    async with access(request, user, "leads.assign") as (connection, current):
        if "leads.view" not in current.permissions or current.data_scope != "all":
            raise AccessError(403, "permission_denied")
        if body.mode in ("team", "round_robin") and not body.team_id:
            raise AccessError(422, "invalid_team")
        if body.mode == "user" and not body.assigned_membership_id:
            raise AccessError(422, "invalid_assignee")
        if body.mode != "user" and body.assigned_membership_id:
            raise AccessError(422, "invalid_assignee")
        await validate_assignment_references(connection, current, body)
        members = []
        if body.mode == "round_robin":
            members = list(
                (
                    await connection.scalars(
                        text(
                            "SELECT m.id FROM crm.team_memberships tm "
                            "JOIN crm.organization_memberships m ON m.org_id=tm.org_id AND m.id=tm.membership_id "
                            "WHERE tm.org_id=:org AND tm.team_id=:team AND m.status='active' AND (m.is_owner OR COALESCE("
                            "(SELECT x.allowed AND p.is_delegable FROM crm.membership_permission_overrides x "
                            "JOIN crm.permissions p ON p.code=x.permission_code WHERE x.org_id=m.org_id AND x.membership_id=m.id AND x.permission_code='leads.view'),"
                            "EXISTS(SELECT 1 FROM crm.membership_roles mr JOIN crm.roles r ON r.org_id=mr.org_id AND r.id=mr.role_id AND r.is_active "
                            "JOIN crm.role_permissions rp ON rp.org_id=r.org_id AND rp.role_id=r.id AND rp.permission_code='leads.view' "
                            "WHERE mr.org_id=m.org_id AND mr.membership_id=m.id))) ORDER BY m.id"
                        ),
                        {"org": current.org_id, "team": body.team_id},
                    )
                ).all()
            )
            if not members:
                raise AccessError(422, "status_assignment_pool_empty")
        rows = (
            await connection.scalars(
                text(
                    "SELECT id FROM crm.leads WHERE org_id=:org AND archived_at IS NULL AND assigned_membership_id IS NULL ORDER BY id FOR UPDATE"
                ),
                {"org": current.org_id},
            )
        ).all()
        if len(rows) != body.expected_count:
            raise AccessError(409, "bulk_assignment_count_changed")
        if rows:
            if body.mode == "round_robin":
                await connection.execute(
                    text(
                        "UPDATE crm.leads l SET assigned_membership_id=(CAST(:members AS uuid[]))[(ranked.position % :member_count + 1)::int],"
                        "team_id=:team,row_version=l.row_version+1,updated_at=now() "
                        "FROM (SELECT id,row_number() OVER (ORDER BY id)-1 AS position FROM crm.leads "
                        "WHERE org_id=:org AND id=ANY(:ids)) ranked "
                        "WHERE l.org_id=:org AND l.id=ranked.id AND l.assigned_membership_id IS NULL"
                    ),
                    {
                        "org": current.org_id,
                        "ids": list(rows),
                        "team": body.team_id,
                        "members": members,
                        "member_count": len(members),
                    },
                )
            else:
                await connection.execute(
                    text(
                        "UPDATE crm.leads SET assigned_membership_id=:assignee,team_id=:team,row_version=row_version+1,updated_at=now() WHERE org_id=:org AND id=ANY(:ids) AND assigned_membership_id IS NULL"
                    ),
                    {
                        "org": current.org_id,
                        "ids": list(rows),
                        "team": body.team_id,
                        "assignee": body.assigned_membership_id,
                    },
                )
            await audit(
                connection,
                current.org_id,
                current.member_id,
                "lead.bulk_assigned",
                None,
            )
        return {"count": len(rows)}


@router.get("/leads/{lead_id}")
async def detail(lead_id: UUID, request: Request, user: User):
    async with access(request, user, "leads.view") as (connection, current):
        return await get_lead(connection, current, lead_id)


@router.get("/leads/{lead_id}/access")
async def lead_access(lead_id: UUID, request: Request, user: User):
    async with access(request, user, "leads.share") as (connection, current):
        require_share_manager(current)
        await get_lead(connection, current, lead_id)
        rows = (
            (
                await connection.execute(
                    text(
                        "SELECT m.id,m.display_name,m.status FROM crm.lead_access_grants g "
                        "JOIN crm.organization_memberships m ON m.org_id=g.org_id AND m.id=g.membership_id "
                        "WHERE g.org_id=:org AND g.lead_id=:lead ORDER BY m.display_name,m.id"
                    ),
                    {"org": current.org_id, "lead": lead_id},
                )
            )
            .mappings()
            .all()
        )
        if not rows:
            return {"data": []}
        async with tenant_transaction(
            identity(request).engine, current.org_id, current.member_id
        ) as identity_connection:
            emails = (
                (
                    await identity_connection.execute(
                        text(
                            "SELECT m.id,u.email FROM crm.organization_memberships m "
                            "JOIN crm.app_users u ON u.id=m.user_id "
                            "WHERE m.org_id=:org AND m.id=ANY(CAST(:members AS uuid[]))"
                        ),
                        {"org": current.org_id, "members": [row["id"] for row in rows]},
                    )
                )
                .mappings()
                .all()
            )
        email_by_id = {row["id"]: row["email"] for row in emails}
        return {
            "data": [{**dict(row), "email": email_by_id.get(row["id"])} for row in rows]
        }


@router.put("/leads/{lead_id}/access/{membership_id}")
async def grant_lead_access(
    lead_id: UUID, membership_id: UUID, request: Request, user: User
):
    async with access(request, user, "leads.share") as (connection, current):
        require_share_manager(current)
        await get_lead(connection, current, lead_id)
        active_member = await connection.scalar(
            text(
                "SELECT 1 FROM crm.organization_memberships "
                "WHERE org_id=:org AND id=:member AND status='active'"
            ),
            {"org": current.org_id, "member": membership_id},
        )
        if not active_member:
            raise AccessError(404, "membership_not_found")
        await connection.execute(
            text(
                "INSERT INTO crm.lead_access_grants(org_id,lead_id,membership_id,granted_by) "
                "VALUES(:org,:lead,:member,:actor) ON CONFLICT DO NOTHING"
            ),
            {
                "org": current.org_id,
                "lead": lead_id,
                "member": membership_id,
                "actor": current.member_id,
            },
        )
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead.access_granted",
            lead_id,
        )
        return {"lead_id": lead_id, "membership_id": membership_id}


@router.delete("/leads/{lead_id}/access/{membership_id}")
async def revoke_lead_access(
    lead_id: UUID, membership_id: UUID, request: Request, user: User
):
    async with access(request, user, "leads.share") as (connection, current):
        require_share_manager(current)
        await get_lead(connection, current, lead_id)
        await connection.execute(
            text(
                "DELETE FROM crm.lead_access_grants "
                "WHERE org_id=:org AND lead_id=:lead AND membership_id=:member"
            ),
            {"org": current.org_id, "lead": lead_id, "member": membership_id},
        )
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead.access_revoked",
            lead_id,
        )
        return {"lead_id": lead_id, "membership_id": membership_id}


@router.get("/leads/{lead_id}/status-history")
async def status_history(lead_id: UUID, request: Request, user: User):
    async with access(request, user, "leads.view") as (connection, current):
        await get_lead(connection, current, lead_id)
        rows = (
            (
                await connection.execute(
                    text(
                        "SELECT h.id,h.from_status,h.to_status,"
                        "CASE WHEN :can_view_pii THEN h.note ELSE NULL END AS note,"
                        "h.actor_name,h.created_at "
                        "FROM crm.lead_status_history h "
                        "WHERE h.org_id=:org AND h.lead_id=:id "
                        "ORDER BY h.created_at DESC,h.id DESC LIMIT 100"
                    ),
                    {
                        "org": current.org_id,
                        "id": lead_id,
                        "can_view_pii": "leads.pii.view" in current.permissions,
                    },
                )
            )
            .mappings()
            .all()
        )
        return {"data": [dict(row) for row in rows]}


@router.get("/leads/{lead_id}/related")
async def related_leads(
    lead_id: UUID,
    request: Request,
    user: User,
    limit: int = Query(25, ge=1, le=100),
    after: UUID | None = None,
):
    async with access(request, user, "leads.view") as (connection, current):
        lead = await get_lead(connection, current, lead_id)
        pii = "leads.pii.view" in current.permissions
        rows = (
            (
                await connection.execute(
                    text(
                        "SELECT l.id,l.name,l.company,l.city,l.state,l.tags,"
                        + (
                            "l.phone,l.email,l.address,l.product,l.enquiry,l.custom_fields,"
                            if pii
                            else "NULL::text AS phone,NULL::text AS email,NULL::text AS address,l.product,NULL::text AS enquiry,'{}'::jsonb AS custom_fields,"
                        )
                        + "l.team_id,l.form_team_id,l.form_revision,"
                        "l.source_provider,a.name AS source_account_name,l.received_at,l.archived_at,"
                        "l.status_changed_at,s.name AS status,s.color AS status_color,"
                        "m.display_name AS assignee, "
                        "(COALESCE(l.copy_group_id,l.id)=(SELECT COALESCE(source.copy_group_id,source.id) "
                        "FROM crm.leads source WHERE source.org_id=:org AND source.id=:id)) AS copy_match, "
                        "(:pii AND length(crm.repeat_phone_key(:phone)) BETWEEN 7 AND 15 AND "
                        "crm.repeat_phone_key(l.phone)=crm.repeat_phone_key(:phone)) AS phone_match, "
                        "(:pii AND NULLIF(lower(btrim(:email)),'') IS NOT NULL AND "
                        "lower(btrim(l.email))=lower(btrim(:email))) AS email_match "
                        f"{JOINS} WHERE l.org_id=:org AND l.id<>:id AND {visibility(current)} "
                        "AND (CAST(:after AS uuid) IS NULL OR l.id>:after) AND ("
                        "COALESCE(l.copy_group_id,l.id)=(SELECT COALESCE(source.copy_group_id,source.id) "
                        "FROM crm.leads source WHERE source.org_id=:org AND source.id=:id) OR "
                        "(:pii AND length(crm.repeat_phone_key(:phone)) BETWEEN 7 AND 15 AND "
                        "crm.repeat_phone_key(l.phone)=crm.repeat_phone_key(:phone)) OR "
                        "(:pii AND NULLIF(lower(btrim(:email)),'') IS NOT NULL AND "
                        "lower(btrim(l.email))=lower(btrim(:email)))) ORDER BY l.id LIMIT :limit"
                    ),
                    {
                        "org": current.org_id,
                        "id": lead_id,
                        "member": current.member_id,
                        "pii": pii,
                        "phone": lead["phone"] or "",
                        "email": lead["email"] or "",
                        "after": after,
                        "limit": limit + 1,
                    },
                )
            )
            .mappings()
            .all()
        )
        definitions = {}
        protected = await restrict_lead_rows(connection, current, rows[:limit], definitions)
        field_maps = {}
        for row in protected:
            if row["form_team_id"] != lead["form_team_id"]:
                row["custom_fields"] = {}
            elif row["custom_fields"]:
                revision_key = (row["form_team_id"], int(row["form_revision"] or 0))
                if revision_key not in field_maps:
                    field_maps[revision_key] = {f"{field.source}:{field.key}": field for field in definitions[revision_key].fields}
                by_key = field_maps[revision_key]
                row["custom_fields"] = {
                    key: value for key, value in row["custom_fields"].items()
                    if f"custom:{key}" in by_key and field_visible(by_key[f"custom:{key}"], by_key, row)
                }
        return {
            "data": [
                {
                    key: value
                    for key, value in row.items()
                    if key not in {"team_id", "form_team_id", "form_revision", "city", "state", "tags", "address"}
                }
                for row in protected
            ],
            "next_cursor": str(rows[limit - 1]["id"]) if len(rows) > limit else None,
        }


@router.get("/leads/{lead_id}/enquiries")
async def lead_enquiries(lead_id: UUID, request: Request, user: User):
    async with access(request, user, "leads.view") as (connection, current):
        lead = await get_lead(connection, current, lead_id)
        rows = (
            (
                await connection.execute(
                    text("""
                          SELECT id,product,enquiry,source_provider,
                              received_at,created_at,reviewed_at,reviewed_by,
                              answers,form_team_id,form_revision,team_id
                    FROM crm.lead_enquiries
                    WHERE org_id=:org AND lead_id=:lead
                    ORDER BY received_at DESC,created_at DESC,id DESC
                    LIMIT 100
                """),
                    {"org": current.org_id, "lead": lead_id},
                )
            )
            .mappings()
            .all()
        )
        pii = "leads.pii.view" in current.permissions
        protected = await restrict_lead_rows(
            connection,
            current,
            [
                {
                    **dict(row),
                    "team_id": (
                        row["team_id"] if row["form_revision"] else lead["team_id"]
                    ),
                    "form_team_id": (
                        row["form_team_id"]
                        if row["form_revision"]
                        else lead["form_team_id"]
                    ),
                    "form_revision": row["form_revision"] or lead["form_revision"],
                }
                for row in rows
            ],
        )
        selections = {}
        if pii:
            selected_rows = (
                (
                    await connection.execute(
                        text(
                            "SELECT form_scope,field_key FROM crm.enquiry_display_fields WHERE org_id=:org"
                        ),
                        {"org": current.org_id},
                    )
                )
                .mappings()
                .all()
            )
            for selected in selected_rows:
                selections.setdefault(selected["form_scope"], set()).add(
                    selected["field_key"]
                )
        definitions = {}
        display_rows = []
        for row, safe in zip(rows, protected):
            snapshot = row["answers"]
            revision = row["form_revision"]
            form_team = row["form_team_id"]
            team = row["team_id"]
            display = []
            available = snapshot is not None and revision is not None and revision > 0
            scope = str(form_team) if form_team else "organization"
            if pii and available and selections.get(scope):
                cache_key = (form_team, revision, team)
                if cache_key not in definitions:
                    access_team = await accessible_team_id(
                        connection, current, form_team or team
                    )
                    if form_team is not None and access_team is None:
                        definitions[cache_key] = []
                    else:
                        try:
                            form = await current_form(
                                connection,
                                current.org_id,
                                team_id=form_team,
                                revision=revision,
                            )
                            filtered = form_for_team(form["definition"], access_team)
                            definition = LeadFormSchema.model_validate(
                                form["definition"]
                            )
                            by_key = {
                                f"{field.source}:{field.key}": field
                                for field in definition.fields
                            }
                            definitions[cache_key] = (filtered["fields"], by_key)
                        except AccessError as error:
                            if error.code != "lead_form_revision_unavailable":
                                raise
                            definitions[cache_key] = ([], {})
                custom = snapshot.get("custom_fields") or {}
                fields, by_key = (
                    definitions[cache_key] if definitions[cache_key] else ([], {})
                )
                for field in fields:
                    if (
                        field["source"] == "custom"
                        and field["key"] in selections[scope]
                        and field_visible(
                            by_key[f"custom:{field['key']}"], by_key, snapshot
                        )
                    ):
                        display.append(
                            {
                                "key": field["key"],
                                "label": field["label"],
                                "value": custom.get(field["key"]),
                            }
                        )
            display_rows.append(
                {
                    **{
                        key: value
                        for key, value in row.items()
                        if key
                        not in {"answers", "form_team_id", "form_revision", "team_id"}
                    },
                    "product": safe["product"],
                    "enquiry": safe["enquiry"] if pii else None,
                    "custom_fields": display,
                    "snapshot_available": available,
                }
            )
        return {"data": display_rows}


@router.post("/leads/{lead_id}/enquiries", status_code=201)
async def create_office_enquiry(
    lead_id: UUID, body: LeadInput, request: Request, user: User
):
    async with access(request, user, "leads.create") as (connection, current):
        if "leads.view" not in current.permissions:
            raise AccessError(403, "permission_denied")
        lead = await get_lead(connection, current, lead_id)
        if lead["archived_at"]:
            raise AccessError(409, "lead_archived")
        team_id = lead["team_id"]
        if team_id is not None and not await accessible_team_id(
            connection, current, team_id
        ):
            raise AccessError(403, "team_form_access_required")
        if "leads.pii.view" not in current.permissions and any(
            (body.phone, body.email, body.address, body.enquiry, body.custom_fields)
        ):
            raise AccessError(403, "pii_permission_required")
        if request.headers.get("X-Lead-Form-Revision") is None:
            raise AccessError(409, "lead_form_revision_conflict")
        values = body.model_dump(mode="json")
        form_context = await validate_form_answers(
            connection, current.org_id, request, values, team_id=team_id
        )
        await validate_custom_field_values(
            connection,
            current.org_id,
            values["custom_fields"],
            team_id=form_context["form_team_id"],
        )
        enquiry_id = await record_new_enquiry(
            connection,
            current.org_id,
            lead_id,
            product=body.product,
            enquiry=body.enquiry,
            source_provider="office_visit",
            answers=body.model_dump(mode="json", exclude_unset=True),
            form_team_id=form_context["form_team_id"],
            form_revision=form_context["revision"],
            team_id=team_id,
        )
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead.office_enquiry_created",
            lead_id,
        )
        return {
            "id": str(lead_id),
            "created": False,
            "returning": True,
            "enquiry_id": str(enquiry_id),
        }


@router.post("/leads/{lead_id}/enquiries/{enquiry_id}/review")
async def review_lead_enquiry(
    lead_id: UUID, enquiry_id: UUID, request: Request, user: User
):
    async with access(request, user, "leads.edit") as (connection, current):
        if "leads.view" not in current.permissions:
            raise AccessError(403, "permission_denied")
        await get_lead(connection, current, lead_id)
        updated = await connection.scalar(
            text("""
                UPDATE crm.lead_enquiries
                SET reviewed_at=COALESCE(reviewed_at,now()),reviewed_by=:member
                WHERE org_id=:org AND lead_id=:lead AND id=:enquiry
                RETURNING id
            """),
            {
                "org": current.org_id,
                "member": current.member_id,
                "lead": lead_id,
                "enquiry": enquiry_id,
            },
        )
        if not updated:
            raise AccessError(404, "lead_enquiry_not_found")
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead.enquiry_reviewed",
            lead_id,
        )
        return {"id": str(updated), "reviewed": True}


@router.post("/leads/{lead_id}/status")
async def change_status(
    lead_id: UUID, body: LeadStatusChange, request: Request, user: User
):
    async with access(request, user, "leads.edit") as (connection, current):
        if "leads.view" not in current.permissions:
            raise AccessError(403, "permission_denied")
        lead = (
            (
                await connection.execute(
                    text(
                        "SELECT l.*,s.name AS previous_status FROM crm.leads l "
                        "JOIN crm.lead_statuses s ON s.org_id=l.org_id AND s.id=l.status_id "
                        "WHERE l.org_id=:org AND l.id=:id AND "
                        f"{visibility(current)} FOR UPDATE OF l"
                    ),
                    {"org": current.org_id, "id": lead_id, "member": current.member_id},
                )
            )
            .mappings()
            .first()
        )
        if lead is None:
            raise AccessError(404, "lead_not_found")
        if lead["archived_at"]:
            raise AccessError(409, "lead_archived")
        if lead["row_version"] != body.row_version:
            raise AccessError(409, "lead_version_conflict")
        if lead["status_id"] == body.status_id:
            raise AccessError(422, "status_unchanged")
        target_status = (
            (
                await connection.execute(
                    text(
                        "SELECT name,category FROM crm.lead_statuses "
                        "WHERE org_id=:org AND id=:id AND is_active"
                    ),
                    {"org": current.org_id, "id": body.status_id},
                )
            )
            .mappings()
            .first()
        )
        if target_status is None:
            raise AccessError(422, "invalid_status")
        values = dict(lead)
        values["tags"] = list(lead["tags"] or [])
        values["custom_fields"] = dict(lead["custom_fields"] or {})
        if "next_follow_up_at" in body.model_fields_set:
            values["next_follow_up_at"] = body.next_follow_up_at
        await apply_status_rules(
            connection,
            current.org_id,
            body.status_id,
            values,
            lead["status_id"],
        )
        updated_version = await connection.scalar(
            text(
                "UPDATE crm.leads l SET status_id=:status,tags=:tags,"
                "assigned_membership_id=:assignee,next_follow_up_at=:next_follow_up_at,"
                "status_changed_at=now(),"
                "row_version=row_version+1,updated_at=now() "
                "WHERE l.org_id=:org AND l.id=:id AND l.row_version=:row_version "
                f"AND {visibility(current)} RETURNING row_version"
            ),
            {
                "org": current.org_id,
                "id": lead_id,
                "member": current.member_id,
                "row_version": body.row_version,
                "status": body.status_id,
                "tags": values["tags"],
                "assignee": values["assigned_membership_id"],
                "next_follow_up_at": values["next_follow_up_at"],
            },
        )
        if updated_version is None:
            raise AccessError(409, "lead_version_conflict")
        actor_name = await connection.scalar(
            text(
                "SELECT display_name FROM crm.organization_memberships "
                "WHERE org_id=:org AND id=:member"
            ),
            {"org": current.org_id, "member": current.member_id},
        )
        await connection.execute(
            text(
                "INSERT INTO crm.lead_status_history "
                "(org_id,id,lead_id,from_status,to_status,note,actor_name) "
                "VALUES(:org,:history_id,:lead,:from_status,:to_status,:note,:actor)"
            ),
            {
                "org": current.org_id,
                "history_id": uuid4(),
                "lead": lead_id,
                "from_status": lead["previous_status"],
                "to_status": target_status["name"],
                "note": body.note,
                "actor": actor_name or "Unknown",
            },
        )
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead.status_changed",
            lead_id,
        )
        return {"id": lead_id, "row_version": updated_version}


@router.post("/leads", status_code=201)
async def create(body: LeadCreateInput, request: Request, user: User):
    async with access(request, user, "leads.create") as (connection, current):
        if "leads.view" not in current.permissions:
            raise AccessError(403, "permission_denied")
        if "leads.pii.view" not in current.permissions and any(
            (body.phone, body.email, body.address, body.enquiry, body.custom_fields)
        ):
            raise AccessError(403, "pii_permission_required")
        if body.team_id and not await accessible_team_id(
            connection, current, body.team_id
        ):
            raise AccessError(403, "team_form_access_required")
        copy_group_id = None
        if body.copy_from_lead_id:
            if request.headers.get("X-Lead-Form-Revision") is None:
                raise AccessError(409, "lead_form_revision_conflict")
            source = await get_lead(connection, current, body.copy_from_lead_id)
            if source["archived_at"]:
                raise AccessError(409, "lead_archived")
            copy_group_id = await connection.scalar(
                text("SELECT COALESCE(copy_group_id,id) FROM crm.leads WHERE org_id=:org AND id=:id"),
                {"org": current.org_id, "id": body.copy_from_lead_id},
            )
            classification = {"kind": "new"}
        else:
            classification = await classify_contact(
                connection, current.org_id, body.phone, str(body.email or "")
            )
        if classification["kind"] in {"match", "review"}:
            form_context = await validate_form_answers(
                connection,
                current.org_id,
                request,
                body.model_dump(exclude={"copy_from_lead_id"}),
                team_id=body.team_id,
                require_fields=False,
            )
        if classification["kind"] == "match":
            enquiry_id = await record_new_enquiry(
                connection,
                current.org_id,
                classification["lead_id"],
                product=body.product,
                enquiry=body.enquiry,
                source_provider=body.source_provider,
                answers=body.model_dump(mode="json", exclude_unset=True),
                form_team_id=form_context["form_team_id"],
                form_revision=form_context["revision"],
                team_id=body.team_id,
            )
            await audit(
                connection,
                current.org_id,
                current.member_id,
                "lead.returning_enquiry_created",
                classification["lead_id"],
            )
            payload = await get_lead(connection, current, classification["lead_id"])
            payload.update(created=False, returning=True, enquiry_id=str(enquiry_id))
            return payload
        if classification["kind"] == "review":
            review_id = await queue_enquiry_review(
                connection,
                current.org_id,
                channel="manual",
                values={
                    **body.model_dump(
                        mode="json",
                        exclude={"status_id", "assigned_membership_id", "team_id"},
                    ),
                    "source_provider": body.source_provider,
                },
                reason=classification["reason"] or "ambiguous",
                lead_id=classification["lead_id"],
                membership_id=current.member_id,
            )
            await audit(
                connection,
                current.org_id,
                current.member_id,
                "lead.returning_enquiry_review",
                review_id,
            )
            return {
                "id": str(review_id),
                "created": False,
                "needs_review": True,
                "review_id": str(review_id),
            }
        if (
            body.assigned_membership_id not in (None, current.member_id)
        ) and "leads.assign" not in current.permissions:
            raise AccessError(403, "assignment_permission_required")
        status = await validate_references(connection, current, body)
        if current.data_scope != "all" and body.assigned_membership_id not in (
            None,
            current.member_id,
        ):
            raise AccessError(403, "assignment_exceeds_scope")
        if (
            current.data_scope != "all"
            and body.team_id
            and not await connection.scalar(
                text(
                    "SELECT 1 FROM crm.team_memberships WHERE org_id=:org AND team_id=:team AND membership_id=:member"
                ),
                {
                    "org": current.org_id,
                    "team": body.team_id,
                    "member": current.member_id,
                },
            )
        ):
            raise AccessError(403, "assignment_exceeds_scope")
        values = body.model_dump(exclude={"copy_from_lead_id"})
        form_context = await validate_form_answers(
            connection, current.org_id, request, values, team_id=body.team_id
        )
        await validate_custom_field_values(
            connection,
            current.org_id,
            values["custom_fields"],
            team_id=form_context["form_team_id"],
        )
        assigned_member = body.assigned_membership_id
        if (
            "leads.assign" not in current.permissions
            or "assigned_membership_id" not in body.model_fields_set
        ):
            assigned_member = current.member_id
        values.update(
            org=current.org_id,
            member=current.member_id,
            status_id=status,
            assigned_membership_id=assigned_member,
            email=str(body.email or ""),
            form_team_id=form_context["form_team_id"],
            form_revision=form_context["revision"],
            copy_group_id=copy_group_id,
        )
        await apply_status_rules(connection, current.org_id, status, values, None)
        values["custom_fields"] = json.dumps(values["custom_fields"])
        lead_id = await connection.scalar(
            text(
                "INSERT INTO crm.leads(org_id,created_by,name,company,phone,email,city,state,address,product,enquiry,"
                "source_provider,status_id,assigned_membership_id,team_id,tags,custom_fields,next_follow_up_at,status_changed_at,form_team_id,form_revision,copy_group_id) "
                "VALUES(:org,:member,:name,:company,:phone,:email,:city,:state,:address,:product,:enquiry,"
                ":source_provider,:status_id,:assigned_membership_id,:team_id,:tags,CAST(:custom_fields AS jsonb),:next_follow_up_at,now(),:form_team_id,:form_revision,:copy_group_id) RETURNING id"
            ),
            values,
        )
        await audit(
            connection, current.org_id, current.member_id, "lead.created", lead_id
        )
        if body.copy_from_lead_id:
            await audit(connection, current.org_id, current.member_id, "lead.copied", lead_id)
        return await get_lead(connection, current, lead_id)


@router.put("/leads/{lead_id}/assignment")
async def assign(
    lead_id: UUID, body: LeadAssignmentInput, request: Request, user: User
):
    async with access(request, user, "leads.assign") as (connection, current):
        if "leads.view" not in current.permissions:
            raise AccessError(403, "permission_denied")
        existing = await get_lead(connection, current, lead_id)
        if existing["archived_at"]:
            raise AccessError(409, "lead_archived")
        await validate_assignment_references(connection, current, body)
        if current.data_scope != "all" and body.assigned_membership_id not in (
            None,
            current.member_id,
        ):
            raise AccessError(403, "assignment_exceeds_scope")
        if (
            current.data_scope != "all"
            and body.team_id
            and not await connection.scalar(
                text(
                    "SELECT 1 FROM crm.team_memberships WHERE org_id=:org AND team_id=:team AND membership_id=:member"
                ),
                {
                    "org": current.org_id,
                    "team": body.team_id,
                    "member": current.member_id,
                },
            )
        ):
            raise AccessError(403, "assignment_exceeds_scope")
        version = await connection.scalar(
            text(
                "UPDATE crm.leads l SET assigned_membership_id=:assignee,team_id=:team,"
                "row_version=row_version+1,updated_at=now() "
                "WHERE l.org_id=:org AND l.id=:id AND l.row_version=:version "
                f"AND {visibility(current)} RETURNING row_version"
            ),
            {
                "org": current.org_id,
                "id": lead_id,
                "member": current.member_id,
                "assignee": body.assigned_membership_id,
                "team": body.team_id,
                "version": body.row_version,
            },
        )
        if version is None:
            raise AccessError(409, "lead_version_conflict")
        await audit(
            connection, current.org_id, current.member_id, "lead.assigned", lead_id
        )
        return {"id": lead_id, "row_version": version}


@router.put("/leads/{lead_id}")
async def replace(lead_id: UUID, body: LeadUpdate, request: Request, user: User):
    async with access(request, user, "leads.edit") as (connection, current):
        if "leads.view" not in current.permissions:
            raise AccessError(403, "permission_denied")
        existing = await get_lead(connection, current, lead_id)
        if existing["archived_at"]:
            raise AccessError(409, "lead_archived")
        if (
            body.assigned_membership_id != existing["assigned_membership_id"]
            or body.team_id != existing["team_id"]
        ) and "leads.assign" not in current.permissions:
            raise AccessError(403, "assignment_permission_required")
        status = await validate_references(connection, current, body)
        values = body.model_dump()
        if "leads.pii.view" not in current.permissions:
            if any(
                (body.phone, body.email, body.address, body.enquiry, body.custom_fields)
            ):
                raise AccessError(403, "pii_permission_required")
            hidden = {"phone", "email", "address", "enquiry", "custom_fields"}
        else:
            hidden = set()
        stored = await protect_section_update(connection, current, existing, values)
        previous_custom = stored["custom_fields"]
        previous_values = {**existing, **stored}
        if "leads.pii.view" not in current.permissions:
            values.update(
                phone=stored["phone"],
                email=stored["email"],
                address=stored["address"],
                enquiry=stored["enquiry"],
                custom_fields=stored["custom_fields"],
            )
        await validate_custom_field_values(
            connection,
            current.org_id,
            values["custom_fields"],
            previous_custom,
            existing["form_team_id"],
        )
        await validate_form_answers(
            connection,
            current.org_id,
            request,
            values,
            previous_values,
            team_id=body.team_id,
            revision=existing["form_revision"],
            form_team_id=existing["form_team_id"],
        )
        await apply_status_rules(
            connection,
            current.org_id,
            status,
            values,
            existing["status_id"],
            previous_values,
        )
        values.update(
            org=current.org_id,
            member=current.member_id,
            id=lead_id,
            status_id=status,
            email=str(values.get("email") or ""),
        )
        values["custom_fields"] = json.dumps(values["custom_fields"])
        if "leads.pii.view" not in current.permissions:
            values.update(
                phone=None, email=None, address=None, enquiry=None, custom_fields=None
            )
        columns = set(LeadInput.model_fields) - hidden
        columns.add("status_changed_at")
        if status != existing["status_id"]:
            values["status_changed_at"] = datetime.now(timezone.utc)
        else:
            columns.remove("status_changed_at")
        if "leads.pii.view" not in current.permissions:
            columns.discard("custom_fields")
        assignments = ",".join(
            f"{column}="
            + (
                f"CAST(:{column} AS jsonb)"
                if column == "custom_fields"
                else f":{column}"
            )
            for column in sorted(columns)
        )
        updated = await connection.scalar(
            text(
                f"UPDATE crm.leads l SET {assignments},row_version=row_version+1,updated_at=now() "
                f"WHERE org_id=:org AND id=:id AND row_version=:row_version AND {visibility(current)} RETURNING id"
            ),
            values,
        )
        if not updated:
            raise AccessError(409, "lead_version_conflict")
        await audit(
            connection, current.org_id, current.member_id, "lead.updated", lead_id
        )
        # A valid reassignment can remove this lead from the caller's scope.
        return {"id": lead_id, "row_version": body.row_version + 1}


@router.post("/leads/{lead_id}/archive")
async def archive(lead_id: UUID, body: VersionInput, request: Request, user: User):
    return await set_archive(lead_id, body, request, user, True)


@router.post("/leads/{lead_id}/restore")
async def restore(lead_id: UUID, body: VersionInput, request: Request, user: User):
    return await set_archive(lead_id, body, request, user, False)


async def set_archive(
    lead_id: UUID, body: VersionInput, request: Request, user: Principal, archived: bool
):
    async with access(
        request, user, "leads.archive" if archived else "leads.restore"
    ) as (connection, current):
        await get_lead(connection, current, lead_id)
        updated = await connection.scalar(
            text(
                f"UPDATE crm.leads l SET archived_at={'now()' if archived else 'NULL'},row_version=row_version+1,updated_at=now() "
                f"WHERE org_id=:org AND id=:id AND row_version=:version AND {visibility(current)} RETURNING id"
            ),
            {
                "org": current.org_id,
                "id": lead_id,
                "member": current.member_id,
                "version": body.row_version,
            },
        )
        if not updated:
            raise AccessError(409, "lead_version_conflict")
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "lead.archived" if archived else "lead.restored",
            lead_id,
        )
        return {"id": lead_id, "row_version": body.row_version + 1}
