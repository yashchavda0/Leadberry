import asyncio
from datetime import datetime, timezone
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    FrameBreak,
    PageTemplate,
    Paragraph,
    Spacer,
)
from sqlalchemy import text

from ..identity.dependencies import User
from ..identity.service import AccessError, audit
from .filters import LeadFilters, filter_conditions, lead_filters
from .form_schema import LeadFormSchema, field_value, field_visible
from .forms import current_form, form_for_team
from .queries import JOINS, access, fields, lead_payload
from .routes import get_lead
from .section_access import accessible_team_id, restrict_lead_rows

router = APIRouter(prefix="/api/v1", tags=["Leads"])
EXPORT_LIMIT = 50_000
BATCH_SIZE = 2_000
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DATE_FORMAT = "yyyy-mm-dd hh:mm"
# (key, header, width, contact data hidden without leads.pii.view)
COLUMNS = (
    ("name", "Name", 28, False),
    ("company", "Company", 28, False),
    ("phone", "Phone", 18, True),
    ("email", "Email", 28, True),
    ("city", "City", 16, False),
    ("state", "State", 16, False),
    ("address", "Address", 36, True),
    ("product", "Product", 28, False),
    ("enquiry", "Enquiry", 48, True),
    ("status", "Status", 16, False),
    ("assignee", "Assignee", 20, False),
    ("source_provider", "Source", 14, False),
    ("source_account_name", "Connection", 22, False),
    ("source_record_id", "Source record ID", 22, False),
    ("tags", "Tags", 22, False),
    ("received_at", "Received", 18, False),
    ("created_at", "Added to CRM", 18, False),
    ("status_changed_at", "Status changed", 18, False),
    ("next_follow_up_at", "Next follow-up", 18, False),
)


def text_cell(sheet, value: str) -> Cell:
    cell = WriteOnlyCell(sheet, value=ILLEGAL_CHARACTERS_RE.sub("", value))
    # Provider-supplied text such as "=HYPERLINK(...)" must never be evaluated as a formula.
    cell.data_type = "s"
    return cell


def value_cell(sheet, value, zone: ZoneInfo) -> Cell | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        cell = WriteOnlyCell(sheet, value=value.astimezone(zone).replace(tzinfo=None))
        cell.number_format = DATE_FORMAT
        return cell
    if isinstance(value, bool):
        return text_cell(sheet, "Yes" if value else "No")
    if isinstance(value, (int, float)):
        return WriteOnlyCell(sheet, value=value)
    if isinstance(value, (list, tuple)):
        return text_cell(sheet, ", ".join(str(item) for item in value))
    return text_cell(sheet, str(value))


def single_lead_sections(
    lead: dict, definition: LeadFormSchema, pii: bool,
    visible_sections: set[str] | None = None,
    visible_fields: set[str] | None = None,
):
    form_fields = {f"{field.source}:{field.key}": field for field in definition.fields}
    sensitive = {"phone", "email", "address", "enquiry"}
    sections = []
    for section in definition.sections:
        if visible_sections is not None and section.id not in visible_sections:
            continue
        rows = []
        for key in section.fields:
            if visible_fields is not None and key not in visible_fields:
                continue
            field = form_fields[key]
            if not pii and (field.source == "custom" or field.key in sensitive):
                continue
            if field_visible(field, form_fields, lead):
                rows.append((field.label, field_value(key, lead)))
        if rows:
            sections.append((section.label, rows))
    return sections


