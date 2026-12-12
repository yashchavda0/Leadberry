from unittest.mock import AsyncMock, MagicMock
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.leads.form_schema import (
    FormCondition,
    FormField,
    LeadFormSchema,
    answered,
    default_form,
    field_visible,
    validate_answer,
)
from app.modules.leads.routes import apply_status_rules, validate_custom_field_values
from app.modules.identity.service import AccessError
from app.modules.leads.forms import validate_form_answers


def test_default_form_keeps_empty_and_filled_fields_together():
    schema = default_form(
        [
            {
                "field_key": "budget",
                "label": "Budget",
                "field_type": "number",
                "options": [],
            }
        ]
    )
    assert len(schema.sections) == 1
    assert "custom:budget" in schema.sections[0].fields
    assert "builtin:email" in schema.sections[0].fields
    assert LeadFormSchema.model_validate(schema.model_dump()) == schema


@pytest.mark.parametrize(
    "invalid", ["duplicate", "missing", "identity", "cycle", "unknown"]
)
def test_layout_rejects_invalid_placements_and_rules(invalid):
    payload = default_form([]).model_dump()
    if invalid == "duplicate":
        payload["sections"][0]["fields"].append("builtin:name")
    elif invalid == "missing":
        payload["sections"][0]["fields"].remove("builtin:company")
    elif invalid == "identity":
        payload["sections"][0]["fields"].remove("builtin:email")
        payload["sections"].append(
            {"id": "other", "label": "Other", "fields": ["builtin:email"]}
        )
    else:
        payload["fields"].append(
            {
                "key": "answer",
                "source": "custom",
                "label": "Answer",
                "visible_when": {
                    "field": (
                        "custom:answer" if invalid == "cycle" else "custom:unknown"
                    ),
                    "operator": "empty",
                },
            }
        )
        payload["sections"][0]["fields"].append("custom:answer")
    with pytest.raises(ValidationError):
        LeadFormSchema.model_validate(payload)


@pytest.mark.parametrize("value", ["Best case", "", True, False, 0, 1.5, None])
def test_visibility_condition_accepts_comparison_values(value):
    assert FormCondition(field="custom:scenario", operator="equals", value=value).value == value


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_visibility_condition_rejects_nonfinite_numbers(value):
    with pytest.raises(ValidationError):
        FormCondition(field="custom:scenario", operator="equals", value=value)


def test_duplicate_field_labels_are_rejected():
    schema = default_form([]).model_dump()
    schema["fields"] += [
        {"source": "custom", "key": "first", "label": "Budget", "field_type": "text", "options": []},
        {"source": "custom", "key": "second", "label": " budget ", "field_type": "text", "options": []},
    ]
    schema["sections"][0]["fields"] += ["custom:first", "custom:second"]
    with pytest.raises(ValidationError):
        LeadFormSchema.model_validate(schema)


def test_choice_fields_support_more_than_100_options():
    choices = [f"Option {index}" for index in range(120)]
    field = FormField(source="custom", key="choices", label="Choices", field_type="checkboxes", options=choices)
    validate_answer(field, choices)
    assert len(field.options) == 120


def test_choice_fields_reject_more_than_1000_selections():
    options = [f"Option {index}" for index in range(1000)]
    selections = [f"Option {index}" for index in range(1001)]
    field = FormField(source="custom", key="choices", label="Choices", field_type="multiselect", options=options)
    with pytest.raises(ValueError):
        validate_answer(field, selections)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,value", [("radio", "Powder-Free"), ("checkboxes", ["Powder-Free"])])
