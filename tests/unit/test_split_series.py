"""Tests for the upstream patch-series splitter (integrations/upstream/split_series.py)."""
import json
import re
from pathlib import Path

import pytest

from conftest import load_script

ss = load_script("integrations/upstream/split_series.py", "split_series")
ROOT = Path(__file__).resolve().parents[2]

ORIG = ["a", "b", "c", "d"]
FINAL = ["a", "x1", "x2", "b", "d", "y"]


def test_change_blocks_cover_every_difference():
    blocks = ss.change_blocks(ORIG, FINAL)
    # insertion after "a", deletion of "c", insertion of "y" at the end
    assert [(b.orig_start, b.orig_end, b.final_start, b.final_end) for b in blocks] == [
        (1, 1, 1, 3), (2, 3, 4, 4), (4, 4, 5, 6)]


def test_rules_prefer_explicit_ranges_over_default():
    rules = ss.FileRules.build({0: "all", 1: [[2, 3]]})
    assert rules.commit_for_line(2) == 1
    assert rules.commit_for_line(3) == 1
    assert rules.commit_for_line(4) == 0


def test_rules_reject_two_defaults_for_one_file():
    with pytest.raises(ValueError, match="more than one"):
        ss.FileRules.build({0: "all", 2: "all"})


def test_rules_reject_overlapping_ranges():
    with pytest.raises(ValueError, match="overlap"):
        ss.FileRules.build({0: [[1, 5]], 1: [[5, 6]]})


def test_rules_reject_malformed_ranges():
    with pytest.raises(ValueError, match="range"):
        ss.FileRules.build({0: [[4, 2]]})
    with pytest.raises(ValueError, match="range"):
        ss.FileRules.build({0: "some"})


def test_versions_step_through_commits():
    rules = ss.FileRules.build({0: [[2, 3]], 1: "all"})
    plan = ss.plan_file("f", ORIG, FINAL, rules)
    assert plan.version(0) == ["a", "x1", "x2", "b", "c", "d"]
    assert plan.version(1) == FINAL
    assert plan.commits() == frozenset({0, 1})


def test_pure_deletion_uses_the_following_line_owner():
    rules = ss.FileRules.build({0: [[5, 5]], 1: "all"})
    plan = ss.plan_file("f", ORIG, FINAL, rules)
    # "c" sits before final line 5 ("d"), so commit 0 deletes it.
    assert plan.version(0) == ["a", "b", "d"]


def test_unassigned_lines_are_reported():
    rules = ss.FileRules.build({0: [[2, 2]]})
    with pytest.raises(ValueError, match=r"unassigned changes: f:3, ") as caught:
        ss.plan_file("f", ORIG, FINAL, rules)
    assert "f:1," not in str(caught.value)


def test_unchanged_lines_need_no_owner():
    rules = ss.FileRules.build({0: [[2, 3], [5, 6]]})
    plan = ss.plan_file("f", ORIG, FINAL, rules)
    assert plan.version(0) == FINAL


def test_new_file_absent_until_first_commit():
    rules = ss.FileRules.build({1: [[1, 1]], 2: "all"})
    plan = ss.plan_file("new.c", None, ["one", "two"], rules)
    assert plan.version(0) is None
    assert plan.version(1) == ["one"]
    assert plan.version(2) == ["one", "two"]


def test_patch_paths_reads_target_names():
    patch = "--- a/x.c\n+++ b/x.c\n@@ -1 +1 @@\n-a\n+b\n--- /dev/null\n+++ b/src/new.inc\n@@ -0,0 +1 @@\n+c\n"
    assert ss.patch_paths(patch) == ("x.c", "src/new.inc")


def test_load_spec_validates_shape(tmp_path):
    good = tmp_path / "s.json"
    good.write_text(json.dumps({"commits": [{"subject": "wayland: Do a thing", "body": "Why.", "files": {"a.c": "all"}}]}))
    spec = ss.load_spec(good)
    assert spec[0].subject == "wayland: Do a thing"
    assert spec[0].files == {"a.c": "all"}
    bad = tmp_path / "b.json"
    bad.write_text(json.dumps({"commits": [{"subject": "", "body": "", "files": {}}]}))
    with pytest.raises(ValueError):
        ss.load_spec(bad)