def single_lead_excel(sections, zone: ZoneInfo) -> bytes:
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Lead details")
    sheet.column_dimensions["A"].width = 28
    sheet.column_dimensions["B"].width = 60
    for title, rows in sections:
        heading = text_cell(sheet, title)
        heading.font = Font(bold=True)
        sheet.append([heading])
        for label, value in rows:
            sheet.append([text_cell(sheet, label), value_cell(sheet, value, zone)])
        sheet.append([])
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def single_lead_pdf(sections, zone: ZoneInfo) -> bytes:
    buffer = BytesIO()
    width, height = A4
    margin, gutter = 36, 20
    column_width = (width - 2 * margin - gutter) / 2
    frames = [
        Frame(
            margin + index * (column_width + gutter),
            margin,
            column_width,
            height - 2 * margin,
            leftPadding=0,
            rightPadding=0,
            topPadding=10,
            bottomPadding=0,
        )
        for index in range(2)
    ]
    document = BaseDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
    )

    def page_header(canvas, document):
        if len(sections) == 1:
            canvas.setFont("Helvetica-Bold", 9)
            canvas.drawString(margin, height - margin + 2, str(sections[0][0]))

    document.addPageTemplates(
        PageTemplate(id="lead", frames=frames, onPage=page_header)
    )
    styles = getSampleStyleSheet()
    styles["Heading3"].textColor = colors.HexColor("#292449")
    story = []
    for index, (title, rows) in enumerate(sections):
        if index:
            story.append(FrameBreak())
        story.append(Paragraph(escape(str(title)), styles["Heading3"]))
        for label, value in rows:
            if isinstance(value, datetime):
                value = value.astimezone(zone).strftime("%Y-%m-%d %H:%M")
            elif isinstance(value, bool):
                value = "Yes" if value else "No"
            elif isinstance(value, (list, tuple)):
                value = ", ".join(str(item) for item in value)
            story.append(Paragraph(f"<b>{escape(str(label))}</b>", styles["BodyText"]))
            text = escape(str(value if value is not None and value != "" else "-"))
            story.append(Paragraph(text.replace("\n", "<br/>"), styles["BodyText"]))
            story.append(Spacer(1, 6))
    if not story:
        story.append(Paragraph("No lead details available.", styles["BodyText"]))
    document.build(story)
    return buffer.getvalue()


@router.get("/leads/{lead_id}/export")
async def export_single_lead(
    lead_id: UUID, request: Request, user: User, format: Literal["pdf", "xlsx"] = "pdf"
):
    resources = request.app.state.process_resources
    await resources.acquire_export()
    try:
        async with access(request, user, "leads.download") as (connection, current):
            if "leads.view" not in current.permissions:
                raise AccessError(403, "permission_denied")
            lead = await get_lead(connection, current, lead_id)
            form = await current_form(
                connection,
                current.org_id,
                team_id=lead["form_team_id"],
                revision=lead["form_revision"] if lead["form_revision"] else None,
            )
            access_team = await accessible_team_id(
                connection,
                current,
                lead["form_team_id"] or lead["team_id"],
            )
            if lead["form_team_id"] is not None and access_team is None:
                raise AccessError(403, "team_form_access_required")
            definition = LeadFormSchema.model_validate(form["definition"])
            projected = form_for_team(form["definition"], access_team)
            sections = single_lead_sections(
                lead, definition, "leads.pii.view" in current.permissions,
                {section["id"] for section in projected["sections"]},
                {f"{field['source']}:{field['key']}" for field in projected["fields"]},
            )
            try:
                timezone_name = await connection.scalar(
                    text("SELECT timezone FROM crm.organizations WHERE id=:org"),
                    {"org": current.org_id},
                )
                zone = ZoneInfo(timezone_name or "UTC")
            except (ZoneInfoNotFoundError, ValueError):
                zone = ZoneInfo("UTC")
            await audit(
                connection,
                current.org_id,
                current.member_id,
                "lead.downloaded",
                lead_id,
            )
        content = await resources.run_export(
            single_lead_pdf if format == "pdf" else single_lead_excel, sections, zone
        )
        return Response(
            content,
            media_type="application/pdf" if format == "pdf" else XLSX,
            headers={
                "Content-Disposition": f'attachment; filename="lead-{lead_id}.{format}"',
                "Cache-Control": "no-store",
            },
        )
    finally:
        resources.release_export()


