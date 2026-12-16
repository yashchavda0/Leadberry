from uuid import UUID

from fastapi import APIRouter, Query, Request
from sqlalchemy import text

from ...core.database import tenant_transaction
from ..identity.dependencies import User
from ..identity.service import AccessError, Principal, audit, authorize_mutation
from .queries import access
from .schemas import TeamFormAssignmentInput, TeamInput

router = APIRouter(prefix="/api/v1", tags=["Teams"])


@router.get("/teams/form-scopes")
async def team_form_scopes(request: Request, user: User):
    async with access(request, user, "settings.view") as (connection, current):
        rows = (
            await connection.execute(
                text(
                    "SELECT t.id,t.name,t.is_active,(a.form_team_id IS NOT NULL) AS uses_team_form "
                    "FROM crm.teams t LEFT JOIN crm.team_lead_form_assignments a "
                    "ON a.org_id=t.org_id AND a.team_id=t.id "
                    "WHERE t.org_id=:org AND t.is_active ORDER BY t.name,t.id"
                ),
                {"org": current.org_id},
            )
        ).mappings().all()
        return {"data": [dict(row) for row in rows]}


@router.get("/teams")
async def teams(
    request: Request,
    user: User,
    limit: int = Query(100, ge=1, le=100),
    after: UUID | None = None,
    q: str = Query("", max_length=200),
):
    async with access(request, user, "leads.view") as (connection, current):
        rows = (
            (
                await connection.execute(
                    text(
                        "SELECT t.id,t.name,t.is_active,COALESCE(array_agg(tm.membership_id) "
                        "FILTER(WHERE tm.membership_id IS NOT NULL),ARRAY[]::uuid[]) AS membership_ids, "
                        "COALESCE(array_agg(tm.membership_id) FILTER(WHERE tm.routing_enabled),ARRAY[]::uuid[]) AS routing_membership_ids, "
                        "COALESCE(a.form_team_id IS NOT NULL,false) AS uses_team_form,a.form_team_id "
                        "FROM crm.teams t LEFT JOIN crm.team_memberships tm ON tm.org_id=t.org_id AND tm.team_id=t.id "
                        "LEFT JOIN crm.team_lead_form_assignments a ON a.org_id=t.org_id AND a.team_id=t.id "
                        "WHERE t.org_id=:org AND (CAST(:after AS uuid) IS NULL OR t.id>:after) "
                        "AND strpos(lower(t.name),lower(:q))>0 "
                        "AND (:all_scope OR EXISTS(SELECT 1 FROM crm.team_memberships x WHERE x.org_id=t.org_id AND x.team_id=t.id AND x.membership_id=:member)) "
                        "GROUP BY t.org_id,t.id,a.form_team_id ORDER BY t.id LIMIT :limit"
                    ),
                    {
                        "org": current.org_id,
                        "member": current.member_id,
                        "all_scope": current.data_scope == "all",
                        "after": after,
                        "limit": limit + 1,
                        "q": q.strip(),
                    },
                )
            )
            .mappings()
            .all()
        )
        total = (
            await connection.scalar(
                text(
                    "SELECT count(*) FROM crm.teams t WHERE t.org_id=:org "
                    "AND strpos(lower(t.name),lower(:q))>0 "
                    "AND (:all_scope OR EXISTS(SELECT 1 FROM crm.team_memberships x WHERE x.org_id=t.org_id AND x.team_id=t.id AND x.membership_id=:member))"
                ),
                {
                    "org": current.org_id,
                    "member": current.member_id,
                    "all_scope": current.data_scope == "all",
                    "q": q.strip(),
                },
            )
            if after is None
            else None
        )
        return {
            "data": [
                {
                    **dict(row),
                    "routing_membership_ids": (
                        list(row["routing_membership_ids"])
                        if current.is_owner
                        else []
                    ),
                    "uses_team_form": bool(row["uses_team_form"]),
                    "form_team_id": row["form_team_id"],
                    "membership_ids": (
                        list(row["membership_ids"]) if current.is_owner else []
                    ),
                }
                for row in rows[:limit]
            ],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
            "total": total,
        }


@router.get("/teams/mine")
async def my_teams(request: Request, user: User):
    async with access(request, user, "leads.view") as (connection, current):
        rows = (
            await connection.execute(
                text(
                    "SELECT t.id,t.name,t.is_active FROM crm.teams t "
                    "JOIN crm.team_memberships tm ON tm.org_id=t.org_id AND tm.team_id=t.id "
                    "WHERE t.org_id=:org AND t.is_active AND tm.membership_id=:member "
                    "ORDER BY t.name,t.id"
                ),
                {"org": current.org_id, "member": current.member_id},
            )
        ).mappings().all()
        return {"data": [dict(row) for row in rows]}


