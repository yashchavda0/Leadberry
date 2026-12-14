import logging
import secrets
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from html import escape
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from ...core.database import tenant_transaction
from .permissions import SCOPE_RANK
from .security import PasswordService, digest, opaque_token, parse_token
from .schemas import Login, Onboard

logger = logging.getLogger(__name__)


class AccessError(Exception):
    def __init__(self, status: int, code: str) -> None:
        self.status = status
        self.code = code


def split_activity_seconds(
    interval_start: datetime, seconds: int, timezone_name: str
) -> list[tuple[date, int]]:
    if seconds <= 0:
        return []
    timezone_info = ZoneInfo(timezone_name)
    interval_end = interval_start + timedelta(seconds=seconds)
    cursor = interval_start
    remaining = seconds
    segments: list[tuple[date, int]] = []
    while cursor < interval_end:
        activity_day = cursor.astimezone(timezone_info).date()
        next_midnight = datetime.combine(
            activity_day + timedelta(days=1), time.min, timezone_info
        ).astimezone(timezone.utc)
        segment_end = min(interval_end, next_midnight)
        segment_seconds = (
            remaining
            if segment_end == interval_end
            else min(remaining, int((segment_end - cursor).total_seconds()))
        )
        if segment_seconds:
            segments.append((activity_day, segment_seconds))
            remaining -= segment_seconds
        cursor = segment_end
    return segments


def outside_work_schedule(
    work_schedule: dict | None, timezone_name: str, instant: datetime
) -> bool:
    if work_schedule is None:
        return False
    local_time = instant.astimezone(ZoneInfo(timezone_name))
    hours = work_schedule.get(local_time.strftime("%A").lower())
    if hours is None:
        return True
    start = time.fromisoformat(hours["start"])
    end = time.fromisoformat(hours["end"])
    local_clock = local_time.timetz().replace(tzinfo=None)
    return not start <= local_clock < end


