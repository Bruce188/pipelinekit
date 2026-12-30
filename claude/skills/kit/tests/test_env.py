"""The env entries of settings.json that the kit sets, such as the Opus version."""

import json

import pytest
from check_fixtures import REPO, check, edit_json

TEMPLATE = REPO / "claude" / "config" / "settings.template.json"
ENV = json.loads(TEMPLATE.read_text(encoding="utf-8"))["env"]
OPUS = "ANTHROPIC_DEFAULT_OPUS_MODEL"
LINE = f"settings.json: env {OPUS}"


def set_env(kit, change):
    edit_json(kit, "settings.json", lambda d: change(d["env"]))


def edit_manifest(kit, change):
    edit_json(kit, "pipelinekit/manifest.json", lambda m: change(m["settings"]))


def test_a_fresh_install_holds_the_kits_env(kit):
    rc, out = check(kit, "--verbose")
    assert rc == 0, out
    assert f"[pass] settings.json: {len(ENV)} kit env" in out


def test_a_missing_opus_version_is_named(kit):
    set_env(kit, lambda e: e.pop(OPUS))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert f"[warn] {LINE} is not set, the kit sets {ENV[OPUS]}" in out
    assert "Repair" in out


def test_no_env_block_at_all(kit):
    edit_json(kit, "settings.json", lambda d: d.pop("env"))
    assert f"[warn] {LINE} is not set" in check(kit, "--quick")[1]


def test_an_older_opus_is_named(kit):
    set_env(kit, lambda e: e.update({OPUS: "claude-opus-4-1"}))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert f"[warn] {LINE} is claude-opus-4-1, the kit sets {ENV[OPUS]}" in out


@pytest.mark.parametrize("value", ["x\n[pass] fine", "a b", "x" * 200, 5, None])
def test_a_value_that_is_no_plain_name_is_not_shown(kit, value):
    set_env(kit, lambda e: e.update({OPUS: value}))
    _, out = check(kit, "--quick")
    assert f"[warn] {LINE} has another value, the kit sets {ENV[OPUS]}" in out
    assert "[pass] fine" not in out


def test_the_users_own_env_is_not_reported(kit):
    set_env(kit, lambda e: e.update(MINE="own-value"))
    _, out = check(kit, "--quick")
    assert "MINE" not in out and "own-value" not in out


def test_a_manifest_cannot_request_other_env_values(kit):
    set_env(kit, lambda e: e.update(MINE="own-value"))
    edit_manifest(kit, lambda s: s["env"].update(MINE="unexpected"))
    _, out = check(kit, "--quick")
    assert "own-value" not in out


def test_a_manifest_from_before_the_kit_set_env(kit):
    edit_manifest(kit, lambda s: s.pop("env"))
    set_env(kit, lambda e: e.pop(OPUS))
    rc, out = check(kit, "--quick")
    assert rc == 0, out
    assert OPUS not in out


@pytest.mark.parametrize("env", [[], "x", {OPUS: 5}])
def test_a_manifest_whose_env_is_not_a_table_of_texts(kit, env):
    edit_manifest(kit, lambda s: s.update(env=env))
    assert "settings.env is not a table of names and values" in check(kit)[1]


def test_only_the_template_and_one_docs_page_name_the_opus_version():
    """The installer and /kit read the template; the docs page must match it."""
    page = REPO / "docs-source" / "judge-models.md"
    section = page.read_text(encoding="utf-8").split("\n## Which Opus\n")[1]
    assert f"`{ENV[OPUS]}`" in section.split("\n## ")[0]
    roots = ("claude", "scripts", "docs-source")
    paths = [p for r in roots for p in (REPO / r).rglob("*") if p.is_file()]
    named = [
        p.relative_to(REPO).as_posix()
        for p in [*paths, REPO / "README.md"]
        if p not in (TEMPLATE, page) and ENV[OPUS].encode() in p.read_bytes()
    ]
    assert named == []