def test_body_may_be_a_list_of_lines(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"commits": [{"subject": "s", "body": ["one", "", "two"], "files": {"a.c": "all"}}]}))
    assert ss.load_spec(path)[0].body == "one\n\ntwo"


def test_spec_rules_group_by_file():
    commits = (ss.CommitSpec("one", "b", {"a.c": [[1, 2]]}), ss.CommitSpec("two", "b", {"a.c": "all", "b.c": "all"}))
    rules = ss.rules_by_file(commits)
    assert set(rules) == {"a.c", "b.c"}
    assert rules["a.c"].commit_for_line(1) == 0
    assert rules["a.c"].commit_for_line(9) == 1


def test_files_in_spec_must_match_patch():
    commits = (ss.CommitSpec("one", "b", {"a.c": "all"}),)
    with pytest.raises(ValueError, match="b.c"):
        ss.check_coverage(commits, ("a.c", "b.c"))
    with pytest.raises(ValueError, match="z.c"):
        ss.check_coverage((ss.CommitSpec("one", "b", {"z.c": "all", "a.c": "all", "b.c": "all"}),), ("a.c", "b.c"))


def test_message_includes_body_and_trailer():
    commit = ss.CommitSpec("wayland: Do", "Because.", {"a.c": "all"})
    assert ss.commit_message(commit, ("Signed-off-by: A <a@example.org>",)) == (
        "wayland: Do\n\nBecause.\n\nSigned-off-by: A <a@example.org>\n")


def test_plan_series_checks_every_commit_touches_something():
    commits = (ss.CommitSpec("one", "b", {"f": "all"}), ss.CommitSpec("two", "b", {"f": [[99, 99]]}))
    with pytest.raises(ValueError, match="two"):
        ss.plan_series(commits, {"f": (ORIG, FINAL)})


def test_split_lines_uses_lf_only_and_round_trips():
    text = "a\x0cb\r\nc d\ne"
    lines = ss.split_lines(text)
    assert lines == ["a\x0cb\r\n", "c d\n", "e"]
    assert "".join(lines) == text
    assert ss.split_lines("") == []
    assert ss.split_lines("x\n") == ["x\n"]


def test_read_and_write_preserve_crlf(tmp_path):
    path = tmp_path / "f.c"
    path.write_bytes(b"one\r\ntwo\x0c\n")
    lines = ss._read_lines(path)
    assert lines == ["one\r\n", "two\x0c\n"]
    ss._write_lines(path, lines)
    assert path.read_bytes() == b"one\r\ntwo\x0c\n"


def test_patch_paths_ignores_content_lines_that_look_like_headers():
    patch = "--- a/x.c\n+++ b/x.c\n@@ -1 +1,2 @@\n a\n+++ b/fake\n"
    assert ss.patch_paths(patch) == ("x.c",)


def test_patch_paths_refuses_deletions():
    with pytest.raises(ValueError, match="deletions"):
        ss.patch_paths("--- a/gone.c\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n")


@pytest.mark.parametrize("bad", ["../outside.c", "src/../../x", "/abs/file.c", ".git/config"])
def test_patch_paths_refuses_unsafe_targets(bad):
    with pytest.raises(ValueError, match="unsafe"):
        ss.patch_paths(f"--- a/{bad}\n+++ b/{bad}\n@@ -0,0 +1 @@\n+x\n")


def _script_value(name: str) -> str:
    script = (ROOT / "integrations/upstream/regenerate-patches").read_text(encoding="utf-8")
    match = re.search(rf"^{name}=(\S+)$", script, re.M)
    assert match, name
    return match.group(1)


@pytest.mark.parametrize("prefix,patch", [
    ("mutter", "native/mutter-window-control/mutter-48.7.patch"),
    ("kwin", "native/kwin-window-control/kwin-6.3.6.patch"),
])
def test_regenerate_pins_the_upstream_base_commits(prefix, patch):
    commit = _script_value(f"{prefix}_commit")
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    readme = (ROOT / "docs/upstream/patches/README.md").read_text(encoding="utf-8")
    assert f"`{commit[:9]}" in readme
    series = sorted((ROOT / "docs/upstream/patches" / prefix).glob("*.patch"))
    assert series and all(path.read_text(encoding="utf-8").startswith("From ") for path in series)
    assert (ROOT / patch).is_file()