async def test_custom_field_validation_accepts_configured_choices(kind, value):
    result = MagicMock()
    result.mappings.return_value.all.return_value = [
        {"field_key": "choice", "label": "Choice", "field_type": kind, "options": ["Powder-Free"]}
    ]
    connection = MagicMock()
    connection.execute = AsyncMock(return_value=result)
    await validate_custom_field_values(connection, uuid4(), {"choice": value})
    with pytest.raises(AccessError) as error:
        await validate_custom_field_values(connection, uuid4(), {"choice": "Other"})
    assert error.value.code == "invalid_custom_field_value"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "revision,values,expected",
    [
        ("2", {"choice": "Powder-Free", "quantity": 5}, None),
        ("2", {"choice": "Other", "quantity": 5}, "invalid_custom_field_value"),
        ("2", {"choice": "Powder-Free", "quantity": 2}, "invalid_custom_field_value"),
        ("2", {"quantity": 5}, "lead_form_required_fields_missing"),
        ("1", {"choice": "Powder-Free", "quantity": 5}, "lead_form_revision_conflict"),
    ],
)
async def test_published_form_enforces_configured_rules(monkeypatch, revision, values, expected):
    definition = default_form([]).model_dump()
    definition["fields"].extend([
        {"source": "custom", "key": "choice", "label": "Choice", "field_type": "radio", "options": ["Powder-Free"], "required": True},
        {"source": "custom", "key": "quantity", "label": "Quantity", "field_type": "number", "minimum": 5},
    ])
    definition["sections"][0]["fields"].extend(["custom:choice", "custom:quantity"])
    monkeypatch.setattr(
        "app.modules.leads.forms.current_form",
        AsyncMock(return_value={"revision": 2, "definition": definition}),
    )
    request = SimpleNamespace(headers={"X-Lead-Form-Revision": revision})
    answers = {"name": "Buyer", "custom_fields": values}
    if expected:
        with pytest.raises(AccessError) as error:
            await validate_form_answers(None, uuid4(), request, answers)
        assert error.value.code == expected
    else:
        await validate_form_answers(None, uuid4(), request, answers)


@pytest.mark.asyncio
async def test_published_form_required_rule_respects_visibility_and_changed_sections(monkeypatch):
    definition = default_form([]).model_dump()
    definition["fields"].extend([
        {"source": "custom", "key": "show_details", "label": "Show details", "field_type": "boolean"},
        {"source": "custom", "key": "details", "label": "Details", "required": True,
         "visible_when": {"field": "custom:show_details", "operator": "equals", "value": True}},
    ])
    definition["sections"][0]["fields"].extend(["custom:show_details", "custom:details"])
    monkeypatch.setattr(
        "app.modules.leads.forms.current_form",
        AsyncMock(return_value={"revision": 2, "definition": definition}),
    )
    request = SimpleNamespace(headers={"X-Lead-Form-Revision": "2"})
    hidden = {"name": "Buyer", "custom_fields": {"show_details": False}}
    await validate_form_answers(None, uuid4(), request, hidden)
    visible = {"name": "Buyer", "custom_fields": {"show_details": True}}
    with pytest.raises(AccessError) as error:
        await validate_form_answers(None, uuid4(), request, visible, hidden)
    assert error.value.code == "lead_form_required_fields_missing"
    await validate_form_answers(None, uuid4(), request, visible, visible)


@pytest.mark.parametrize("value", [False, 0, "0", ["a"]])
def test_false_and_zero_are_answers(value):
    assert answered(value)


@pytest.mark.parametrize(
    "kind,value,options",
    [
        ("number", True, []),
        ("integer", 1.5, []),
        ("number", float("inf"), []),
        ("date", "2026-02-30", []),
        ("datetime", "2026-12-03T10:00", []),
        ("url", "javascript:alert(1)", []),
        ("email", "not-an-email", []),
        ("multiselect", ["a", "a"], ["a"]),
        ("checkboxes", ["b"], ["a"]),
    ],
)
def test_typed_answers_reject_invalid_values(kind, value, options):
    field = FormField(
        source="custom", key="answer", label="Answer", field_type=kind, options=options
    )
    with pytest.raises(ValueError):
        validate_answer(field, value)


def test_hidden_dependency_does_not_reveal_dependent_fields():
    first = FormField(source="custom", key="first", label="First", field_type="boolean")
    second = FormField(
        source="custom",
        key="second",
        label="Second",
        visible_when={"field": "custom:first", "operator": "equals", "value": True},
    )
    third = FormField(
        source="custom",
        key="third",
        label="Third",
        visible_when={"field": "custom:second", "operator": "not_empty"},
    )
    fields = {f"custom:{field.key}": field for field in [first, second, third]}
    assert not field_visible(
        third, fields, {"custom_fields": {"first": False, "second": "historical"}}
    )


