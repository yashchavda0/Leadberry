from datetime import date
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request, Response
from sqlalchemy import text
from sqlalchemy.engine import make_url

from ...core.database import tenant_transaction
from .access import invite_member, recover_invitation, update_membership
from .dependencies import User, identity
from .schemas import InviteInput, MembershipUpdate
from .service import AccessError

router = APIRouter(tags=["Members and invitations"])


@router.get("/memberships")
async def memberships(
    request: Request,
    user: User,
    limit: int = Query(50, ge=1, le=100),
    after: UUID | None = None,
    include_disabled: bool = True,
    include_deleted: bool = False,
):
    if "users.view" not in user.permissions:
        raise AccessError(403, "permission_denied")
    if include_deleted and "users.manage" not in user.permissions:
        raise AccessError(403, "permission_denied")
    async with tenant_transaction(identity(request).engine, user.org_id) as connection:
        rows = (
            (
                await connection.execute(
                    text(
                        "SELECT m.id,m.display_name,u.email,m.status,m.is_owner,m.visibility_override,m.landing_page,"
                        "COALESCE((SELECT jsonb_object_agg(x.permission_code,x.allowed) "
                        "FROM crm.membership_permission_overrides x WHERE x.org_id=m.org_id AND x.membership_id=m.id),'{}'::jsonb) AS permission_overrides,"
                        "COALESCE(array_agg(r.role_id ORDER BY r.role_id) FILTER(WHERE r.role_id IS NOT NULL),"
                        "ARRAY[]::uuid[]) AS role_ids "
                        "FROM crm.organization_memberships m JOIN crm.app_users u ON u.id=m.user_id LEFT JOIN crm.membership_roles r "
                        "ON r.org_id=m.org_id AND r.membership_id=m.id "
                        "WHERE m.org_id=:org AND (:include_disabled OR m.status<>'disabled') "
                        "AND (:include_deleted OR m.status<>'deleted') "
                        "AND (CAST(:after AS uuid) IS NULL OR m.id>:after) "
                        "GROUP BY m.org_id,m.id,u.email ORDER BY m.id LIMIT :limit"
                    ),
                    {"org": user.org_id, "after": after, "limit": limit + 1, "include_disabled": include_disabled, "include_deleted": include_deleted},
                )
            )
            .mappings()
            .all()
        )
        total = (
            await connection.scalar(
                text(
                    "SELECT count(*) FROM crm.organization_memberships WHERE org_id=:org AND (:include_disabled OR status<>'disabled') AND (:include_deleted OR status<>'deleted')"
                ),
                {"org": user.org_id, "include_disabled": include_disabled, "include_deleted": include_deleted},
            )
            if after is None
            else None
        )
        return {
            "data": [dict(row) for row in rows[:limit]],
            "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None,
            "total": total,
        }


