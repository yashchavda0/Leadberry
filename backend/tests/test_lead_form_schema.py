import pytest
from pydantic import ValidationError

from app.modules.leads.form_schema import LeadFormSchema, default_form


def test_default_form_keeps_empty_and_filled_fields_together():
    schema = default_form([{"field_key": "budget", "label": "Budget", "field_type": "number", "options": []}])
    assert len(schema.sections) == 1
    assert "custom:budget" in schema.sections[0].fields
    assert "builtin:email" in schema.sections[0].fields
    assert LeadFormSchema.model_validate(schema.model_dump()) == schema


@pytest.mark.parametrize("invalid", ["duplicate", "missing", "identity", "cycle", "unknown"])
def test_layout_rejects_invalid_placements_and_rules(invalid):
    payload = default_form([]).model_dump()
    if invalid == "duplicate":
        payload["sections"][0]["fields"].append("builtin:name")
    elif invalid == "missing":
        payload["sections"][0]["fields"].remove("builtin:company")
    elif invalid == "identity":
        payload["sections"][0]["fields"].remove("builtin:email")
        payload["sections"].append({"id": "other", "label": "Other", "fields": ["builtin:email"]})
    else:
        payload["fields"].append({"key": "answer", "source": "custom", "label": "Answer", "visible_when": {"field": "custom:answer" if invalid == "cycle" else "custom:unknown", "operator": "empty"}})
        payload["sections"][0]["fields"].append("custom:answer")
    with pytest.raises(ValidationError):
        LeadFormSchema.model_validate(payload)