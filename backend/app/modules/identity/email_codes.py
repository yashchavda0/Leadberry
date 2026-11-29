import hmac
import logging
import secrets
from uuid import UUID

from sqlalchemy import text

from ...core.database import tenant_transaction
from .email_delivery import EmailDeliveryError, send_code
from .service import AccessError, IdentityService

logger = logging.getLogger(__name__)


def code_digest(key: bytes, user_id: UUID, purpose: str, code: str) -> bytes:
    return hmac.digest(
        key,
        b"crm-email-code:v1:" + user_id.bytes + purpose.encode() + code.encode(),
        "sha256",
    )


def code_from_seed(key: bytes, user_id: UUID, purpose: str, seed: bytes) -> str:
    value = hmac.digest(
        key, b"crm-email-code:seed:v1:" + user_id.bytes + purpose.encode() + seed, "sha256"
    )
    return f"{int.from_bytes(value, 'big') % 1_000_000:06d}"


async def issue_code(
    service: IdentityService,
    settings,
    key: bytes,
    user_id: UUID,
    email: str,
    purpose: str,
    idempotency_key: UUID | None = None,
) -> None:
    async with service.engine.begin() as connection:
        await connection.execute(
            text(
                "DELETE FROM crm.auth_rate_limits WHERE bucket_key IN "
                "(SELECT bucket_key FROM crm.auth_rate_limits WHERE window_end<=now() "
                "ORDER BY window_end LIMIT 32 FOR UPDATE SKIP LOCKED)"
            )
        )
        async def claim(name: str, seconds: int) -> bool:
            bucket = hmac.digest(key, name.encode(), "sha256")
            claimed = await connection.scalar(
                text(
                    "INSERT INTO crm.auth_rate_limits(bucket_key,attempts,window_end) "
                    "VALUES(:bucket,1,now()+make_interval(secs=>:seconds)) "
                    "ON CONFLICT(bucket_key) DO UPDATE SET attempts=1,window_end=EXCLUDED.window_end "
                    "WHERE crm.auth_rate_limits.window_end<=now() RETURNING 1"
                ),
                {"bucket": bucket, "seconds": seconds},
            )
            return claimed is not None

        if idempotency_key and not await claim(
            f"email-code:idempotency:{user_id}:{purpose}:{idempotency_key}", 900
        ):
            return
        if not await claim(f"email-code:cooldown:{user_id}:{purpose}", 30):
            return
        existing = (await connection.execute(
            text("SELECT code_hash,expires_at>now() AS valid FROM crm.email_codes "
                 "WHERE user_id=:user AND purpose=:purpose FOR UPDATE"),
            {"user": user_id, "purpose": purpose},
        )).mappings().first()
        stored = bytes(existing["code_hash"]) if existing else b""
        if existing and existing["valid"] and len(stored) == 33 and stored[0] == 1:
            seed = stored[1:]
        else:
            seed = secrets.token_bytes(32)
            await connection.execute(
                text(
                    "INSERT INTO crm.email_codes(user_id,purpose,code_hash,expires_at) "
                    "VALUES(:user,:purpose,:hash,now()+interval '10 minutes') "
                    "ON CONFLICT(user_id,purpose) DO UPDATE SET code_hash=EXCLUDED.code_hash,"
                    "expires_at=EXCLUDED.expires_at,attempts=0"
                ),
                {"user": user_id, "purpose": purpose, "hash": b"\x01" + seed},
            )
        code = code_from_seed(key, user_id, purpose, seed)
        await send_code(settings, email, code, purpose)


