import json
from uuid import UUID, uuid4

from sqlalchemy import text


async def match_contact(connection, org_id: UUID, phone: str, email: str):
    phone_key = await connection.scalar(
        text("SELECT crm.repeat_phone_key(:phone)"), {"phone": phone or ""}
    )
    if not phone_key or not 7 <= len(phone_key) <= 15:
        phone_key = None
    email_key = (email or "").strip().lower() or None
    keys = sorted(
        f"{org_id}:{kind}:{value}"
        for kind, value in (("phone", phone_key), ("email", email_key))
        if value
    )
    for key in keys:
        await connection.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": key},
        )
    if not keys:
        return []
    result = await connection.execute(
        text(
            "SELECT id,archived_at FROM crm.leads WHERE org_id=:org AND "
            "((CAST(:phone AS text) IS NOT NULL AND crm.repeat_phone_key(phone)=:phone) "
            "OR (CAST(:email AS text) IS NOT NULL AND lower(btrim(email))=:email)) "
            "ORDER BY id LIMIT 100"
        ),
        {"org": org_id, "phone": phone_key, "email": email_key},
    )
    return result.mappings().all()


async def classify_contact(connection, org_id: UUID, phone: str, email: str):
    matches = await match_contact(connection, org_id, phone, email)
    if not matches:
        return {"kind": "new", "lead_id": None, "reason": None}

    active = [row for row in matches if row["archived_at"] is None]
    archived = [row for row in matches if row["archived_at"] is not None]
    if len(active) == 1 and not archived:
        return {"kind": "match", "lead_id": active[0]["id"], "reason": None}
    if archived:
        return {
            "kind": "review",
            "lead_id": archived[0]["id"] if len(archived) == 1 else None,
            "reason": "archived",
        }
    return {
        "kind": "review",
        "lead_id": None,
        "reason": "conflict" if len(active) > 1 else "ambiguous",
    }


async def record_new_enquiry(
    connection,
    org_id: UUID,
    lead_id: UUID,
    *,
    product: str,
    enquiry: str,
    source_provider: str,
    source_record_id: str | None = None,
    answers: dict | None = None,
    form_team_id: UUID | None = None,
    form_revision: int | None = None,
    team_id: UUID | None = None,
):
    enquiry_id = await connection.scalar(
        text("""
            INSERT INTO crm.lead_enquiries
              (org_id, lead_id, product, enquiry, source_provider, received_at, created_at, reviewed_at,
               answers, form_team_id, form_revision, team_id)
            VALUES(:org, :lead, :product, :enquiry, :source, now(), now(), NULL,
                   CAST(:answers AS jsonb), :form_team_id, :form_revision, :team_id)
            RETURNING id
        """),
        {
            "org": org_id,
            "lead": lead_id,
            "product": product or "",
            "enquiry": enquiry or "",
            "source": source_provider,
            "answers": (
                json.dumps(answers, default=str) if answers is not None else None
            ),
            "form_team_id": form_team_id,
            "form_revision": form_revision,
            "team_id": team_id,
        },
    )
    await connection.execute(
        text(
            "UPDATE crm.leads SET row_version=row_version+1,updated_at=now() WHERE org_id=:org AND id=:lead"
        ),
        {"org": org_id, "lead": lead_id},
    )
    return enquiry_id


async def queue_enquiry_review(
    connection,
    org_id: UUID,
    *,
    channel: str,
    values: dict,
    reason: str,
    lead_id: UUID | None = None,
    membership_id: UUID | None = None,
    source_record_id: str | None = None,
):
    review_id = uuid4()
    await connection.execute(
        text("""
            INSERT INTO crm.lead_enquiry_reviews
              (org_id,id,lead_id,channel,name,company,phone,email,product,enquiry,
               source_provider,source_record_id,payload,reason,created_by,received_at)
            VALUES(:org,:id,:lead,:channel,:name,:company,:phone,:email,:product,:enquiry,
                   :source_provider,:source_record_id,CAST(:payload AS jsonb),:reason,:created_by,now())
        """),
        {
            "org": org_id,
            "id": review_id,
            "lead": lead_id,
            "channel": channel,
            "name": values.get("name") or "",
            "company": values.get("company") or "",
            "phone": values.get("phone") or "",
            "email": values.get("email") or "",
            "product": values.get("product") or "",
            "enquiry": values.get("enquiry") or "",
            "source_provider": values.get("source_provider") or channel,
            "source_record_id": source_record_id,
            "payload": json.dumps(values, default=str),
            "reason": reason,
            "created_by": membership_id,
        },
    )
    return review_id
