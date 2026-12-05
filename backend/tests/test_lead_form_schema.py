from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.leads.form_schema import (
    FormField,
    LeadFormSchema,
    answered,
    default_form,
    field_visible,
    validate_answer,
)
from app.modules.leads.routes import apply_status_rules
from app.modules.identity.service import AccessError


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