async def check_code(
    connection, key: bytes, user_id: UUID, purpose: str, code: str
) -> bool:
    row = (
        (
            await connection.execute(
                text(
                    "SELECT code_hash,expires_at>now() AS valid,attempts FROM crm.email_codes "
                    "WHERE user_id=:user AND purpose=:purpose FOR UPDATE"
                ),
                {"user": user_id, "purpose": purpose},
            )
        )
        .mappings()
        .first()
    )
    if not row or not row["valid"] or row["attempts"] >= 5:
        return False
    stored = bytes(row["code_hash"])
    matches = (
        hmac.compare_digest(code_from_seed(key, user_id, purpose, stored[1:]), code)
        if len(stored) == 33 and stored[0] == 1
        else hmac.compare_digest(stored, code_digest(key, user_id, purpose, code))
    )
    if not matches:
        await connection.execute(
            text(
                "UPDATE crm.email_codes SET attempts=attempts+1 WHERE user_id=:user AND purpose=:purpose"
            ),
            {"user": user_id, "purpose": purpose},
        )
        return False
    await connection.execute(
        text("DELETE FROM crm.email_codes WHERE user_id=:user AND purpose=:purpose"),
        {"user": user_id, "purpose": purpose},
    )
    return True


async def verify_email(
    service: IdentityService, key: bytes, user_id: UUID, code: str
) -> None:
    async with service.engine.begin() as connection:
        valid = await check_code(connection, key, user_id, "verify", code)
        if valid:
            await connection.execute(
                text(
                    "UPDATE crm.app_users SET email_verified_at=now(),updated_at=now() WHERE id=:user"
                ),
                {"user": user_id},
            )
    if not valid:
        raise AccessError(400, "invalid_or_expired_code")


async def reset_user(service: IdentityService, slug: str, email: str):
    async with service.engine.connect() as connection:
        org = await connection.scalar(
            text(
                "SELECT organization_id FROM crm.organization_directory WHERE slug=:slug"
            ),
            {"slug": slug},
        )
    if org is None:
        return None
    async with tenant_transaction(service.engine, org) as connection:
        return (
            (
                await connection.execute(
                    text(
                        "SELECT u.id,u.email FROM crm.app_users u JOIN crm.organization_memberships m ON m.user_id=u.id "
                        "WHERE m.org_id=:org AND m.status='active' AND u.email=:email AND u.password_hash IS NOT NULL "
                        "AND NOT EXISTS (SELECT 1 FROM crm.platform_operators p WHERE p.user_id=u.id)"
                    ),
                    {"org": org, "email": email},
                )
            )
            .mappings()
            .first()
        )


async def request_reset(
    service: IdentityService, settings, key: bytes, slug: str, email: str,
    idempotency_key: UUID | None = None,
) -> None:
    if not settings.smtp_host or not settings.smtp_from:
        raise AccessError(503, "email_not_configured")
    user = await reset_user(service, slug, email)
    if user:
        try:
            await issue_code(service, settings, key, user["id"], user["email"], "reset", idempotency_key)
        except EmailDeliveryError:
            logger.warning("Password reset email delivery failed")


async def reset_password(
    service: IdentityService,
    key: bytes,
    slug: str,
    email: str,
    code: str,
    password: str,
) -> None:
    user = await reset_user(service, slug, email)
    new_hash = await service.passwords.hash(password)
    valid = False
    if user:
        async with service.engine.begin() as connection:
            await connection.execute(
                text("SELECT id FROM crm.app_users WHERE id=:user FOR UPDATE"),
                {"user": user["id"]},
            )
            valid = await check_code(connection, key, user["id"], "reset", code)
            if valid:
                await connection.execute(
                    text(
                        "UPDATE crm.app_users SET password_hash=:hash,password_change_required=false,email_verified_at=COALESCE(email_verified_at,now()),updated_at=now() WHERE id=:user"
                    ),
                    {"hash": new_hash, "user": user["id"]},
                )
                organizations = (
                    (
                        await connection.execute(
                            text(
                                "SELECT organization_id FROM crm.organization_directory"
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                for org in organizations:
                    await connection.execute(
                        text("SELECT set_config('app.org_id',:org,true)"),
                        {"org": str(org)},
                    )
                    await connection.execute(
                        text(
                            "UPDATE crm.auth_sessions s SET revoked_at=COALESCE(s.revoked_at,now()) "
                            "FROM crm.organization_memberships m WHERE s.org_id=:org AND m.org_id=s.org_id "
                            "AND m.id=s.membership_id AND m.user_id=:user"
                        ),
                        {"org": org, "user": user["id"]},
                    )
    if not valid:
        raise AccessError(400, "invalid_or_expired_code")
