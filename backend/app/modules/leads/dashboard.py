from datetime import timedelta

from fastapi import APIRouter, Request
from sqlalchemy import text

from ..identity.dependencies import User
from ..identity.service import AccessError
from .queries import JOINS, access, fields, lead_payload, visibility
from .section_access import restrict_lead_rows
from .reports import Range

router = APIRouter(prefix="/api/v1", tags=["Dashboard"])


@router.get("/dashboard")
async def dashboard(request: Request, user: User, requested: Range):
    async with access(request, user, "dashboard.view") as (connection, current):
        zone = await connection.scalar(
            text("SELECT timezone FROM crm.organizations WHERE id=:org"),
            {"org": current.org_id},
        )
        parameters = {
            "org": current.org_id,
            "member": current.member_id,
            "zone": zone or "UTC",
        }
        boundary = f"l.org_id=:org AND l.archived_at IS NULL AND {visibility(current)}"
        for key, operator, offset in (("start", ">=", ""), ("end", "<", "+1")):
            value = requested[0 if key == "start" else 1]
            if value is not None:
                parameters[key] = value
                boundary += f" AND l.received_at{operator}((CAST(:{key} AS date){offset})::timestamp AT TIME ZONE :zone)"
        comparison_end = requested[1]
        if comparison_end is None:
            comparison_end = await connection.scalar(
                text("SELECT (now() AT TIME ZONE :zone)::date"), parameters
            )
        comparison_start = requested[0]
        if comparison_start is None:
            comparison_start = comparison_end - timedelta(days=29)
        period_days = (comparison_end - comparison_start).days + 1
        if period_days < 1 or period_days > 366:
            raise AccessError(422, "invalid_date_range")
        previous_start = comparison_start - timedelta(days=period_days)
        previous_end = comparison_start - timedelta(days=1)
        parameters.update(
            period_start=comparison_start,
            period_end=comparison_end,
            previous_start=previous_start,
            previous_end=previous_end,
        )
        period_filter = (
            "l.received_at>=((CAST(:period_start AS date))::timestamp AT TIME ZONE :zone) "
            "AND l.received_at<((CAST(:period_end AS date)+1)::timestamp AT TIME ZONE :zone)"
        )
        previous_filter = (
            "l.received_at>=((CAST(:previous_start AS date))::timestamp AT TIME ZONE :zone) "
            "AND l.received_at<((CAST(:previous_end AS date))::timestamp AT TIME ZONE :zone)"
        )
        period = (
            (
                await connection.execute(
                    text(
                        "SELECT count(*) FILTER(WHERE "
                        + period_filter
                        + ") AS received,"
                        "count(*) FILTER(WHERE "
                        + period_filter
                        + " AND s.category='won') AS converted,"
                        "count(*) FILTER(WHERE "
                        + period_filter
                        + " AND s.category='lost') AS lost,"
                        "count(*) FILTER(WHERE "
                        + previous_filter
                        + ") AS previous_received,"
                        "count(*) FILTER(WHERE "
                        + previous_filter
                        + " AND s.category='won') AS previous_converted,"
                        "count(*) FILTER(WHERE "
                        + previous_filter
                        + " AND s.category='lost') AS previous_lost "
                        f"{JOINS} WHERE l.org_id=:org AND l.archived_at IS NULL AND {visibility(current)}"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        totals = (
            (
                await connection.execute(
                    text(
                        "SELECT count(*) AS total,"
                        "count(*) FILTER(WHERE (l.received_at AT TIME ZONE :zone)::date=(now() AT TIME ZONE :zone)::date) AS today,"
                        "count(*) FILTER(WHERE s.category='won') AS converted,"
                        "count(*) FILTER(WHERE s.category='lost') AS lost,"
                        "count(*) FILTER(WHERE s.category NOT IN ('won','lost')) AS open,"
                        "count(*) FILTER(WHERE l.assigned_membership_id IS NULL) AS unassigned,"
                        "count(*) FILTER(WHERE l.next_follow_up_at IS NULL AND s.category NOT IN ('won','lost')) AS unscheduled,"
                        "count(*) FILTER(WHERE l.next_follow_up_at>=now() AND s.category NOT IN ('won','lost')) AS upcoming,"
                        "count(*) FILTER(WHERE l.next_follow_up_at<now() AND s.category NOT IN ('won','lost')) AS overdue "
                        f"{JOINS} WHERE {boundary}"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        statuses = (
            (
                await connection.execute(
                    text(
                        f"SELECT s.id,s.name,s.color,s.category,count(*) AS count {JOINS} WHERE {boundary} GROUP BY s.id,s.name,s.color,s.category ORDER BY count DESC,s.name"
                    ),
                    parameters,
                )
            )
            .mappings()
            .all()
        )
        sources = (
            (
                await connection.execute(
                    text(
                        "SELECT l.source_provider AS name,count(*) AS count,"
                        "count(*) FILTER(WHERE s.category='won') AS converted,"
                        f"count(*) FILTER(WHERE s.category='lost') AS lost {JOINS} WHERE {boundary} "
                        "GROUP BY l.source_provider ORDER BY count DESC,l.source_provider LIMIT 20"
                    ),
                    parameters,
                )
            )
            .mappings()
            .all()
        )
        people = (
            (
                await connection.execute(
                    text(
                        "SELECT l.assigned_membership_id AS id,COALESCE(m.display_name,'Unassigned') AS name,count(*) AS total,"
                        "count(*) FILTER(WHERE s.category='won') AS converted,"
                        "count(*) FILTER(WHERE s.category='lost') AS lost,"
                        "count(*) FILTER(WHERE s.category NOT IN ('won','lost')) AS open,"
                        "count(*) FILTER(WHERE l.next_follow_up_at<now() AND s.category NOT IN ('won','lost')) AS overdue "
                        f"{JOINS} WHERE {boundary} GROUP BY l.assigned_membership_id,m.display_name "
                        "ORDER BY total DESC,name,l.assigned_membership_id LIMIT 20"
                    ),
                    parameters,
                )
            )
            .mappings()
            .all()
        )
        repeated = (
            (
                await connection.execute(
                    text(
                        f"WITH visible AS (SELECT l.id,l.phone,l.email FROM crm.leads l WHERE {boundary}),"
                        "contacts AS (SELECT id,'p:' || regexp_replace(phone,'[^0-9]','','g') AS contact FROM visible "
                        "WHERE length(regexp_replace(COALESCE(phone,''),'[^0-9]','','g'))>=7 UNION ALL "
                        "SELECT id,'e:' || lower(btrim(email)) FROM visible WHERE NULLIF(btrim(email),'') IS NOT NULL),"
                        "repeated AS (SELECT contact FROM contacts GROUP BY contact HAVING count(DISTINCT id)>1) "
                        "SELECT count(DISTINCT contacts.id) AS leads,count(DISTINCT contacts.contact) AS contacts "
                        "FROM contacts JOIN repeated USING(contact)"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        quality = (
            (
                await connection.execute(
                    text(
                        "SELECT count(*) FILTER(WHERE NULLIF(btrim(l.phone),'') IS NULL AND NULLIF(btrim(l.email),'') IS NULL) AS no_contact,"
                        "count(*) FILTER(WHERE NULLIF(btrim(l.city),'') IS NULL) AS no_city "
                        f"{JOINS} WHERE {boundary}"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        aging = (
            (
                await connection.execute(
                    text(
                        "SELECT count(*) FILTER(WHERE l.received_at>=now()-interval '3 days') AS days_0_3,"
                        "count(*) FILTER(WHERE l.received_at<now()-interval '3 days' AND l.received_at>=now()-interval '7 days') AS days_4_7,"
                        "count(*) FILTER(WHERE l.received_at<now()-interval '7 days' AND l.received_at>=now()-interval '14 days') AS days_8_14,"
                        "count(*) FILTER(WHERE l.received_at<now()-interval '14 days' AND l.received_at>=now()-interval '30 days') AS days_15_30,"
                        "count(*) FILTER(WHERE l.received_at<now()-interval '30 days') AS days_over_30,"
                        "count(*) FILTER(WHERE l.status_changed_at<now()-interval '7 days') AS unchanged_7_days "
                        f"{JOINS} WHERE {boundary} AND s.category NOT IN ('won','lost')"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        update_speed = (
            (
                await connection.execute(
                    text(
                        "WITH cohort AS (SELECT l.id,l.received_at FROM crm.leads l WHERE l.org_id=:org "
                        "AND l.archived_at IS NULL AND "
                        + visibility(current)
                        + " AND "
                        + period_filter
                        + "),"
                        "first_update AS (SELECT cohort.id,extract(epoch FROM (min(h.created_at)-cohort.received_at))/86400.0 AS days "
                        "FROM cohort JOIN crm.lead_status_history h ON h.org_id=:org AND h.lead_id=cohort.id "
                        "AND h.created_at>=cohort.received_at GROUP BY cohort.id,cohort.received_at) "
                        "SELECT count(*) AS updated,"
                        "round((avg(days))::numeric,1) AS average_days,"
                        "round((percentile_cont(0.5) WITHIN GROUP(ORDER BY days)::numeric),1) AS median_days "
                        "FROM first_update"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        response_activity = (
            (
                await connection.execute(
                    text(
                        f"WITH cohort AS (SELECT l.org_id,l.id,l.received_at FROM crm.leads l WHERE {boundary}), "
                        "activity AS (SELECT c.id,c.received_at,count(a.id) AS activities, "
                        "count(a.id) FILTER(WHERE a.outcome='connected') AS connected_activities, "
                        "min(a.created_at) FILTER(WHERE a.created_at>=c.received_at) AS first_activity, "
                        "min(a.created_at) FILTER(WHERE a.outcome='connected' AND a.created_at>=c.received_at) AS first_connected "
                        "FROM cohort c LEFT JOIN crm.lead_activities a ON a.org_id=c.org_id AND a.lead_id=c.id "
                        "GROUP BY c.id,c.received_at) "
                        "SELECT COALESCE(sum(activities),0)::bigint AS activities, "
                        "count(*) FILTER(WHERE activities>0) AS leads_with_activity, "
                        "COALESCE(sum(connected_activities),0)::bigint AS connected_activities, "
                        "count(*) FILTER(WHERE connected_activities>0) AS leads_connected, "
                        "round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (first_activity-received_at))/3600.0))::numeric,1) AS median_first_activity_hours, "
                        "round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM (first_connected-received_at))/3600.0))::numeric,1) AS median_first_connected_hours "
                        "FROM activity"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        outcomes = (
            (
                await connection.execute(
                    text(
                        "SELECT count(DISTINCT h.lead_id) FILTER(WHERE s.category='won') AS converted_leads,"
                        "count(DISTINCT h.lead_id) FILTER(WHERE s.category='lost') AS lost_leads,"
                        "count(*) FILTER(WHERE s.category='won') AS conversion_events,"
                        "count(*) FILTER(WHERE s.category='lost') AS loss_events "
                        "FROM crm.lead_status_history h JOIN crm.leads l ON l.org_id=h.org_id AND l.id=h.lead_id "
                        "JOIN crm.lead_statuses s ON s.org_id=h.org_id AND s.name=h.to_status "
                        "WHERE h.org_id=:org AND l.archived_at IS NULL AND "
                        + visibility(current)
                        + " "
                        "AND h.created_at>=((CAST(:period_start AS date))::timestamp AT TIME ZONE :zone) "
                        "AND h.created_at<((CAST(:period_end AS date)+1)::timestamp AT TIME ZONE :zone)"
                    ),
                    parameters,
                )
            )
            .mappings()
            .one()
        )
        stage_activity = (
            (
                await connection.execute(
                    text(
                        "SELECT h.to_status AS name,count(DISTINCT h.lead_id) AS leads,count(*) AS transitions "
                        "FROM crm.lead_status_history h JOIN crm.leads l ON l.org_id=h.org_id AND l.id=h.lead_id "
                        "WHERE h.org_id=:org AND l.archived_at IS NULL AND "
                        + visibility(current)
                        + " "
                        "AND h.created_at>=((CAST(:period_start AS date))::timestamp AT TIME ZONE :zone) "
                        "AND h.created_at<((CAST(:period_end AS date)+1)::timestamp AT TIME ZONE :zone) "
                        "GROUP BY h.to_status ORDER BY transitions DESC,h.to_status LIMIT 10"
                    ),
                    parameters,
                )
            )
            .mappings()
            .all()
        )
        trend = (
            (
                await connection.execute(
                    text(
                        "WITH days AS (SELECT generate_series("
                        "COALESCE(CAST(:trend_end AS date),(now() AT TIME ZONE :zone)::date)-29,"
                        "COALESCE(CAST(:trend_end AS date),(now() AT TIME ZONE :zone)::date),interval '1 day')::date AS day),"
                        "counts AS (SELECT (l.received_at AT TIME ZONE :zone)::date AS day,count(*) AS received,"
                        "count(*) FILTER(WHERE s.category='won') AS converted "
                        f"{JOINS} WHERE {boundary} AND l.received_at>=((COALESCE(CAST(:trend_end AS date),"
                        "(now() AT TIME ZONE :zone)::date)-29)::timestamp AT TIME ZONE :zone) "
                        "GROUP BY (l.received_at AT TIME ZONE :zone)::date) "
                        "SELECT days.day,COALESCE(counts.received,0) AS received,COALESCE(counts.converted,0) AS converted "
                        "FROM days LEFT JOIN counts USING(day) ORDER BY days.day"
                    ),
                    {**parameters, "trend_end": requested[1]},
                )
            )
            .mappings()
            .all()
        )
        recent = []
        if "leads.view" in current.permissions:
            rows = (
                await connection.execute(
                    text(
                        f"SELECT {fields(current)} {JOINS} WHERE {boundary} ORDER BY l.received_at DESC,l.id DESC LIMIT 5"
                    ),
                    parameters,
                )
            ).mappings().all()
            recent = [
                lead_payload(row)
                for row in await restrict_lead_rows(connection, current, rows)
            ]
        return {
            **dict(totals),
            "timezone": parameters["zone"],
            "repeat_leads": repeated["leads"],
            "repeat_contacts": repeated["contacts"],
            "people": [dict(row) for row in people],
            "trend": [dict(row) for row in trend],
            "statuses": [dict(row) for row in statuses],
            "sources": [dict(row) for row in sources],
            "recent": recent,
            "period": {
                **dict(period),
                "start": comparison_start,
                "end": comparison_end,
                "previous_start": previous_start,
                "previous_end": previous_end,
            },
            "quality": dict(quality),
            "aging": dict(aging),
            "update_speed": dict(update_speed),
            "response_activity": dict(response_activity),
            "outcomes": dict(outcomes),
            "stage_activity": [dict(row) for row in stage_activity],
        }
