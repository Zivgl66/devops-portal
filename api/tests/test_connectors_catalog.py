"""The connector catalog: every type grouped by category, and docs/connectors.md in step."""

from pathlib import Path

from app.connectors.catalog import CATALOG, CATEGORIES, catalog
from app.connectors.types import REGISTRY

DOCS = Path(__file__).resolve().parents[2] / "docs" / "connectors.md"


def test_every_built_type_is_in_the_catalog_and_configurable():
    built = {e.type for e in CATALOG if e.status == "built"}
    assert built == set(REGISTRY)
    items = {i["type"]: i for cat in catalog() for i in cat["items"]}
    assert all(items[t]["configurable"] for t in REGISTRY)
    assert not any(i["configurable"] for i in items.values() if i["status"] != "built")


def test_categories_cover_the_plan():
    groups = {c["key"]: [i["type"] for i in c["items"]] for c in catalog()}
    assert [k for k, _ in CATEGORIES] == list(groups)
    assert groups["source_control"] == ["bitbucket", "azure_devops"]
    assert groups["security"] == ["nexus_iq"]
    assert all(groups.values()), "no empty category"


def test_write_tools_only_where_planned():
    writers = {e.type: e.write_tools for e in CATALOG if e.write_tools}
    assert writers == {
        "jira": ("create_issue",),
        "bitbucket": ("bitbucket_open_pr",),
        "azure_devops": ("azure_devops_open_pr",),
        "jenkins": ("jenkins_trigger",),
    }


def test_docs_list_every_type():
    text = DOCS.read_text(encoding="utf-8")
    for entry in CATALOG:
        assert f"### `{entry.type}`" in text, entry.type
        assert f"| `{entry.type}` |" in text, entry.type


async def test_catalog_endpoint_is_admin_only(actors):
    assert (
        await actors.call("contributor", "GET", "/api/admin/connectors/catalog")
    ).status_code == 403
    data = (await actors.call("admin", "GET", "/api/admin/connectors/catalog")).json()
    ai = next(c for c in data if c["key"] == "ai")
    assert [i["type"] for i in ai["items"]] == ["llm", "embeddings"]
    bitbucket = next(i for c in data for i in c["items"] if i["type"] == "bitbucket")
    assert bitbucket["status"] == "built" and bitbucket["phase"] == 5