async def enqueue_after_hours_alert(
    connection: AsyncConnection,
    org: UUID,
    employee_id: UUID,
    organization_name: str,
    organization_timezone: str,
    work_schedule: dict | None,
    login_at: datetime,
) -> None:
    local_time = login_at.astimezone(ZoneInfo(organization_timezone))
    if not outside_work_schedule(work_schedule, organization_timezone, login_at):
        return

    recipients = (
        (
            await connection.execute(
                text(
                    "SELECT m.display_name,u.email FROM crm.organization_memberships m "
                    "JOIN crm.app_users u ON u.id=m.user_id WHERE m.org_id=:org AND m.status='active' "
                    "AND u.email_verified_at IS NOT NULL "
                    "AND (m.is_owner OR ((EXISTS(SELECT 1 FROM crm.membership_roles mr "
                    "JOIN crm.roles r ON r.org_id=mr.org_id AND r.id=mr.role_id AND r.is_active "
                    "JOIN crm.role_permissions rp ON rp.org_id=r.org_id AND rp.role_id=r.id "
                    "WHERE mr.org_id=m.org_id AND mr.membership_id=m.id AND rp.permission_code='users.manage') "
                    "OR EXISTS(SELECT 1 FROM crm.membership_permission_overrides x "
                    "JOIN crm.permissions p ON p.code=x.permission_code WHERE x.org_id=m.org_id "
                    "AND x.membership_id=m.id AND x.permission_code='users.manage' AND x.allowed AND p.is_delegable)) "
                    "AND NOT EXISTS(SELECT 1 FROM crm.membership_permission_overrides x "
                    "JOIN crm.permissions p ON p.code=x.permission_code WHERE x.org_id=m.org_id "
                    "AND x.membership_id=m.id AND x.permission_code='users.manage' "
                    "AND NOT (x.allowed AND p.is_delegable))))"
                ),
                {"org": org},
            )
        )
        .mappings()
        .all()
    )
    if not recipients:
        return

    employee = (
        (
            await connection.execute(
                text(
                    "SELECT m.display_name,u.email FROM crm.organization_memberships m "
                    "JOIN crm.app_users u ON u.id=m.user_id WHERE m.org_id=:org AND m.id=:member"
                ),
                {"org": org, "member": employee_id},
            )
        )
        .mappings()
        .one()
    )
    employee_name = escape(employee["display_name"])
    employee_email = escape(employee["email"])
    org_name = escape(organization_name)
    attempted_at = local_time.strftime("%A, %d %b %Y at %H:%M %Z")
    subject_name = " ".join(employee["display_name"].split())
    subject = f"After-hours sign-in: {subject_name}"
    text_body = (
        f"After-hours sign-in alert\n\n"
        f"{employee['display_name']} ({employee['email']}) signed in to {organization_name} "
        f"outside the configured working schedule.\n\n"
        f"Sign-in time: {attempted_at}\n"
        f"Organization timezone: {organization_timezone}\n\n"
        "Please review this activity in LeadBerry and verify that the sign-in was authorized.\n\n"
        "Regards,\nLeadBerry Security"
    )
    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:0;background:#f4f1f9;font-family:'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#0f172a;">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f1f5f9;padding:32px 12px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e2e8f0;">
        <tr><td style="background:#3b2363;padding:22px 32px;color:#ffffff;">
          <div style="font-size:20px;font-weight:700;letter-spacing:0.2px;">LeadBerry</div>
          <div style="font-size:13px;opacity:0.88;margin-top:4px;">Security activity alert</div>
        </td></tr>
        <tr><td style="padding:32px;">
          <div style="display:inline-block;padding:6px 10px;border-radius:999px;background:#fff7ed;color:#9a3412;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.7px;">After-hours sign-in</div>
          <h1 style="margin:16px 0 10px;font-size:22px;line-height:1.25;color:#0f172a;">An employee signed in outside working hours</h1>
          <p style="margin:0 0 24px;font-size:15px;line-height:1.6;color:#475569;">Review this activity and confirm that the sign-in was authorized.</p>
          <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;">
            <tr><td style="width:145px;padding:13px 14px;border-bottom:1px solid #e2e8f0;background:#f8fafc;font-size:13px;color:#64748b;font-weight:700;">Employee</td><td style="padding:13px 14px;border-bottom:1px solid #e2e8f0;font-size:14px;color:#0f172a;font-weight:600;">{employee_name}</td></tr>
            <tr><td style="width:145px;padding:13px 14px;border-bottom:1px solid #e2e8f0;background:#f8fafc;font-size:13px;color:#64748b;font-weight:700;">Email</td><td style="padding:13px 14px;border-bottom:1px solid #e2e8f0;font-size:14px;color:#0f172a;">{employee_email}</td></tr>
            <tr><td style="width:145px;padding:13px 14px;border-bottom:1px solid #e2e8f0;background:#f8fafc;font-size:13px;color:#64748b;font-weight:700;">Organization</td><td style="padding:13px 14px;border-bottom:1px solid #e2e8f0;font-size:14px;color:#0f172a;">{org_name}</td></tr>
            <tr><td style="width:145px;padding:13px 14px;background:#f8fafc;font-size:13px;color:#64748b;font-weight:700;">Sign-in time</td><td style="padding:13px 14px;font-size:14px;color:#0f172a;">{escape(attempted_at)}</td></tr>
          </table>
          <p style="margin:18px 0 0;font-size:13px;line-height:1.5;color:#64748b;">Timezone: <strong style="color:#334155;">{escape(organization_timezone)}</strong></p>
          <p style="margin:28px 0 0;font-size:15px;line-height:1.6;">Regards,<br><strong>LeadBerry Security</strong></p>
        </td></tr>
        <tr><td style="background:#f8fafc;padding:16px 32px;font-size:12px;line-height:1.5;color:#64748b;text-align:center;border-top:1px solid #e2e8f0;">This is an automated security notification. Please do not reply to this email.</td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""
    event_id = uuid4()
    for recipient_row in recipients:
        await connection.execute(
            text(
                "INSERT INTO crm.email_outbox(org_id,event_id,recipient,subject,text_body,html_body) "
                "VALUES(:org,:event,:recipient,:subject,:text,:html) ON CONFLICT DO NOTHING"
            ),
            {
                "org": org,
                "event": event_id,
                "recipient": recipient_row["email"],
                "subject": subject,
                "text": text_body,
                "html": html_body,
            },
        )


@dataclass(frozen=True)
class Principal:
    org_id: UUID
    member_id: UUID
    session_id: UUID
    user_id: UUID
    is_owner: bool
    permissions: frozenset[str]
    data_scope: str
    access_mode: str = "full"
    password_change_required: bool = False
    email_verification_required: bool = False


