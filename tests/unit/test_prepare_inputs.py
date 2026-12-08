import hashlib

import pytest

from conftest import ROOT, load_script

prepare = load_script("integrations/release/prepare-inputs.py", "prepare_inputs")

PATCH = "native/mutter-window-control/mutter-48.7.patch"
PORT = "native/mutter-window-control/mutter-48.1.patch"
HELPER = "integrations/window-control-session"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_unchanged_inputs_pass():
    prepare.check_native_inputs({PATCH: b"p"}, {PATCH: b"p"}, ports=frozenset(), reviewed={})


def test_changed_library_input_fails():
    with pytest.raises(SystemExit, match="Rebuild and qualify"):
        prepare.check_native_inputs({PATCH: b"p"}, {PATCH: b"q"}, ports=frozenset(), reviewed={})


def test_removed_input_fails():
    with pytest.raises(SystemExit, match="inventory"):
        prepare.check_native_inputs({PATCH: b"p", HELPER: b"h"}, {PATCH: b"p"}, ports=frozenset(), reviewed={})


def test_new_file_is_allowed_only_as_a_recipe_port():
    prepare.check_native_inputs({PATCH: b"p"}, {PATCH: b"p", PORT: b"x"}, ports=frozenset({PORT}), reviewed={})
    with pytest.raises(SystemExit, match="inventory"):
        prepare.check_native_inputs({PATCH: b"p"}, {PATCH: b"p", PORT: b"x"}, ports=frozenset(), reviewed={})


def test_reviewed_packaging_change_must_match_its_pinned_digest():
    shipped, current = {HELPER: b"old"}, {HELPER: b"new"}
    prepare.check_native_inputs(shipped, current, ports=frozenset(), reviewed={HELPER: digest(b"new")})
    with pytest.raises(SystemExit, match="Rebuild and qualify"):
        prepare.check_native_inputs(shipped, current, ports=frozenset(), reviewed={HELPER: digest(b"other")})


def test_qualified_patches_can_never_be_reviewed_away():
    assert not set(prepare.REVIEWED_CHANGES) & set(prepare.QUALIFIED_PATCHES)


def test_ports_come_from_non_qualified_recipes():
    ports = prepare.recipe_ports()
    assert PORT in ports and "native/kwin-window-control/kwin-6.3.4.patch" in ports
    assert not ports & set(prepare.QUALIFIED_PATCHES)


def test_reviewed_digests_match_the_checkout():
    for path, pinned in prepare.REVIEWED_CHANGES.items():
        assert digest((ROOT / path).read_bytes()) == pinned, f"update REVIEWED_CHANGES for {path}"
