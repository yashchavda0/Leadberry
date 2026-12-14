from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Header, Request, Response
from sqlalchemy import text

from ...core.database import tenant_transaction

from .access import accept_invite
from .dependencies import User, identity, public_throttle, set_session
from .email_codes import issue_code, request_reset, reset_password, verify_email
from .email_delivery import EmailDeliveryError
from .memberships import invitation_key
from .schemas import (
    AcceptInvite,
    EmailCodeInput,
    HeartbeatInput,
    Login,
    PasswordChangeInput,
    PasswordResetConfirm,
    PasswordResetRequest,
    ProfileInput,
)
from .security import CSRF_COOKIE, SESSION_COOKIE
from .service import AccessError

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login")
async def login(body: Login, request: Request, response: Response):
    service = await public_throttle(
        request, "login", f"{body.organization_slug}:{body.email}"
    )
    return set_session(request, response, await service.login(body))


@router.post("/accept-invite")
async def accept_invitation(body: AcceptInvite, request: Request, response: Response):
    service = await public_throttle(request, "invite")
    return set_session(request, response, await accept_invite(service, body))


@router.post("/refresh")
async def refresh(
    request: Request,
    response: Response,
    csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
):
    service = await public_throttle(request, "refresh")
    token = request.cookies.get(SESSION_COOKIE)
    csrf = csrf_token
    if not token:
        raise AccessError(401, "authentication_required")
    if not csrf:
        raise AccessError(403, "csrf_required")
    return set_session(request, response, await service.refresh(token, csrf))


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, user: User):
    await identity(request).logout(user)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


@router.post("/password", status_code=204)
async def change_password(body: PasswordChangeInput, request: Request, user: User):
    await identity(request).change_password(
        user,
        body.current_password.get_secret_value(),
        body.new_password.get_secret_value(),
    )


@router.post("/email-verification/request", status_code=204)
async def request_email_verification(
    request: Request,
    user: User,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
):
    service = await public_throttle(
        request, "email-verification-send", str(user.user_id)
    )
    if not user.email_verification_required:
        return
    async with service.engine.connect() as connection:
        email = await connection.scalar(
            text("SELECT email FROM crm.app_users WHERE id=:user"),
            {"user": user.user_id},
        )
    try:
        await issue_code(
            service,
            request.app.state.configuration,
            invitation_key(request),
            user.user_id,
            email,
            "verify",
            idempotency_key,
        )
    except EmailDeliveryError:
        raise AccessError(503, "email_delivery_unavailable") from None


@router.post("/email-verification/confirm", status_code=204)
async def confirm_email_verification(
    body: EmailCodeInput, request: Request, user: User
):
    service = await public_throttle(
        request, "email-verification-confirm", str(user.user_id)
    )
    await verify_email(
        service, invitation_key(request), user.user_id, body.code.get_secret_value()
    )


@router.post("/password-reset/request", status_code=202)
async def request_password_reset(
    body: PasswordResetRequest,
    request: Request,
    idempotency_key: Annotated[UUID | None, Header(alias="Idempotency-Key")] = None,
):
    service = await public_throttle(
        request, "password-reset-send", f"{body.organization_slug}:{body.email}"
    )
    await request_reset(
        service,
        request.app.state.configuration,
        invitation_key(request),
        body.organization_slug,
        str(body.email),
        idempotency_key,
    )
    return {"status": "requested"}


@router.post("/password-reset/confirm", status_code=204)
async def confirm_password_reset(body: PasswordResetConfirm, request: Request):
    service = await public_throttle(
        request, "password-reset-confirm", f"{body.organization_slug}:{body.email}"
    )
    await reset_password(
        service,
        invitation_key(request),
        body.organization_slug,
        str(body.email),
        body.code.get_secret_value(),
        body.new_password.get_secret_value(),
    )


@router.post("/session/activity")
async def session_activity(body: HeartbeatInput, request: Request, user: User):
    return await identity(request).touch_session(user, body.heartbeat_id)


@router.get("/me")
async def me(request: Request, user: User):
    async with tenant_transaction(
        request.app.state.database_engine, user.org_id
    ) as connection:
        member = (
            (
                await connection.execute(
                    text(
                        "SELECT landing_page,display_name FROM crm.organization_memberships WHERE org_id=:org AND id=:member"
                    ),
                    {"org": user.org_id, "member": user.member_id},
                )
            )
            .mappings()
            .one()
        )
    timing = await identity(request).session_timing(user)
    return {
        "organization_id": user.org_id,
        "membership_id": user.member_id,
        "session_id": user.session_id,
        "user_id": user.user_id,
        "is_owner": user.is_owner,
        "permissions": sorted(user.permissions),
        "data_scope": user.data_scope,
        "landing_page": member["landing_page"],
        "display_name": member["display_name"],
        "access_mode": user.access_mode,
        "password_change_required": user.password_change_required,
        "email_verification_required": user.email_verification_required,
        **timing,
    }


@router.get("/profile")
async def profile(request: Request, user: User):
    async with tenant_transaction(identity(request).engine, user.org_id) as connection:
        member = (
            (
                await connection.execute(
                    text(
                        "SELECT m.display_name,m.phone,m.job_title,m.date_of_birth,m.gender,m.address,m.city,m.state,u.email FROM crm.organization_memberships m "
                        "JOIN crm.app_users u ON u.id=m.user_id WHERE m.org_id=:org AND m.id=:member"
                    ),
                    {"org": user.org_id, "member": user.member_id},
                )
            )
            .mappings()
            .one()
        )
    return dict(member)


@router.put("/profile", status_code=204)
async def update_profile(body: ProfileInput, request: Request, user: User):
    async with tenant_transaction(identity(request).engine, user.org_id) as connection:
        result = await connection.execute(
            text(
                "UPDATE crm.organization_memberships SET display_name=:display_name,phone=:phone,"
                "job_title=:job_title,date_of_birth=:date_of_birth,gender=:gender,address=:address,city=:city,state=:state,"
                "updated_at=now() WHERE org_id=:org AND id=:member AND status='active'"
            ),
            {**body.model_dump(), "org": user.org_id, "member": user.member_id},
        )
        if result.rowcount != 1:
            raise AccessError(403, "permission_denied")