async def audit(
    connection: AsyncConnection,
    org: UUID,
    actor: UUID | None,
    action: str,
    entity: UUID | None,
) -> None:
    logger.info(
        "audit action=%s org_id=%s actor=%s entity_id=%s", action, org, actor, entity
    )
    await connection.execute(
        text(
            "INSERT INTO crm.audit_logs(org_id,actor_membership_id,request_id,action,entity_type,entity_id) "
            "VALUES(:org,:actor,:request,:action,'access',:entity)"
        ),
        {
            "org": org,
            "actor": actor,
            "request": uuid4(),
            "action": action,
            "entity": entity,
        },
    )


async def effective_access(
    connection: AsyncConnection, org: UUID, member: UUID
) -> tuple[bool, frozenset[str], str, UUID]:
    row = (
        (
            await connection.execute(
                text(
                    "SELECT m.is_owner,m.visibility_override,m.user_id FROM crm.organization_memberships m "
                    "JOIN crm.organizations o ON o.id=m.org_id "
                    "WHERE m.org_id=:org AND m.id=:member AND m.status='active' AND o.status='active'"
                ),
                {"org": org, "member": member},
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        raise AccessError(401, "membership_inactive")
    if row["is_owner"]:
        codes = frozenset(
            (
                await connection.execute(text("SELECT code FROM crm.permissions"))
            ).scalars()
        )
        return True, codes, "all", row["user_id"]
    rows = (
        (
            await connection.execute(
                text(
                    "SELECT r.data_scope,p.permission_code FROM crm.membership_roles mr "
                    "JOIN crm.roles r ON r.org_id=mr.org_id AND r.id=mr.role_id AND r.is_active "
                    "LEFT JOIN crm.role_permissions p ON p.org_id=r.org_id AND p.role_id=r.id "
                    "WHERE mr.org_id=:org AND mr.membership_id=:member"
                ),
                {"org": org, "member": member},
            )
        )
        .mappings()
        .all()
    )
    codes = {item["permission_code"] for item in rows if item["permission_code"]}
    scope = max(
        (item["data_scope"] for item in rows),
        key=lambda value: SCOPE_RANK[value],
        default="own",
    )
    overrides = (
        (
            await connection.execute(
                text(
                    "SELECT x.permission_code,x.allowed,p.is_delegable "
                    "FROM crm.membership_permission_overrides x JOIN crm.permissions p ON p.code=x.permission_code "
                    "WHERE x.org_id=:org AND x.membership_id=:member"
                ),
                {"org": org, "member": member},
            )
        )
        .mappings()
        .all()
    )
    for override in overrides:
        if override["allowed"] and override["is_delegable"]:
            codes.add(override["permission_code"])
        else:
            codes.discard(override["permission_code"])
    return False, frozenset(codes), row["visibility_override"] or scope, row["user_id"]


async def organization_access_mode(connection: AsyncConnection, org: UUID) -> str:
    row = (
        (
            await connection.execute(
                text(
                    "SELECT status,subscription_status,subscription_ends_at,export_access_until "
                    "FROM crm.organizations WHERE id=:org"
                ),
                {"org": org},
            )
        )
        .mappings()
        .first()
    )
    if row is None or row["status"] != "active":
        raise AccessError(401, "membership_inactive")
    now = datetime.now(timezone.utc)
    subscription_ended = (
        row["subscription_status"] == "expired"
        or (
            row["subscription_ends_at"] is not None
            and row["subscription_ends_at"] <= now
        )
        or (
            row["subscription_status"] == "canceled"
            and row["subscription_ends_at"] is None
        )
    )
    if not subscription_ended:
        return "full"
    if row["export_access_until"] is not None and row["export_access_until"] > now:
        return "export_only"
    raise AccessError(403, "subscription_access_ended")


async def revoke_user_sessions(
    engine: AsyncEngine, user_id: UUID, except_session_id: UUID | None = None
) -> None:
    async with engine.connect() as connection:
        organizations = list(
            (
                await connection.execute(
                    text("SELECT organization_id FROM crm.organization_directory")
                )
            ).scalars()
        )
    for org in organizations:
        async with tenant_transaction(engine, org) as connection:
            await connection.execute(
                text(
                    "UPDATE crm.auth_sessions s SET revoked_at=COALESCE(s.revoked_at,now()) "
                    "FROM crm.organization_memberships m WHERE s.org_id=:org AND m.org_id=s.org_id "
                    "AND m.id=s.membership_id AND m.user_id=:user "
                    "AND (CAST(:except_session AS uuid) IS NULL OR s.id<>:except_session)"
                ),
                {"org": org, "user": user_id, "except_session": except_session_id},
            )


async def authorize_mutation(
    connection: AsyncConnection, principal: Principal, permission: str
) -> Principal:
    # Access writers share this lock; revocation cannot race another privileged mutation.
    await connection.execute(
        text("SELECT id FROM crm.organizations WHERE id=:org FOR UPDATE"),
        {"org": principal.org_id},
    )
    access_mode = await organization_access_mode(connection, principal.org_id)
    if access_mode != "full":
        raise AccessError(403, "export_only_access")
    owner, codes, scope, user = await effective_access(
        connection, principal.org_id, principal.member_id
    )
    if permission not in codes:
        raise AccessError(403, "permission_denied")
    return Principal(
        principal.org_id,
        principal.member_id,
        principal.session_id,
        user,
        owner,
        codes,
        scope,
        access_mode,
        principal.password_change_required,
    )


async def validate_permissions(
    connection: AsyncConnection, principal: Principal, codes: list[str], scope: str
) -> None:
    catalog = set(
        (
            await connection.execute(
                text("SELECT code FROM crm.permissions WHERE is_delegable")
            )
        ).scalars()
    )
    if not set(codes) <= catalog:
        raise AccessError(422, "unknown_or_non_delegable_permission")
    if not principal.is_owner and (
        not set(codes) <= principal.permissions
        or SCOPE_RANK[scope] > SCOPE_RANK[principal.data_scope]
    ):
        raise AccessError(403, "grant_exceeds_access")


async def validate_roles(
    connection: AsyncConnection,
    principal: Principal,
    role_ids: list[UUID],
    scope: str | None,
) -> None:
    for role_id in set(role_ids):
        role = (
            (
                await connection.execute(
                    text(
                        "SELECT data_scope FROM crm.roles WHERE org_id=:org AND id=:id AND is_active"
                    ),
                    {"org": principal.org_id, "id": role_id},
                )
            )
            .mappings()
            .first()
        )
        if role is None:
            raise AccessError(422, "invalid_role")
        permissions = list(
            (
                await connection.execute(
                    text(
                        "SELECT permission_code FROM crm.role_permissions WHERE org_id=:org AND role_id=:id"
                    ),
                    {"org": principal.org_id, "id": role_id},
                )
            ).scalars()
        )
        await validate_permissions(
            connection, principal, permissions, role["data_scope"]
        )
    if scope is not None:
        await validate_permissions(connection, principal, [], scope)


class IdentityService:
    def __init__(
        self,
        engine: AsyncEngine,
        session_hours: int,
        idle_warning_seconds: int = 1500,
        idle_timeout_seconds: int = 1800,
    ) -> None:
        self.engine = engine
        self.session_hours = session_hours
        self.idle_warning_seconds = idle_warning_seconds
        self.idle_timeout_seconds = idle_timeout_seconds
        self.passwords = PasswordService()

    async def throttle(self, key: str, limit: int) -> None:
        async with self.engine.begin() as connection:
            attempts = await connection.scalar(
                text(
                    "INSERT INTO crm.auth_rate_limits(bucket_key,attempts,window_end) "
                    "VALUES(:key,1,now()+interval '15 minutes') "
                    "ON CONFLICT(bucket_key) DO UPDATE SET "
                    "attempts=CASE WHEN crm.auth_rate_limits.window_end<=now() THEN 1 ELSE crm.auth_rate_limits.attempts+1 END, "
                    "window_end=CASE WHEN crm.auth_rate_limits.window_end<=now() THEN now()+interval '15 minutes' ELSE crm.auth_rate_limits.window_end END "
                    "RETURNING attempts"
                ),
                {"key": digest(key)},
            )
        if attempts is None or attempts > limit:
            raise AccessError(429, "too_many_attempts")

    async def issue_session(
        self, connection: AsyncConnection, org: UUID, member: UUID
    ) -> tuple[str, str]:
        session_id = uuid4()
        token, csrf = opaque_token(org, session_id), secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(hours=self.session_hours)
        await connection.execute(
            text(
                "INSERT INTO crm.auth_sessions(org_id,id,membership_id,csrf_token_hash,expires_at) "
                "VALUES(:org,:id,:member,:csrf,:expires)"
            ),
            {
                "org": org,
                "id": session_id,
                "member": member,
                "csrf": digest(csrf),
                "expires": expires,
            },
        )
        await connection.execute(
            text(
                "INSERT INTO crm.session_refresh_tokens(org_id,session_id,token_hash,expires_at) "
                "VALUES(:org,:session,:hash,:expires)"
            ),
            {
                "org": org,
                "session": session_id,
                "hash": digest(token),
                "expires": expires,
            },
        )
        return token, csrf

    async def onboard(self, body: Onboard) -> tuple[UUID, tuple[str, str]]:
        new_hash = await self.passwords.hash(body.password.get_secret_value())
        org, member = uuid4(), uuid4()
        async with tenant_transaction(self.engine, org) as connection:
            # Authenticate existing identities; never overwrite their passwords during signup.
            user = (
                (
                    await connection.execute(
                        text(
                            "SELECT id,password_hash FROM crm.app_users WHERE email=:email FOR UPDATE"
                        ),
                        {"email": str(body.email)},
                    )
                )
                .mappings()
                .first()
            )
            if user is not None:
                is_platform_operator = await connection.scalar(
                    text("SELECT 1 FROM crm.platform_operators WHERE user_id=:user"),
                    {"user": user["id"]},
                )
                if is_platform_operator:
                    raise AccessError(409, "identity_unavailable")
                if not await self.passwords.verify(
                    body.password.get_secret_value(), user["password_hash"]
                ):
                    raise AccessError(409, "identity_unavailable")
                user_id = user["id"]
            else:
                user_id = uuid4()
                await connection.execute(
                    text(
                        "INSERT INTO crm.app_users(id,email,full_name,password_hash) VALUES(:id,:email,:name,:hash)"
                    ),
                    {
                        "id": user_id,
                        "email": str(body.email),
                        "name": body.full_name,
                        "hash": new_hash,
                    },
                )
            await connection.execute(
                text(
                    "INSERT INTO crm.organizations(id,slug,name,timezone) VALUES(:id,:slug,:name,:timezone)"
                ),
                {
                    "id": org,
                    "slug": body.organization_slug,
                    "name": body.organization_name,
                    "timezone": body.timezone,
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO crm.organization_memberships(org_id,id,user_id,display_name,status,is_owner) "
                    "VALUES(:org,:id,:user,:name,'active',true)"
                ),
                {"org": org, "id": member, "user": user_id, "name": body.full_name},
            )
            for position, (name, category, color) in enumerate(
                (
                    ("New", "new", "#2563eb"),
                    ("Pending", "pending", "#d97706"),
                    ("Contacted", "working", "#0891b2"),
                    ("Qualified", "working", "#7c3aed"),
                    ("Interested", "working", "#db2777"),
                    ("Not Interested", "lost", "#c2410c"),
                    ("Converted", "won", "#16a34a"),
                    ("Lost", "lost", "#dc2626"),
                )
            ):
                await connection.execute(
                    text(
                        "INSERT INTO crm.lead_statuses(org_id,name,category,color,position,is_default,is_system) "
                        "VALUES(:org,:name,:category,:color,:position,:default,true)"
                    ),
                    {
                        "org": org,
                        "name": name,
                        "category": category,
                        "color": color,
                        "position": position,
                        "default": position == 0,
                    },
                )
            await connection.execute(
                text("INSERT INTO crm.organization_settings(org_id) VALUES(:org)"),
                {"org": org},
            )
            await connection.execute(
                text("UPDATE crm.organizations SET status='active' WHERE id=:org"),
                {"org": org},
            )
            await audit(connection, org, member, "organization.created", org)
            tokens = await self.issue_session(connection, org, member)
        return org, tokens

    async def login(self, body: Login) -> tuple[str, str]:
        async with self.engine.connect() as connection:
            user = (
                (
                    await connection.execute(
                        text(
                            "SELECT id,password_hash FROM crm.app_users WHERE email=:email"
                        ),
                        {"email": str(body.email)},
                    )
                )
                .mappings()
                .first()
            )
            org = await connection.scalar(
                text(
                    "SELECT organization_id FROM crm.organization_directory WHERE slug=:slug"
                ),
                {"slug": body.organization_slug},
            )
        valid = await self.passwords.verify(
            body.password.get_secret_value(), user["password_hash"] if user else None
        )
        if not valid or user is None or org is None:
            raise AccessError(401, "invalid_credentials")
        async with tenant_transaction(self.engine, org) as connection:
            await connection.execute(
                text("SELECT id FROM crm.organizations WHERE id=:org FOR UPDATE"),
                {"org": org},
            )
            latest_password_hash = await connection.scalar(
                text(
                    "SELECT password_hash FROM crm.app_users WHERE id=:user FOR UPDATE"
                ),
                {"user": user["id"]},
            )
            if latest_password_hash != user[
                "password_hash"
            ] or not await self.passwords.verify(
                body.password.get_secret_value(), latest_password_hash
            ):
                raise AccessError(401, "invalid_credentials")
            member = await connection.scalar(
                text(
                    "SELECT id FROM crm.organization_memberships WHERE org_id=:org AND user_id=:user AND status='active'"
                ),
                {"org": org, "user": user["id"]},
            )
            if member is None:
                raise AccessError(401, "invalid_credentials")
            await effective_access(connection, org, member)
            await organization_access_mode(connection, org)
            if await connection.scalar(
                text(
                    "SELECT require_mfa FROM crm.organization_settings WHERE org_id=:org"
                ),
                {"org": org},
            ):
                raise AccessError(403, "mfa_required_not_available")
            await audit(connection, org, member, "session.created", member)
            tokens = await self.issue_session(connection, org, member)
            login_context = (
                (
                    await connection.execute(
                        text(
                            "SELECT o.name,o.timezone,s.work_schedule,clock_timestamp() AS login_at "
                            "FROM crm.organizations o JOIN crm.organization_settings s ON s.org_id=o.id "
                            "WHERE o.id=:org"
                        ),
                        {"org": org},
                    )
                )
                .mappings()
                .one()
            )
            await enqueue_after_hours_alert(
                connection,
                org,
                member,
                login_context["name"],
                login_context["timezone"],
                login_context["work_schedule"],
                login_context["login_at"],
            )
            return tokens

    async def authenticate(self, token: str, csrf: str | None = None) -> Principal:
        try:
            org, session = parse_token(token)
        except ValueError:
            raise AccessError(401, "invalid_session") from None
        async with tenant_transaction(self.engine, org) as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT s.membership_id,s.csrf_token_hash,s.last_activity_at FROM crm.auth_sessions s "
                            "JOIN crm.session_refresh_tokens t ON t.org_id=s.org_id AND t.session_id=s.id "
                            "WHERE s.org_id=:org AND s.id=:session AND t.token_hash=:hash "
                            "AND t.consumed_at IS NULL AND t.revoked_at IS NULL AND t.expires_at>now() "
                            "AND s.revoked_at IS NULL AND s.expires_at>now()"
                        ),
                        {"org": org, "session": session, "hash": digest(token)},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise AccessError(401, "invalid_session")
            expired = row["last_activity_at"] <= datetime.now(timezone.utc) - timedelta(
                seconds=self.idle_timeout_seconds
            )
            if expired:
                await connection.execute(
                    text(
                        "UPDATE crm.auth_sessions SET revoked_at=now(),ended_at=now(),end_reason='idle_timeout' "
                        "WHERE org_id=:org AND id=:session AND ended_at IS NULL"
                    ),
                    {"org": org, "session": session},
                )
                await connection.execute(
                    text(
                        "DELETE FROM crm.session_heartbeat_receipts WHERE org_id=:org AND session_id=:session"
                    ),
                    {"org": org, "session": session},
                )
                await audit(
                    connection,
                    org,
                    row["membership_id"],
                    "session.idle_expired",
                    session,
                )
            principal_result = None
            if (
                not expired
                and csrf is not None
                and not secrets.compare_digest(
                    bytes(row["csrf_token_hash"]), digest(csrf)
                )
            ):
                raise AccessError(403, "invalid_csrf")
            if not expired:
                owner, codes, scope, user = await effective_access(
                    connection, org, row["membership_id"]
                )
            access_mode = (
                None if expired else await organization_access_mode(connection, org)
            )
            if not expired and await connection.scalar(
                text(
                    "SELECT require_mfa FROM crm.organization_settings WHERE org_id=:org"
                ),
                {"org": org},
            ):
                raise AccessError(403, "mfa_required_not_available")
            if not expired:
                account = (
                    (
                        await connection.execute(
                            text(
                                "SELECT password_change_required,email_verified_at IS NULL AS email_verification_required FROM crm.app_users WHERE id=:user"
                            ),
                            {"user": user},
                        )
                    )
                    .mappings()
                    .one()
                )
                principal_result = Principal(
                    org,
                    row["membership_id"],
                    session,
                    user,
                    owner,
                    codes,
                    scope,
                    access_mode,
                    bool(account["password_change_required"]),
                    bool(account["email_verification_required"]),
                )
        if expired:
            raise AccessError(401, "idle_session_expired")
        return principal_result

    async def session_timing(self, principal: Principal) -> dict:
        async with tenant_transaction(self.engine, principal.org_id) as connection:
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT last_activity_at,now() AS server_time FROM crm.auth_sessions "
                            "WHERE org_id=:org AND id=:session AND revoked_at IS NULL"
                        ),
                        {"org": principal.org_id, "session": principal.session_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            raise AccessError(401, "invalid_session")
        return {
            "session_last_activity_at": row["last_activity_at"].isoformat(),
            "session_warning_at": (
                row["last_activity_at"] + timedelta(seconds=self.idle_warning_seconds)
            ).isoformat(),
            "session_expires_at": (
                row["last_activity_at"] + timedelta(seconds=self.idle_timeout_seconds)
            ).isoformat(),
            "server_time": row["server_time"].isoformat(),
        }

    async def touch_session(self, principal: Principal, heartbeat_id: UUID) -> dict:
        async with tenant_transaction(self.engine, principal.org_id) as connection:
            activity = (
                (
                    await connection.execute(
                        text(
                            "SELECT s.last_activity_at,o.timezone "
                            "FROM crm.auth_sessions s JOIN crm.organizations o ON o.id=s.org_id "
                            "WHERE s.org_id=:org AND s.id=:session AND s.revoked_at IS NULL FOR UPDATE OF s"
                        ),
                        {
                            "org": principal.org_id,
                            "session": principal.session_id,
                        },
                    )
                )
                .mappings()
                .one_or_none()
            )
            if activity is not None:
                server_time = await connection.scalar(text("SELECT clock_timestamp()"))
                seconds = min(
                    60,
                    max(
                        0,
                        int(
                            (server_time - activity["last_activity_at"]).total_seconds()
                        ),
                    ),
                )
                if (
                    server_time - activity["last_activity_at"]
                ).total_seconds() >= self.idle_timeout_seconds:
                    raise AccessError(401, "idle_session_expired")
                receipt = await connection.execute(
                    text(
                        "INSERT INTO crm.session_heartbeat_receipts(org_id,session_id,heartbeat_id) "
                        "VALUES(:org,:session,:heartbeat) ON CONFLICT DO NOTHING"
                    ),
                    {
                        "org": principal.org_id,
                        "session": principal.session_id,
                        "heartbeat": heartbeat_id,
                    },
                )
                if receipt.rowcount:
                    await connection.execute(
                        text(
                            "UPDATE crm.auth_sessions SET active_seconds=active_seconds+:seconds,last_activity_at=:server_time "
                            "WHERE org_id=:org AND id=:session"
                        ),
                        {
                            "org": principal.org_id,
                            "session": principal.session_id,
                            "seconds": seconds,
                            "server_time": server_time,
                        },
                    )
                else:
                    seconds = 0
                if seconds:
                    interval_start = max(
                        activity["last_activity_at"],
                        server_time - timedelta(seconds=seconds),
                    )
                    for activity_day, segment_seconds in split_activity_seconds(
                        interval_start, seconds, activity["timezone"]
                    ):
                        await connection.execute(
                            text(
                                "INSERT INTO crm.session_activity_days(org_id,session_id,activity_day,active_seconds) "
                                "VALUES(:org,:session,:day,:seconds) "
                                "ON CONFLICT(org_id,session_id,activity_day) DO UPDATE SET "
                                "active_seconds=crm.session_activity_days.active_seconds+EXCLUDED.active_seconds"
                            ),
                            {
                                "org": principal.org_id,
                                "session": principal.session_id,
                                "day": activity_day,
                                "seconds": segment_seconds,
                            },
                        )
            if activity is None:
                raise AccessError(401, "idle_session_expired")
            timing = (
                (
                    await connection.execute(
                        text(
                            "SELECT last_activity_at,clock_timestamp() AS server_time FROM crm.auth_sessions "
                            "WHERE org_id=:org AND id=:session AND revoked_at IS NULL"
                        ),
                        {"org": principal.org_id, "session": principal.session_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
            if timing is None:
                raise AccessError(401, "invalid_session")
            result = {
                "session_last_activity_at": timing["last_activity_at"].isoformat(),
                "session_warning_at": (
                    timing["last_activity_at"]
                    + timedelta(seconds=self.idle_warning_seconds)
                ).isoformat(),
                "session_expires_at": (
                    timing["last_activity_at"]
                    + timedelta(seconds=self.idle_timeout_seconds)
                ).isoformat(),
                "server_time": timing["server_time"].isoformat(),
            }
        return result

    async def refresh(self, token: str, csrf: str) -> tuple[str, str]:
        try:
            org, session = parse_token(token)
        except ValueError:
            raise AccessError(401, "invalid_session") from None
        replay = False
        tokens = None
        async with tenant_transaction(self.engine, org) as connection:
            await connection.execute(
                text("SELECT id FROM crm.organizations WHERE id=:org FOR UPDATE"),
                {"org": org},
            )
            row = (
                (
                    await connection.execute(
                        text(
                            "SELECT s.membership_id,s.csrf_token_hash,s.revoked_at,s.expires_at,t.consumed_at "
                            "FROM crm.auth_sessions s JOIN crm.session_refresh_tokens t ON t.org_id=s.org_id AND t.session_id=s.id "
                            "WHERE s.org_id=:org AND s.id=:session AND t.token_hash=:hash "
                            "AND s.last_activity_at>now()-make_interval(secs=>:timeout) FOR UPDATE OF s,t"
                        ),
                        {
                            "org": org,
                            "session": session,
                            "hash": digest(token),
                            "timeout": self.idle_timeout_seconds,
                        },
                    )
                )
                .mappings()
                .first()
            )
            if (
                row is None
                or row["revoked_at"]
                or row["expires_at"] <= datetime.now(timezone.utc)
            ):
                raise AccessError(401, "invalid_session")
            if not secrets.compare_digest(bytes(row["csrf_token_hash"]), digest(csrf)):
                raise AccessError(403, "invalid_csrf")
            await effective_access(connection, org, row["membership_id"])
            await organization_access_mode(connection, org)
            if await connection.scalar(
                text(
                    "SELECT require_mfa FROM crm.organization_settings WHERE org_id=:org"
                ),
                {"org": org},
            ):
                raise AccessError(403, "mfa_required_not_available")
            if row["consumed_at"] is not None:
                replay = True
                await connection.execute(
                    text(
                        "UPDATE crm.auth_sessions SET revoked_at=now() WHERE org_id=:org AND id=:session"
                    ),
                    {"org": org, "session": session},
                )
                await audit(
                    connection,
                    org,
                    row["membership_id"],
                    "session.reuse_detected",
                    session,
                )
            else:
                await connection.execute(
                    text(
                        "UPDATE crm.session_refresh_tokens SET consumed_at=now() WHERE org_id=:org AND token_hash=:hash"
                    ),
                    {"org": org, "hash": digest(token)},
                )
                # Keep a stable session CSRF token; retain consumed hashes to detect replay.
                new_token = opaque_token(org, session)
                await connection.execute(
                    text(
                        "INSERT INTO crm.session_refresh_tokens(org_id,session_id,token_hash,expires_at) "
                        "VALUES(:org,:session,:hash,:expires)"
                    ),
                    {
                        "org": org,
                        "session": session,
                        "hash": digest(new_token),
                        "expires": row["expires_at"],
                    },
                )
                tokens = new_token, csrf
        if replay or tokens is None:
            raise AccessError(401, "session_reuse_detected")
        return tokens

    async def logout(self, principal: Principal) -> None:
        async with tenant_transaction(self.engine, principal.org_id) as connection:
            await connection.execute(
                text(
                    "UPDATE crm.auth_sessions SET revoked_at=COALESCE(revoked_at,now()),"
                    "ended_at=COALESCE(ended_at,now()),end_reason=COALESCE(end_reason,'logout') "
                    "WHERE org_id=:org AND id=:id"
                ),
                {"org": principal.org_id, "id": principal.session_id},
            )
            await connection.execute(
                text(
                    "DELETE FROM crm.session_heartbeat_receipts WHERE org_id=:org AND session_id=:id"
                ),
                {"org": principal.org_id, "id": principal.session_id},
            )
            await audit(
                connection,
                principal.org_id,
                principal.member_id,
                "session.revoked",
                principal.session_id,
            )

    async def change_password(
        self, principal: Principal, current_password: str, new_password: str
    ) -> None:
        new_hash = await self.passwords.hash(new_password)
        async with self.engine.begin() as connection:
            password_hash = await connection.scalar(
                text(
                    "SELECT password_hash FROM crm.app_users WHERE id=:user FOR UPDATE"
                ),
                {"user": principal.user_id},
            )
            if not await self.passwords.verify(current_password, password_hash):
                raise AccessError(403, "invalid_current_password")
            await connection.execute(
                text(
                    "UPDATE crm.app_users SET password_hash=:hash,password_change_required=false,updated_at=now() "
                    "WHERE id=:user"
                ),
                {"hash": new_hash, "user": principal.user_id},
            )
        await revoke_user_sessions(self.engine, principal.user_id, principal.session_id)