def create_lead_workbook(headers: list[str], widths: list[int]):
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Leads")
    sheet.freeze_panes = "A2"
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    bold = Font(bold=True)
    header_cells = [text_cell(sheet, header) for header in headers]
    for cell in header_cells:
        cell.font = bold
    sheet.append(header_cells)
    return workbook, sheet


def append_lead_rows(sheet, rows, columns, custom, zone: ZoneInfo) -> None:
    for row in rows:
        row = lead_payload(row)
        values = [row[column[0]] for column in columns] + [
            (row["custom_fields"] or {}).get(field["field_key"]) for field in custom
        ]
        sheet.append([value_cell(sheet, value, zone) for value in values])


def serialize_lead_workbook(workbook, sheet, headers: list[str], count: int) -> bytes:
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{count + 1}"
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


@router.get("/leads/export")
async def export_leads(
    request: Request,
    user: User,
    filters: Annotated[LeadFilters, Depends(lead_filters)],
):
    resources = request.app.state.process_resources
    await resources.acquire_export()
    try:
        return await _build_lead_export(request, user, filters, resources)
    finally:
        resources.release_export()


async def _build_lead_export(request, user, filters, resources):
    async with access(request, user, "leads.export") as (connection, current):
        if "leads.view" not in current.permissions:
            raise AccessError(403, "permission_denied")
        conditions, parameters = filter_conditions(current, filters)
        try:
            zone = ZoneInfo(
                await connection.scalar(
                    text("SELECT timezone FROM crm.organizations WHERE id=:org"),
                    {"org": current.org_id},
                )
                or "UTC"
            )
        except (ZoneInfoNotFoundError, ValueError):
            zone = ZoneInfo("UTC")
        pii = "leads.pii.view" in current.permissions
        columns = [column for column in COLUMNS if pii or not column[3]]
        custom = (
            (
                await connection.execute(
                    text(
                        "SELECT field_key,label FROM crm.lead_custom_fields WHERE org_id=:org AND is_active "
                        "ORDER BY position,label"
                    ),
                    {"org": current.org_id},
                )
            )
            .mappings()
            .all()
            if pii
            else []
        )
        headers = [column[1] for column in columns] + [
            field["label"] for field in custom
        ]
        widths = [column[2] for column in columns] + [20] * len(custom)
        workbook, sheet = await resources.run_export(
            create_lead_workbook, headers, widths
        )
        count, cursor = 0, None
        while True:
            batch = list(conditions)
            if cursor:
                batch.append("(l.received_at,l.id)<(:moment,:last)")
            rows = (
                (
                    await connection.execute(
                        text(
                            f"SELECT {fields(current)},l.created_at {JOINS} WHERE {' AND '.join(batch)} "
                            "ORDER BY l.received_at DESC,l.id DESC LIMIT :limit"
                        ),
                        {
                            **parameters,
                            "limit": BATCH_SIZE,
                            **(
                                {"moment": cursor[0], "last": cursor[1]}
                                if cursor
                                else {}
                            ),
                        },
                    )
                )
                .mappings()
                .all()
            )
            rows = await restrict_lead_rows(connection, current, rows)
            count += len(rows)
            if count > EXPORT_LIMIT:
                raise AccessError(422, "lead_export_too_large")
            await resources.run_export(
                append_lead_rows, sheet, rows, columns, custom, zone
            )
            if len(rows) < BATCH_SIZE:
                break
            cursor = (rows[-1]["received_at"], rows[-1]["id"])
        await audit(
            connection,
            current.org_id,
            current.member_id,
            "leads.exported",
            filters.backfill_id,
        )
    content = await resources.run_export(
        serialize_lead_workbook, workbook, sheet, headers, count
    )
    stamp = datetime.now(timezone.utc).astimezone(zone).strftime("%Y%m%d-%H%M")
    name = f"{'imported-leads' if filters.backfill_id else 'leads'}-{stamp}.xlsx"
    return Response(
        content,
        media_type=XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
