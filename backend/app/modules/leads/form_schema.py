import math
from datetime import date, datetime, time
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    TypeAdapter,
    model_validator,
)

from ...core.phone import normalize_phone

BUILTIN_LABELS = {
    "name": "Name",
    "company": "Company",
    "phone": "Phone",
    "email": "Email",
    "city": "City",
    "state": "State",
    "address": "Address",
    "product": "Product / service",
    "enquiry": "Enquiry",
    "tags": "Tags",
}
PINNED_FIELDS = {"name", "phone", "email"}
FieldType = Literal[
    "text",
    "textarea",
    "number",
    "integer",
    "email",
    "phone",
    "url",
    "date",
    "datetime",
    "time",
    "boolean",
    "select",
    "radio",
    "multiselect",
    "checkboxes",
]


class FormModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class FormCondition(FormModel):
    field: str = Field(pattern=r"^(builtin|custom):[a-z][a-z0-9_]*$", max_length=108)
    operator: Literal["equals", "not_equals", "empty", "not_empty"]
    value: str | int | float | bool | None = None

    @model_validator(mode="after")
    def finite_comparison(self):
        if isinstance(self.value, float) and not math.isfinite(self.value):
            raise ValueError("Comparison value must be finite")
        return self


class FormField(FormModel):
    key: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")
    source: Literal["builtin", "custom"]
    label: str = Field(min_length=1, max_length=100)
    field_type: FieldType = "text"
    options: list[str] = Field(default_factory=list, max_length=1000)
    required: bool = False
    help_text: str = Field(default="", max_length=300)
    width: Literal["half", "full"] = "half"
    minimum: float | None = Field(default=None, allow_inf_nan=False)
    maximum: float | None = Field(default=None, allow_inf_nan=False)
    max_length: int = Field(default=1000, ge=1, le=1000)
    visible_when: FormCondition | None = None

    @model_validator(mode="after")
    def valid_field(self):
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise ValueError("Minimum cannot exceed maximum")
        if self.field_type in {"select", "radio", "multiselect", "checkboxes"}:
            self.options = [option.strip() for option in self.options]
            if not self.options or any(
                not option or len(option) > 100 for option in self.options
            ):
                raise ValueError(
                    "Choice fields need nonempty options of up to 100 characters"
                )
            if len(set(self.options)) != len(self.options):
                raise ValueError("Options must be unique")
        elif self.options:
            raise ValueError("Only choice fields accept options")
        if self.source == "builtin" and self.key not in BUILTIN_LABELS:
            raise ValueError("Unknown standard field")
        return self