def test_single_lead_exports_preserve_visible_sections_and_safe_values():
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from openpyxl import load_workbook
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_excel, single_lead_pdf, single_lead_sections

    definition = default_form([
        {"field_key": "approved", "label": "Approved", "field_type": "boolean", "options": []},
        {"field_key": "note", "label": "Private note", "field_type": "text", "options": []},
    ])
    payload = definition.model_dump()
    payload["fields"][-1]["visible_when"] = {"field": "custom:approved", "operator": "equals", "value": True}
    definition = LeadFormSchema.model_validate(payload)
    lead = {"name": "=HYPERLINK(1)", "email": "private@example.com", "custom_fields": {"approved": False, "note": "hidden secret"}, "tags": []}
    sections = single_lead_sections(lead, definition, pii=True)
    excel = load_workbook(BytesIO(single_lead_excel(sections, ZoneInfo("UTC"))))
    rows = list(excel.active.values)
    assert ("Name", "=HYPERLINK(1)") in rows
    assert ("Approved", "No") in rows
    assert all("hidden secret" not in str(row) for row in rows)
    name_cell = next(row[1] for row in excel.active.iter_rows() if row[0].value == "Name")
    assert name_cell.data_type == "s"
    pdf = PdfReader(BytesIO(single_lead_pdf(sections, ZoneInfo("UTC"))))
    pdf_text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "=HYPERLINK(1)" in pdf_text
    assert "Approved" in pdf_text and "No" in pdf_text
    assert "hidden secret" not in pdf_text
    restricted = single_lead_sections(lead, definition, pii=False)
    assert all(label not in {"Email", "Approved", "Private note"} for _, rows in restricted for label, _ in rows)


def test_single_lead_pdf_handles_long_multiline_values():
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_pdf

    content = single_lead_pdf([("Details & notes", [("Enquiry", "<tag>\n" + "Long text " * 1000)])], ZoneInfo("UTC"))
    pages = PdfReader(BytesIO(content)).pages
    assert len(pages) > 1
    assert "Details & notes" in pages[0].extract_text()
    assert "Details & notes" in pages[1].extract_text()
    assert "<tag>" in pages[0].extract_text()


def test_single_lead_pdf_places_sections_side_by_side():
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_pdf

    content = single_lead_pdf([
        ("First section", [("First field", "First value")]),
        ("Second section", [("Second field", "Second value")]),
        ("Third section", [("Third field", "Third value")]),
    ], ZoneInfo("UTC"))
    pages = PdfReader(BytesIO(content)).pages
    positions = {}
    def capture(text, matrix, text_matrix, font, font_size):
        for name in ("First section", "Second section"):
            if name in text:
                positions[name] = (matrix[4] + text_matrix[4], matrix[5] + text_matrix[5])
    first_page = pages[0].extract_text(visitor_text=capture)
    assert positions["Second section"][0] > positions["First section"][0] + 100
    assert abs(positions["Second section"][1] - positions["First section"][1]) < 2
    assert "First field" in first_page and "First value" in first_page
    assert "Second field" in first_page and "Second value" in first_page
    assert "Third section" in "\n".join(page.extract_text() for page in pages[1:])


@pytest.mark.parametrize("count", [1, 2, 5, 9])
def test_single_lead_pdf_handles_variable_sections(count):
    from io import BytesIO
    from zoneinfo import ZoneInfo
    from pypdf import PdfReader
    from app.modules.leads.export import single_lead_pdf

    sections = [(f"Section {index}", [(f"Field {index}", f"Value {index}")]) for index in range(count)]
    pages = PdfReader(BytesIO(single_lead_pdf(sections, ZoneInfo("UTC")))).pages
    text = "\n".join(page.extract_text() for page in pages)
    for index in range(count):
        assert f"Section {index}" in text
        assert f"Field {index}" in text
        assert f"Value {index}" in text


@pytest.mark.asyncio
async def test_status_requirements_allow_existing_gaps_but_not_clearing_answers():
    status_id = uuid4()
    result = MagicMock()
    result.scalars.return_value.all.return_value = ["phone", "budget"]
    connection = MagicMock()
    connection.execute = AsyncMock(return_value=result)
    values = {"phone": "", "custom_fields": {"budget": None}}
    await apply_status_rules(
        connection, uuid4(), status_id, values, status_id, previous_values=values
    )
    with pytest.raises(AccessError) as error:
        await apply_status_rules(
            connection,
            uuid4(),
            status_id,
            values,
            status_id,
            previous_values={"phone": "123", "custom_fields": {"budget": 0}},
        )
    assert error.value.code == "lead_required_fields_missing"


@pytest.mark.asyncio
async def test_status_transition_still_requires_all_answers():
    result = MagicMock()
    result.mappings.return_value.first.return_value = None
    result.scalars.return_value.all.return_value = ["phone"]
    connection = MagicMock()
    connection.execute = AsyncMock(return_value=result)
    with pytest.raises(AccessError) as error:
        await apply_status_rules(
            connection,
            uuid4(),
            uuid4(),
            {"phone": ""},
            uuid4(),
            previous_values={"phone": ""},
        )
    assert error.value.code == "lead_required_fields_missing"