@router.post("/teams", status_code=201)
async def create_team(body: TeamInput, request: Request, user: User):
    return await save_team(body, request, user, None)


@router.put("/teams/{team_id}")
async def replace_team(team_id: UUID, body: TeamInput, request: Request, user: User):
    return await save_team(body, request, user, team_id)


async def save_team(
    body: TeamInput, request: Request, user: Principal, team_id: UUID | None
):
    async with tenant_transaction(
        request.app.state.database_engine, user.org_id
    ) as connection:
        current = await authorize_mutation(connection, user, "users.manage")
        if not current.is_owner:
            raise AccessError(403, "owner_required")
        for member in set(body.membership_ids):
            if not await connection.scalar(
                text(
                    "SELECT 1 FROM crm.organization_memberships WHERE org_id=:org AND id=:id AND status='active'"
                ),
                {"org": user.org_id, "id": member},
            ):
                raise AccessError(422, "invalid_team_member")
        values = {
            "org": user.org_id,
            "id": team_id,
            "name": body.name,
            "active": body.is_active,
        }
        if team_id is None:
            team_id = await connection.scalar(
                text(
                    "INSERT INTO crm.teams(org_id,name,is_active) VALUES(:org,:name,:active) RETURNING id"
                ),
                values,
            )
        elif not await connection.scalar(
            text(
                "UPDATE crm.teams SET name=:name,is_active=:active WHERE org_id=:org AND id=:id RETURNING id"
            ),
            values,
        ):
            raise AccessError(404, "team_not_found")
        await connection.execute(
            text("DELETE FROM crm.team_memberships WHERE org_id=:org AND team_id=:id"),
            {"org": user.org_id, "id": team_id},
        )
        routing_ids = set(body.membership_ids if body.routing_membership_ids is None else body.routing_membership_ids)
        routing_ids &= set(body.membership_ids)
        for member in set(body.membership_ids):
            await connection.execute(
                text(
                    "INSERT INTO crm.team_memberships(org_id,team_id,membership_id,routing_enabled) "
                    "VALUES(:org,:team,:member,:routing_enabled)"
                ),
                {"org": user.org_id, "team": team_id, "member": member, "routing_enabled": member in routing_ids},
            )
        await audit(connection, user.org_id, user.member_id, "team.updated", team_id)
        return {"id": team_id}


@router.put("/teams/{team_id}/lead-form")
async def assign_team_form(
    team_id: UUID,
    body: TeamFormAssignmentInput,
    request: Request,
    user: User,
):
    async with tenant_transaction(
        request.app.state.database_engine, user.org_id
    ) as connection:
        await authorize_mutation(connection, user, "settings.manage")
        if not await connection.scalar(
            text("SELECT 1 FROM crm.teams WHERE org_id=:org AND id=:team"),
            {"org": user.org_id, "team": team_id},
        ):
            raise AccessError(404, "team_not_found")
        if body.form_scope == "team":
            published = await connection.scalar(
                text(
                    "SELECT d.published_revision FROM crm.team_lead_form_drafts d "
                    "JOIN crm.team_lead_form_revisions r ON r.org_id=d.org_id "
                    "AND r.team_id=d.team_id AND r.revision=d.published_revision "
                    "WHERE d.org_id=:org AND d.team_id=:team FOR SHARE OF d"
                ),
                {"org": user.org_id, "team": team_id},
            )
            if published is None:
                raise AccessError(409, "team_form_not_published")
            await connection.execute(
                text(
                    "INSERT INTO crm.team_lead_form_assignments(org_id,team_id,form_team_id,updated_by,updated_at) "
                    "VALUES(:org,:team,:team,:member,now()) "
                    "ON CONFLICT(org_id,team_id) DO UPDATE SET "
                    "form_team_id=EXCLUDED.form_team_id,updated_by=EXCLUDED.updated_by,updated_at=now()"
                ),
                {"org": user.org_id, "team": team_id, "member": user.member_id},
            )
        else:
            await connection.execute(
                text(
                    "DELETE FROM crm.team_lead_form_assignments WHERE org_id=:org AND team_id=:team"
                ),
                {"org": user.org_id, "team": team_id},
            )
        await audit(
            connection,
            user.org_id,
            user.member_id,
            "team.lead_form_assigned",
            team_id,
        )
    return {"team_id": team_id, "form_scope": body.form_scope}
