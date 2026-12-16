import math
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text

from .form_schema import FormField, LeadFormSchema, validate_answer

MULTI_TYPES = {"multiselect", "checkboxes"}
CHOICE_TYPES = {"select", "radio"} | MULTI_TYPES
TRUE_WORDS = {"true", "yes", "y", "1"}
FALSE_WORDS = {"false", "no", "n", "0"}
SAMPLE_LIMIT = 20


class Unconvertible(Exception):
    pass


def apply_option_mapping(value, mapping: dict[str, str | None]):
    if isinstance(value, list):
        mapped = [mapping[item] if item in mapping else item for item in value]
        return list(dict.fromkeys(item for item in mapped if item is not None))
    return mapping[value] if isinstance(value, str) and value in mapping else value


def to_scalar(value, new_type: str):
    if isinstance(value, list):
        if new_type in MULTI_TYPES:
            return value
        if len(value) > 1:
            raise Unconvertible
        return value[0] if value else None
    return value


def to_text(value) -> str:
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def to_number(value, integer: bool):
    if isinstance(value, bool):
        raise Unconvertible
    if isinstance(value, str):
        try:
            value = float(value.strip().replace(",", ""))
        except ValueError:
            raise Unconvertible from None
    if not isinstance(value, (int, float)) or not math.isfinite(value):
        raise Unconvertible
    if integer or (isinstance(value, float) and value.is_integer()):
        if value != int(value):
            raise Unconvertible
        return int(value)
    return value


def to_boolean(value) -> bool:
    if isinstance(value, bool):
        return value
    word = str(value).strip().casefold()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise Unconvertible


def convert_value(
    new: FormField,
    value,
    mapping: dict[str, str | None] | None = None,
    old_type: str = "text",
):
    """Return the stored value for the new field definition, or raise Unconvertible."""
    if old_type in MULTI_TYPES and isinstance(value, str):
        # The lead form UI stores multi-select answers comma-joined.
        value = [item.strip() for item in value.split(",") if item.strip()]
    if mapping:
        value = apply_option_mapping(value, mapping)
    value = to_scalar(value, new.field_type)
    if isinstance(value, str) and not value.strip():
        value = None
    if value is None or value == []:
        return None
    if new.field_type in MULTI_TYPES:
        converted = value if isinstance(value, list) else [to_text(value)]
    elif new.field_type == "boolean":
        converted = to_boolean(value)
    elif new.field_type in {"number", "integer"}:
        converted = to_number(value, new.field_type == "integer")
    else:
        converted = to_text(value)
        if new.field_type in {"select", "radio"}:
            lowered = {option.casefold(): option for option in new.options}
            converted = lowered.get(converted.casefold(), converted)
    try:
        validate_answer(new, converted)
    except (ValueError, TypeError):
        raise Unconvertible from None
    return converted


@dataclass
class FieldChange:
    key: str
    label: str
    old_type: str
    new_type: str
    with_values: int = 0
    failing_count: int = 0
    failing: list[dict] = field(default_factory=list)
    removed_options: dict[str, int] = field(default_factory=dict)
    updates: list[tuple[UUID, object]] = field(default_factory=list)


async def plan_changes(
    connection,
    org_id: UUID,
    definition: LeadFormSchema,
    mappings: dict[str, dict[str, str | None]],
    lock: bool = False,
    team_id: UUID | None = None,
):
    """Compare the draft with stored fields and compute value conversions plus retiring fields."""
    existing = {
        row["field_key"]: row
        for row in (
            await connection.execute(
                text(
                    (
                        "SELECT field_key,label,field_type,options,is_active FROM crm.team_lead_custom_fields "
                        "WHERE org_id=:org AND team_id=:team"
                        if team_id is not None
                        else "SELECT field_key,label,field_type,options,is_active FROM crm.lead_custom_fields "
                        "WHERE org_id=:org"
                    )
                ),
                {"org": org_id, **({"team": team_id} if team_id is not None else {})},
            )
        ).mappings()
    }
    custom = {
        field.key: field for field in definition.fields if field.source == "custom"
    }
    changes: list[FieldChange] = []
    for key, new in custom.items():
        old = existing.get(key)
        if old is None:
            continue
        old_options = list(old["options"])
        if old["field_type"] == new.field_type and set(old_options) <= set(new.options):
            continue
        change = FieldChange(key, new.label, old["field_type"], new.field_type)
        mapping = mappings.get(key, {})
        rows = (
            await connection.execute(
                text(
                    "SELECT id,name,custom_fields->CAST(:key AS text) AS value FROM crm.leads "
                    "WHERE org_id=:org AND custom_fields ? :key"
                    + (" AND form_team_id=:team" if team_id is not None else "")
                    + " ORDER BY id"
                    + (" FOR UPDATE" if lock else "")
                ),
                {"org": org_id, "key": key, **({"team": team_id} if team_id is not None else {})},
            )
        ).mappings()
        for row in rows:
            change.with_values += 1
            value = row["value"]
            if old["field_type"] in CHOICE_TYPES:
                options = (
                    value.split(",")
                    if isinstance(value, str) and old["field_type"] in MULTI_TYPES
                    else value
                )
                for option in options if isinstance(options, list) else [options]:
                    if option not in new.options:
                        change.removed_options[option] = (
                            change.removed_options.get(option, 0) + 1
                        )
            try:
                converted = convert_value(new, value, mapping, old["field_type"])
            except Unconvertible:
                change.failing_count += 1
                if len(change.failing) < SAMPLE_LIMIT:
                    change.failing.append(
                        {"lead_id": row["id"], "lead_name": row["name"], "value": value}
                    )
                continue
            if converted != value:
                change.updates.append((row["id"], converted))
        changes.append(change)
    retiring = [
        row for key, row in existing.items() if row["is_active"] and key not in custom
    ]
    return changes, retiring