class FormSection(FormModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$", max_length=80)
    label: str = Field(min_length=1, max_length=80)
    fields: list[str] = Field(default_factory=list, max_length=210)
    team_ids: list[UUID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def valid_team_scope(self):
        if len(set(self.team_ids)) != len(self.team_ids):
            raise ValueError("Section team access must be unique")
        if self.id == "lead" and self.team_ids:
            raise ValueError("Lead details cannot be restricted to a team")
        return self


class LeadFormSchema(FormModel):
    sections: list[FormSection] = Field(min_length=1, max_length=31)
    fields: list[FormField] = Field(min_length=10, max_length=210)

    @model_validator(mode="after")
    def valid_layout(self):
        if self.sections[0].id != "lead":
            raise ValueError("Lead details must remain first")
        if len({section.id for section in self.sections}) != len(self.sections):
            raise ValueError("Section IDs must be unique")
        if len({section.label.casefold() for section in self.sections}) != len(
            self.sections
        ):
            raise ValueError("Section names must be unique")
        by_key = {f"{field.source}:{field.key}": field for field in self.fields}
        if len(by_key) != len(self.fields):
            raise ValueError("Field keys must be unique")
        labels = [field.label.strip().casefold() for field in self.fields]
        if len(labels) != len(set(labels)):
            raise ValueError("Field names must be unique")
        if {field.key for field in self.fields if field.source == "builtin"} != set(
            BUILTIN_LABELS
        ):
            raise ValueError("All standard fields must be retained")
        placements = [key for section in self.sections for key in section.fields]
        if len(placements) != len(set(placements)) or set(placements) != set(by_key):
            raise ValueError("Place every field in exactly one section")
        if not {f"builtin:{key}" for key in PINNED_FIELDS} <= set(
            self.sections[0].fields
        ):
            raise ValueError("Identity fields must stay in Lead details")
        for field in self.fields:
            identity = f"{field.source}:{field.key}"
            if field.source == "builtin" and field.visible_when:
                raise ValueError("Standard fields cannot be conditionally hidden")
            visited = {identity}
            condition = field.visible_when
            while condition:
                if condition.field not in by_key or condition.field in visited:
                    raise ValueError(
                        "Visibility rules must reference existing fields without cycles"
                    )
                visited.add(condition.field)
                condition = by_key[condition.field].visible_when
        return self


def default_form(custom_fields: list[dict]) -> LeadFormSchema:
    fields = [
        FormField(
            source="builtin",
            key=key,
            label=label,
            field_type="textarea" if key in {"address", "enquiry"} else "text",
            required=key == "name",
        )
        for key, label in BUILTIN_LABELS.items()
    ]
    fields.extend(
        FormField(
            source="custom",
            key=row["field_key"],
            label=row["label"],
            field_type=row["field_type"],
            options=row["options"],
        )
        for row in custom_fields
    )
    return LeadFormSchema(
        fields=fields,
        sections=[
            FormSection(
                id="lead",
                label="Lead details",
                fields=[f"{field.source}:{field.key}" for field in fields],
            )
        ],
    )


def answered(value) -> bool:
    return value is not None and (
        bool(value.strip())
        if isinstance(value, str)
        else bool(value) if isinstance(value, list) else True
    )


def field_value(identity: str, values: dict):
    source, key = identity.split(":", 1)
    return (
        values.get("custom_fields", {}).get(key)
        if source == "custom"
        else values.get(key)
    )


def field_visible(field: FormField, fields: dict[str, FormField], values: dict) -> bool:
    condition = field.visible_when
    if condition is None:
        return True
    dependency = fields[condition.field]
    if not field_visible(dependency, fields, values):
        return False
    value = field_value(condition.field, values)
    if condition.operator in {"empty", "not_empty"}:
        return answered(value) == (condition.operator == "not_empty")
    equal = value == condition.value and (
        isinstance(value, bool) == isinstance(condition.value, bool)
    )
    return equal if condition.operator == "equals" else not equal


def validate_answer(field: FormField, value) -> None:
    if value is None:
        return
    field_type = field.field_type
    if field_type in {"multiselect", "checkboxes"}:
        if (
            not isinstance(value, list)
            or len(value) > 1000
            or any(not isinstance(item, str) for item in value)
        ):
            raise ValueError(f"{field.label}: invalid selections")
        if len(set(value)) != len(value) or any(
            item not in field.options for item in value
        ):
            raise ValueError(f"{field.label}: invalid selections")
        return
    if field_type == "boolean":
        if not isinstance(value, bool):
            raise ValueError(f"{field.label}: choose yes or no")
        return
    if field_type in {"number", "integer"}:
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            raise ValueError(f"{field.label}: enter a finite number")
        if field_type == "integer" and value != int(value):
            raise ValueError(f"{field.label}: enter a whole number")
        if (
            field.minimum is not None
            and value < field.minimum
            or field.maximum is not None
            and value > field.maximum
        ):
            raise ValueError(f"{field.label}: number is outside its allowed range")
        return
    if not isinstance(value, str) or len(value) > field.max_length:
        raise ValueError(f"{field.label}: invalid text value")
    if not value:
        return
    if field_type in {"select", "radio"} and value not in field.options:
        raise ValueError(f"{field.label}: choose an available option")
    if field_type == "email":
        TypeAdapter(EmailStr).validate_python(value)
    elif field_type == "phone":
        normalize_phone(value)
    elif field_type == "url":
        parsed = urlsplit(value)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise ValueError(f"{field.label}: enter an HTTP or HTTPS URL")
    elif field_type == "date":
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError(f"{field.label}: invalid date")
    elif field_type == "datetime":
        if datetime.fromisoformat(value.replace("Z", "+00:00")).tzinfo is None:
            raise ValueError(f"{field.label}: timezone required")
    elif field_type == "time":
        time.fromisoformat(value)
