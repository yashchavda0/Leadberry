from contextlib import asynccontextmanager

from fastapi import Request
from sqlalchemy import text

from ...core.database import tenant_transaction
from ...core.phone import normalize_phone
from ..identity.service import AccessError, Principal, effective_access


def lead_payload(row) -> dict:
    result = dict(row)
    if isinstance(result.get("phone"), str):
        result["phone"] = normalize_phone(result["phone"])
    return result


@asynccontextmanager
async def access(request: Request, user: Principal, permission: str):
    async with tenant_transaction(
        request.app.state.database_engine, user.org_id, user.member_id
    ) as connection:
        # Shared locks let lead requests run concurrently while access writers use an exclusive lock.
        await connection.execute(
            text("SELECT id FROM crm.organizations WHERE id=:org FOR SHARE"),
            {"org": user.org_id},
        )
        owner, codes, scope, identity = await effective_access(
            connection, user.org_id, user.member_id
        )
        current = Principal(
            user.org_id, user.member_id, user.session_id, identity, owner, codes, scope
        )
        if permission not in codes:
            raise AccessError(403, "permission_denied")
        yield connection, current


def visibility(user: Principal) -> str:
    own = (
        "(l.assigned_membership_id=:member OR EXISTS("
        "SELECT 1 FROM crm.lead_access_grants grant_row "
        "WHERE grant_row.org_id=l.org_id AND grant_row.lead_id=l.id "
        "AND grant_row.membership_id=:member))"
    )
    if user.data_scope == "all":
        return "TRUE"
    if user.data_scope == "team":
        return (
            f"({own} OR EXISTS(SELECT 1 FROM crm.team_memberships tm JOIN crm.teams t "
            "ON t.org_id=tm.org_id AND t.id=tm.team_id AND t.is_active "
            "WHERE tm.org_id=l.org_id AND tm.membership_id=:member AND tm.team_id=l.team_id))"
        )
    return own


def page_duplicate_matches(pii: bool) -> str:
    matches = (
        "SELECT page.id AS lead_id, candidate.id AS duplicate_id "
        "FROM lead_page page JOIN candidates candidate ON candidate.match_copy=page.match_copy"
    )
    if pii:
        matches += (
            " UNION SELECT page.id, candidate.id FROM lead_page page JOIN candidates candidate "
            "ON candidate.match_phone=page.match_phone WHERE page.match_phone IS NOT NULL"
            " UNION SELECT page.id, candidate.id FROM lead_page page JOIN candidates candidate "
            "ON candidate.match_email=page.match_email WHERE page.match_email IS NOT NULL"
        )
    return matches


def fields(user: Principal, duplicate_count: str | None = None) -> str:
    pii = "leads.pii.view" in user.permissions
    contacts = (
        "l.phone,l.email,l.address,l.enquiry,l.custom_fields"
        if pii
        else "NULL::text AS phone,NULL::text AS email,NULL::text AS address,NULL::text AS enquiry,'{}'::jsonb AS custom_fields"
    )
    contact_matches = (
        " OR (crm.repeat_phone_key(l.phone) IS NOT NULL AND crm.repeat_phone_key(duplicate.phone)=crm.repeat_phone_key(l.phone))"
        " OR (NULLIF(lower(btrim(l.email)), '') IS NOT NULL AND lower(btrim(duplicate.email))=NULLIF(lower(btrim(l.email)), ''))"
        if pii
        else ""
    )
    duplicate_count = duplicate_count or (
        "(SELECT count(*) FROM crm.leads duplicate "
        f"WHERE duplicate.org_id=l.org_id AND duplicate.archived_at IS NULL AND {visibility(user).replace('l.', 'duplicate.')} AND ("
        "COALESCE(duplicate.copy_group_id,duplicate.id)=COALESCE(l.copy_group_id,l.id)"
        f"{contact_matches}))"
    )
    return (
        "l.id,l.name,l.company,l.city,l.state,l.product,l.source_provider,l.source_record_id,l.status_id,"
        "l.integration_id,a.name AS source_account_name,l.backfill_id,"
        "s.name AS status,s.color AS status_color,l.assigned_membership_id,m.display_name AS assignee,"
        "l.team_id,t.name AS team_name,l.form_team_id,l.form_revision,l.tags,l.next_follow_up_at,l.archived_at,l.row_version,l.received_at,l.updated_at,l.status_changed_at,"
        "(SELECT count(*) FROM crm.lead_enquiries e WHERE e.org_id=l.org_id AND e.lead_id=l.id) AS enquiry_count,"
        "(SELECT count(*) FROM crm.lead_enquiries e WHERE e.org_id=l.org_id AND e.lead_id=l.id AND e.reviewed_at IS NULL) AS pending_enquiry_count,"
        "(SELECT max(e.received_at) FROM crm.lead_enquiries e WHERE e.org_id=l.org_id AND e.lead_id=l.id) AS latest_enquiry_at,"
        f"{duplicate_count} AS duplicate_lead_count,"
        f"{contacts},{'false' if pii else 'true'} AS pii_redacted"
    )


JOINS = (
    "FROM crm.leads l JOIN crm.lead_statuses s ON s.org_id=l.org_id AND s.id=l.status_id "
    "LEFT JOIN crm.organization_memberships m ON m.org_id=l.org_id AND m.id=l.assigned_membership_id "
    "LEFT JOIN crm.marketplace_accounts a ON a.org_id=l.org_id AND a.id=l.integration_id "
    "LEFT JOIN crm.teams t ON t.org_id=l.org_id AND t.id=l.team_id "
)
