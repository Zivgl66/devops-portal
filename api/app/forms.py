"""Ticket form definitions (what the admin form builder edits) and submission validation.

A form is an ordered list of FieldDef. Every ticket also has fixed fields (title, description,
priority, service) that are not part of the form.
"""

import math
import re
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

FieldType = Literal[
    "text", "textarea", "select", "multiselect", "number", "date", "checkbox", "url"
]

RESERVED_KEYS = {"title", "description", "priority", "service", "service_id", "type"}
MAX_TEXT = 500
MAX_TEXTAREA = 10_000
MAX_URL = 2_000


class FieldOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=120)


class ShowIf(BaseModel):
    """Show this field only when an earlier field has a given value.

    select: equals that option · multiselect: includes that option · checkbox: equals true/false
    """

    model_config = ConfigDict(extra="forbid")

    field: str
    equals: str | bool


class FieldDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    label: str = Field(min_length=1, max_length=120)
    type: FieldType
    required: bool = False
    help: str | None = Field(default=None, max_length=300)
    placeholder: str | None = Field(default=None, max_length=120)
    options: list[FieldOption] = Field(default_factory=list, max_length=50)
    show_if: ShowIf | None = None

    @model_validator(mode="after")
    def _check(self) -> "FieldDef":
        if self.key in RESERVED_KEYS:
            raise ValueError(f"'{self.key}' is a built-in field name")
        if self.type in ("select", "multiselect"):
            if not self.options:
                raise ValueError(f"field '{self.key}' needs at least one option")
            values = [o.value for o in self.options]
            if len(set(values)) != len(values):
                raise ValueError(f"field '{self.key}' has duplicate option values")
        elif self.options:
            raise ValueError(f"field '{self.key}' is not a select, so it can't have options")
        return self


class FormSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[FieldDef] = Field(max_length=40)

    @model_validator(mode="after")
    def _check(self) -> "FormSchema":
        earlier: dict[str, FieldDef] = {}
        for f in self.fields:
            if f.key in earlier:
                raise ValueError(f"two fields use the key '{f.key}'")
            if f.show_if:
                ref = earlier.get(f.show_if.field)
                if ref is None:
                    raise ValueError(f"field '{f.key}' can only depend on a field above it")
                if ref.type == "checkbox":
                    if not isinstance(f.show_if.equals, bool):
                        raise ValueError(
                            f"field '{f.key}': a checkbox condition must be true/false"
                        )
                elif ref.type in ("select", "multiselect"):
                    if f.show_if.equals not in {o.value for o in ref.options}:
                        raise ValueError(f"field '{f.key}': condition value isn't an option")
                else:
                    raise ValueError(f"field '{f.key}' can only depend on a select or checkbox")
            earlier[f.key] = f
        return self


class FormValidationError(Exception):
    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__("form has errors")
        self.errors = errors


def parse_fields(raw: list[dict[str, Any]]) -> list[FieldDef]:
    """Load a stored form (already validated when saved)."""
    return [FieldDef.model_validate(f) for f in raw]


def is_visible(field: FieldDef, values: dict[str, Any]) -> bool:
    if field.show_if is None:
        return True
    current = values.get(field.show_if.field)
    if isinstance(current, list):
        return field.show_if.equals in current
    return current == field.show_if.equals


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str | list) and len(value) == 0)


_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


def _coerce(field: FieldDef, value: Any) -> Any:
    match field.type:
        case "text" | "textarea":
            if not isinstance(value, str):
                raise ValueError("must be text")
            value = value.strip()
            limit = MAX_TEXT if field.type == "text" else MAX_TEXTAREA
            if len(value) > limit:
                raise ValueError(f"must be at most {limit} characters")
            return value
        case "number":
            if isinstance(value, bool) or not isinstance(value, int | float | str):
                raise ValueError("must be a number")
            try:
                number = float(value)
            except ValueError:
                raise ValueError("must be a number") from None
            if not math.isfinite(number):  # "nan" and "inf" parse, but can't be stored as JSON
                raise ValueError("must be a number")
            return int(number) if number.is_integer() else number
        case "date":
            try:
                return date.fromisoformat(str(value)).isoformat()
            except ValueError:
                raise ValueError("must be a date (YYYY-MM-DD)") from None
        case "checkbox":
            if not isinstance(value, bool):
                raise ValueError("must be true or false")
            return value
        case "url":
            if not isinstance(value, str) or not _URL_RE.match(value.strip()):
                raise ValueError("must be a link starting with http:// or https://")
            if len(value) > MAX_URL:
                raise ValueError("link is too long")
            return value.strip()
        case "select":
            allowed = {o.value for o in field.options}
            if value not in allowed:
                raise ValueError("pick one of the options")
            return value
        case "multiselect":
            allowed = {o.value for o in field.options}
            if not isinstance(value, list) or not all(v in allowed for v in value):
                raise ValueError("pick from the options")
            return [o.value for o in field.options if o.value in set(value)]  # form order, deduped
    raise ValueError("unknown field type")  # pragma: no cover


def clean_values(fields: list[FieldDef], raw: dict[str, Any]) -> dict[str, Any]:
    """Check a submission against a form (hidden fields dropped). Raises FormValidationError."""
    errors: dict[str, str] = {}
    known = {f.key for f in fields}
    for key in raw:
        if key not in known:
            errors[key] = "unknown field"

    cleaned: dict[str, Any] = {}
    for field in fields:  # in order, so show_if sees the cleaned value of the field it depends on
        if not is_visible(field, cleaned):
            continue
        value = raw.get(field.key)
        if field.type == "checkbox" and field.required and value is not True:
            errors[field.key] = "must be checked"
            continue
        if _is_empty(value) or (isinstance(value, str) and not value.strip()):
            if field.required:
                errors[field.key] = "required"
            continue
        try:
            cleaned[field.key] = _coerce(field, value)
        except ValueError as exc:
            errors[field.key] = str(exc)

    if errors:
        raise FormValidationError(errors)
    return cleaned