@router.get("/memberships/session-activity")
async def session_activity_report(
    request: Request,
    user: User,
    day: date | None = Query(None),
    membership_id: UUID | None = Query(None),
    status: Literal["all", "active", "offline"] = Query("all"),
):
    if "audit.view" not in user.permissions:
        raise AccessError(403, "permission_denied")
    async with tenant_transaction(identity(request).engine, user.org_id) as connection:
        timezone = await connection.scalar(
            text("SELECT timezone FROM crm.organizations WHERE id=:org"),
            {"org": user.org_id},
        )
        selected_day = await connection.scalar(
            text(
                "SELECT COALESCE(CAST(:day AS date),(now() AT TIME ZONE :zone)::date)"
            ),
            {"day": day, "zone": timezone or "UTC"},
        )
        rows = (
            (
                await connection.execute(
                    text(
                        "WITH boundaries AS (SELECT "
                        "(COALESCE(CAST(:day AS date),(now() AT TIME ZONE :zone)::date)::timestamp AT TIME ZONE :zone) AS start_at, "
                        "(((COALESCE(CAST(:day AS date),(now() AT TIME ZONE :zone)::date)+1)::timestamp) AT TIME ZONE :zone) AS end_at), "
                        "sessions AS (SELECT s.id,s.membership_id,s.created_at,s.active_seconds,s.last_activity_at,"
                        "CASE WHEN s.ended_at IS NOT NULL THEN s.ended_at "
                        "WHEN s.revoked_at IS NOT NULL THEN s.revoked_at "
                        "WHEN s.last_activity_at+make_interval(secs=>:timeout)<=now() THEN s.last_activity_at+make_interval(secs=>:timeout) "
                        "WHEN s.expires_at<=now() THEN s.expires_at END AS effective_end,"
                        "CASE WHEN s.end_reason IS NOT NULL THEN s.end_reason "
                        "WHEN s.revoked_at IS NOT NULL THEN 'revoked' "
                        "WHEN s.last_activity_at+make_interval(secs=>:timeout)<=now() THEN 'idle_timeout' "
                        "WHEN s.expires_at<=now() THEN 'expired' END AS effective_reason "
                        "FROM crm.auth_sessions s WHERE s.org_id=:org), "
                        "daily AS (SELECT se.*,"
                        "COALESCE((SELECT d.active_seconds FROM crm.session_activity_days d "
                        "WHERE d.org_id=:org AND d.session_id=se.id AND d.activity_day=COALESCE(CAST(:day AS date),(now() AT TIME ZONE :zone)::date)),"
                        "CASE WHEN (se.created_at AT TIME ZONE :zone)::date=COALESCE(CAST(:day AS date),(now() AT TIME ZONE :zone)::date) THEN se.active_seconds ELSE 0 END,0)::bigint AS daily_seconds "
                        "FROM sessions se JOIN boundaries b ON TRUE "
                        "WHERE se.created_at<b.end_at AND COALESCE(se.effective_end,now())>=b.start_at), "
                        "summary AS (SELECT membership_id,min(created_at) AS login_at,max(effective_end) AS logout_at,"
                        "max(last_activity_at) FILTER(WHERE effective_end IS NULL) AS last_activity_at,"
                        "count(*) AS session_count,count(*) FILTER(WHERE effective_end IS NULL) AS active_sessions,"
                        "sum(daily_seconds)::bigint AS active_seconds FROM daily GROUP BY membership_id) "
                        "SELECT m.id AS membership_id,m.display_name,u.email,m.is_owner,"
                        "su.login_at,CASE WHEN su.active_sessions>0 THEN NULL ELSE su.logout_at END AS logout_at,"
                        "su.last_activity_at,now() AS server_time,su.session_count,su.active_sessions,su.active_seconds "
                        ",COALESCE((SELECT jsonb_agg(jsonb_build_object("
                        "'id',d.id,'login_at',d.created_at,'logout_at',d.effective_end,"
                        "'active_seconds',d.daily_seconds,'end_reason',d.effective_reason) ORDER BY d.created_at) "
                        "FROM daily d WHERE d.membership_id=su.membership_id),'[]'::jsonb) AS sessions "
                        "FROM summary su JOIN crm.organization_memberships m ON m.org_id=:org AND m.id=su.membership_id "
                        "JOIN crm.app_users u ON u.id=m.user_id "
                        "WHERE m.is_owner=false "
                        "AND (CAST(:membership_id AS uuid) IS NULL OR m.id=:membership_id) "
                        "AND (:status='all' OR (:status='active' AND su.active_sessions>0) OR (:status='offline' AND su.active_sessions=0)) "
                        "ORDER BY su.active_sessions DESC,m.display_name,u.email"
                    ),
                    {
                        "org": user.org_id,
                        "day": day,
                        "zone": timezone or "UTC",
                        "timeout": request.app.state.configuration.idle_timeout_seconds,
                        "membership_id": membership_id,
                        "status": status,
                    },
                )
            )
            .mappings()
            .all()
        )
    return {
        "date": selected_day.isoformat(),
        "timezone": timezone or "UTC",
        "data": [dict(row) for row in rows],
    }


@router.put("/memberships/{membership_id}")
async def replace_membership(
    membership_id: UUID, body: MembershipUpdate, request: Request, user: User
):
    await update_membership(
        request.app.state.database_engine, user, membership_id, body
    )
    return {"id": membership_id, "status": "updated"}


def invitation_key(request: Request) -> bytes:
    settings = request.app.state.configuration
    if settings.invitation_token_key is not None:
        return settings.invitation_token_key.get_secret_value().encode("utf-8")
    database = settings.auth_database_url or settings.database_url
    password = make_url(database.get_secret_value()).password if database else None
    if not password:
        raise AccessError(503, "invitation_key_not_configured")
    return password.encode("utf-8")


@router.post("/invitations", status_code=201)
async def invite(body: InviteInput, request: Request, response: Response, user: User):
    response.headers["Cache-Control"] = "no-store"
    return await invite_member(identity(request), user, body, invitation_key(request))


@router.get("/memberships/{membership_id}/invitation")
async def read_invitation(
    membership_id: UUID, request: Request, response: Response, user: User
):
    if not user.is_owner:
        raise AccessError(403, "permission_denied")
    response.headers["Cache-Control"] = "no-store"
    return await recover_invitation(
        identity(request), user, membership_id, invitation_key(request)
    )


@router.delete("/memberships/{membership_id}")
async def delete_membership(membership_id: UUID, request: Request, user: User):
    await update_membership(
        request.app.state.database_engine,
        user,
        membership_id,
        MembershipUpdate(status="disabled"),
        delete_only=True,
    )
    return {"id": membership_id, "status": "deleted"}
