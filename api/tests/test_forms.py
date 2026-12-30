import pytest
from pydantic import ValidationError

from app.forms import FieldDef, FormSchema, FormValidationError, clean_values

ENV = {
    "key": "env",
    "label": "Environment",
    "type": "select",
    "required": True,
    "options": [{"value": "prod", "label": "Production"}, {"value": "dev", "label": "Dev"}],
}
NEEDS = {
    "key": "needs",
    "label": "Needs",
    "type": "multiselect",
    "options": [{"value": "db", "label": "Database"}, {"value": "dns", "label": "DNS"}],
}


def form(*fields: dict) -> list[FieldDef]:
    return FormSchema(fields=list(fields)).fields


def errors_of(fields: list[FieldDef], values: dict) -> dict[str, str]:
    with pytest.raises(FormValidationError) as exc:
        clean_values(fields, values)
    return exc.value.errors


# --- form definitions ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ([{"key": "a", "label": "A", "type": "text"}] * 2, "two fields use the key"),
        ([{"key": "title", "label": "T", "type": "text"}], "built-in field"),
        ([{"key": "Bad Key", "label": "x", "type": "text"}], "pattern"),
        ([{"key": "s", "label": "S", "type": "select"}], "at least one option"),
        (
            [{"key": "t", "label": "T", "type": "text", "options": [{"value": "a", "label": "A"}]}],
            "can't have options",
        ),
        (
            [
                {
                    "key": "a",
                    "label": "A",
                    "type": "text",
                    "show_if": {"field": "env", "equals": "x"},
                }
            ],
            "field above it",
        ),
        (
            [ENV, {**NEEDS, "key": "n", "show_if": {"field": "env", "equals": "staging"}}],
            "isn't an option",
        ),
        (
            [
                {"key": "t", "label": "T", "type": "text"},
                {**NEEDS, "show_if": {"field": "t", "equals": "x"}},
            ],
            "select or checkbox",
        ),
        ([{"key": "x", "label": "X", "type": "rating"}], "Input should be"),
    ],
)
def test_invalid_forms(fields, message):
    with pytest.raises(ValidationError, match=message):
        FormSchema(fields=fields)


# --- submissions --------------------------------------------------------------------------


def test_required_and_unknown_fields():
    fields = form(ENV, {"key": "notes", "label": "Notes", "type": "textarea"})
    assert errors_of(fields, {"surprise": 1}) == {"surprise": "unknown field", "env": "required"}


@pytest.mark.parametrize("value", ["nan", "inf", "-Infinity", "1e400", "twelve", True])
def test_numbers_must_be_real_numbers(value):
    fields = form({"key": "n", "label": "N", "type": "number"})
    assert errors_of(fields, {"n": value}) == {"n": "must be a number"}


def test_values_are_coerced():
    fields = form(
        {"key": "n", "label": "N", "type": "number"},
        {"key": "d", "label": "D", "type": "date"},
        {"key": "c", "label": "C", "type": "checkbox"},
        {"key": "u", "label": "U", "type": "url"},
        {"key": "t", "label": "T", "type": "text"},
        NEEDS,
    )
    cleaned = clean_values(
        fields,
        {
            "n": "42",
            "d": "2026-12-24",
            "c": False,
            "u": " https://x.io/a ",
            "t": "  hi ",
            "needs": ["dns", "db", "dns"],
        },
    )
    assert cleaned == {
        "n": 42,
        "d": "2026-12-24",
        "c": False,
        "u": "https://x.io/a",
        "t": "hi",
        "needs": ["db", "dns"],  # form order, no duplicates
    }


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ({"key": "x", "label": "X", "type": "number"}, "ten", "must be a number"),
        ({"key": "x", "label": "X", "type": "number"}, True, "must be a number"),
        ({"key": "x", "label": "X", "type": "date"}, "24/12/2026", "must be a date"),
        ({"key": "x", "label": "X", "type": "url"}, "javascript:alert(1)", "must be a link"),
        ({"key": "x", "label": "X", "type": "text"}, "a" * 501, "at most 500"),
        (
            {"key": "x", "label": "X", "type": "checkbox", "required": True},
            False,
            "must be checked",
        ),
        ({**ENV, "key": "x"}, "staging", "pick one"),
        ({**NEEDS, "key": "x"}, ["db", "kafka"], "pick from"),
    ],
)
def test_bad_values(field, value, error):
    assert error in errors_of(form(field), {"x": value})["x"]


def test_hidden_fields_are_dropped_and_not_required():
    engine = {
        "key": "engine",
        "label": "Engine",
        "type": "select",
        "required": True,
        "show_if": {"field": "needs", "equals": "db"},
        "options": [{"value": "pg", "label": "Postgres"}],
    }
    fields = form(NEEDS, engine)
    # database not ticked: engine is hidden, so it's neither required nor kept
    assert clean_values(fields, {"needs": ["dns"], "engine": "pg"}) == {"needs": ["dns"]}
    # database ticked: engine is required
    assert errors_of(fields, {"needs": ["db"]}) == {"engine": "required"}
    assert clean_values(fields, {"needs": ["db"], "engine": "pg"}) == {
        "needs": ["db"],
        "engine": "pg",
    }


async def test_seeded_forms_are_valid(actors):
    types = (await actors.call("user", "GET", "/api/ticket-types")).json()
    assert [t["key"] for t in types] == ["problem", "bug", "feature", "new-service"]
    for t in types:
        FormSchema(fields=t["fields"])  # raises if a seeded form breaks the rules
