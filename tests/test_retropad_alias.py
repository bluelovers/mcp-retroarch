# Button alias resolution tests for the Network RetroPad sender.
#
# Aliases use a "prefix:alias" form (ps / xbox / rpad / ns, case-insensitive,
# surrounding whitespace ignored) and normalize to the ns standard layout
# (bottom -> b, right -> a, top -> x, left -> y). Plain names pass through
# untouched so existing BUTTON_IDS semantics stay intact.

import pytest
from mcp_retroarch.client.retropad import RetropadClient
from mcp_retroarch.shared.protocol.retropad import BUTTON_IDS, _resolve_button_alias


# ── alias → canonical name ────────────────────────────────────────────────

@pytest.mark.parametrize(
    "alias,expected",
    [
        # bottom -> b
        ("ps:x", "b"), ("ps:×", "b"), ("ps:cross", "b"),
        ("xbox:a", "b"), ("rpad:bottom", "b"), ("rpad:down", "b"), ("ns:b", "b"),
        # right -> a
        ("ps:o", "a"), ("ps:○", "a"), ("ps:circle", "a"),
        ("xbox:b", "a"), ("rpad:right", "a"), ("ns:a", "a"),
        # top -> x
        ("ps:△", "x"), ("ps:triangle", "x"),
        ("xbox:y", "x"), ("rpad:top", "x"), ("rpad:up", "x"), ("ns:x", "x"),
        # left -> y
        ("ps:□", "y"), ("ps:square", "y"),
        ("xbox:x", "y"), ("rpad:left", "y"), ("ns:y", "y"),
    ],
)
def test_resolve_button_alias_maps_prefixes_to_ns_standard(alias, expected):
    assert _resolve_button_alias(alias) == expected


@pytest.mark.parametrize(
    "alias,expected",
    [
        ("PS:X", "b"),
        ("  ps:x  ", "b"),
        ("XBOX:A", "b"),
        ("Rpad:Up", "x"),
        ("NS:Y", "y"),
    ],
)
def test_resolve_button_alias_ignores_case_and_whitespace(alias, expected):
    assert _resolve_button_alias(alias) == expected


def test_resolve_button_alias_passes_plain_names_through():
    assert _resolve_button_alias("x") == "x"
    assert _resolve_button_alias(" A ") == "a"
    assert _resolve_button_alias("Start") == "start"


def test_resolve_button_alias_rejects_unknown_prefix():
    with pytest.raises(ValueError, match="INVALID_PREFIX"):
        _resolve_button_alias("foo:x")
    with pytest.raises(ValueError, match="INVALID_PREFIX"):
        _resolve_button_alias(":b")


def test_resolve_button_alias_rejects_unknown_alias_for_valid_prefix():
    with pytest.raises(ValueError, match="unknown button"):
        _resolve_button_alias("ps:z")


# ── _button_id integration ────────────────────────────────────────────────

def test_button_id_resolves_aliases_through_canonical_name():
    # ps:x (bottom) -> b -> BUTTON_IDS["b"] == 0
    assert RetropadClient._button_id("ps:x") == BUTTON_IDS["b"]
    assert RetropadClient._button_id("ps:×") == 0
    assert RetropadClient._button_id("xbox:a") == 0
    # rpad:up (top) -> x -> BUTTON_IDS["x"] == 9
    assert RetropadClient._button_id("rpad:up") == BUTTON_IDS["x"]
    # plain names keep their own meaning: "x" is the top face button
    assert RetropadClient._button_id("x") == BUTTON_IDS["x"]
    assert RetropadClient._button_id(" B ") == BUTTON_IDS["b"]


def test_button_id_rejects_invalid_prefix_and_unknown_name():
    with pytest.raises(ValueError, match="INVALID_PREFIX"):
        RetropadClient._button_id("foo:x")
    with pytest.raises(ValueError, match="(?i)unknown button"):
        RetropadClient._button_id("triangle")
