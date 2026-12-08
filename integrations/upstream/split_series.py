#!/usr/bin/env python3
"""Split one monolithic compositor patch into a reviewable git commit series.

The series is described by a JSON spec. Each commit names the files it touches
and, per file, either ``"all"`` (every change not claimed elsewhere) or a list
of inclusive ``[first, last]`` line ranges in the *final* (fully patched) file.
A changed line belongs to the commit whose range contains it; deleted upstream
lines belong to the owner of the final line that follows them. Every change
must be claimed exactly once, so the last commit always reproduces the
monolithic patch byte for byte.

Usage (run inside a clean clone checked out at the upstream tag):

    split_series.py SPEC PATCH [--trailer "Signed-off-by: ..."]

The script only creates local commits. It never pushes or contacts a forge.
"""
import argparse
import difflib
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

Lines = list[str]
Selector = str | Sequence[Sequence[int]]


@dataclass(frozen=True)
class Block:
    """A non-equal difflib opcode, 0-based half-open on both sides."""

    orig_start: int
    orig_end: int
    final_start: int
    final_end: int


@dataclass(frozen=True)
class CommitSpec:
    subject: str
    body: str
    files: Mapping[str, Selector]


@dataclass(frozen=True)
class FileRules:
    ranges: tuple[tuple[int, int, int], ...]  # (first, last, commit), 1-based inclusive
    default: int | None

    @staticmethod
    def build(selectors: Mapping[int, Selector]) -> "FileRules":
        ranges: list[tuple[int, int, int]] = []
        default: int | None = None
        for commit, selector in sorted(selectors.items()):
            if selector == "all":
                if default is not None:
                    raise ValueError(f"more than one commit claims 'all' (commits {default} and {commit})")
                default = commit
                continue
            if isinstance(selector, str):
                raise ValueError(f"invalid range selector {selector!r}")
            for pair in selector:
                if len(pair) != 2 or not 1 <= pair[0] <= pair[1]:
                    raise ValueError(f"invalid range {pair!r}")
                ranges.append((int(pair[0]), int(pair[1]), commit))
        ranges.sort()
        for (_, last, _), (first, _, _) in zip(ranges, ranges[1:], strict=False):
            if first <= last:
                raise ValueError(f"ranges overlap at line {first}")
        return FileRules(tuple(ranges), default)

    def commit_for_line(self, line: int) -> int | None:
        for first, last, commit in self.ranges:
            if first <= line <= last:
                return commit
        return self.default


@dataclass(frozen=True)
class FilePlan:
    path: str
    orig: tuple[str, ...] | None
    final: tuple[str, ...]
    opcodes: tuple[tuple[str, int, int, int, int], ...]
    deletion_commit: tuple[int, ...]  # per opcode, -1 when nothing is deleted
    insertion_commit: tuple[int, ...]  # per final line, -1 when unchanged

    def commits(self) -> frozenset[int]:
        used = {c for c in self.deletion_commit if c >= 0} | {c for c in self.insertion_commit if c >= 0}
        return frozenset(used)

    def version(self, commit: int) -> Lines | None:
        """File content after ``commit`` (0-based); None while a new file does not exist yet."""
        if self.orig is None and not any(0 <= c <= commit for c in self.insertion_commit):
            return None
        orig = self.orig or ()
        out: Lines = []
        for index, (tag, i1, i2, j1, j2) in enumerate(self.opcodes):
            if tag == "equal":
                out.extend(orig[i1:i2])
                continue
            if self.deletion_commit[index] > commit:
                out.extend(orig[i1:i2])
            out.extend(line for j, line in zip(range(j1, j2), self.final[j1:j2], strict=True) if self.insertion_commit[j] <= commit)
        return out


def change_blocks(orig: Sequence[str], final: Sequence[str]) -> tuple[Block, ...]:
    matcher = difflib.SequenceMatcher(a=list(orig), b=list(final), autojunk=False)
    return tuple(Block(i1, i2, j1, j2) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal")


def plan_file(path: str, orig: Sequence[str] | None, final: Sequence[str], rules: FileRules) -> FilePlan:
    matcher = difflib.SequenceMatcher(a=list(orig or ()), b=list(final), autojunk=False)
    opcodes = tuple(matcher.get_opcodes())
    insertion = [-1] * len(final)
    deletion: list[int] = []
    missing: list[str] = []
    for tag, i1, i2, j1, j2 in opcodes:
        if tag == "equal":
            deletion.append(-1)
            continue
        for j in range(j1, j2):
            owner = rules.commit_for_line(j + 1)
            if owner is None:
                missing.append(f"{path}:{j + 1}")
            insertion[j] = -1 if owner is None else owner
        if i1 == i2:
            deletion.append(-1)
            continue
        anchor = j1 + 1  # first replacement line, or the line that follows a pure deletion
        owner = rules.commit_for_line(anchor)
        if owner is None:
            missing.append(f"{path}:{anchor} (deletion)")
        deletion.append(-1 if owner is None else owner)
    if missing:
        shown = ", ".join(missing[:20]) + (f" and {len(missing) - 20} more" if len(missing) > 20 else "")
        raise ValueError("unassigned changes: " + shown)
    frozen_orig = None if orig is None else tuple(orig)
    return FilePlan(path, frozen_orig, tuple(final), opcodes, tuple(deletion), tuple(insertion))


def _checked_path(path: str) -> str:
    parts = Path(path).parts
    if not path or Path(path).is_absolute() or ".." in parts or (parts and parts[0] == ".git"):
        raise ValueError(f"refusing unsafe path in patch: {path!r}")
    return path


def patch_paths(patch_text: str) -> tuple[str, ...]:
    """Target paths of a unified diff; file deletions and unsafe paths are refused."""
    paths = []
    lines = patch_text.split("\n")
    for previous, line in zip(["", *lines], lines, strict=False):
        if not previous.startswith("--- "):
            continue  # a "+++" line is only a header right after a "---" line
        if line.startswith("+++ /dev/null"):
            raise ValueError(f"file deletions are not supported: {previous[4:].strip()!r}")
        if line.startswith("+++ b/"):
            paths.append(_checked_path(line[len("+++ b/"):].split("\t")[0]))
    return tuple(paths)


def load_spec(path: Path) -> tuple[CommitSpec, ...]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    commits = []
    for entry in data.get("commits", []):
        body = entry.get("body", "")
        if isinstance(body, list):
            body = "\n".join(body)
        files = entry.get("files")
        if not entry.get("subject") or not isinstance(files, dict) or not files:
            raise ValueError(f"commit needs a subject and files: {entry!r}")
        commits.append(CommitSpec(entry["subject"], body, dict(files)))
    if not commits:
        raise ValueError("spec has no commits")
    return tuple(commits)


def rules_by_file(commits: Sequence[CommitSpec]) -> dict[str, FileRules]:
    grouped: dict[str, dict[int, Selector]] = {}
    for index, commit in enumerate(commits):
        for path, selector in commit.files.items():
            grouped.setdefault(path, {})[index] = selector
    return {path: FileRules.build(selectors) for path, selectors in grouped.items()}


def check_coverage(commits: Sequence[CommitSpec], paths: Sequence[str]) -> None:
    named = {path for commit in commits for path in commit.files}
    missing = sorted(set(paths) - named)
    extra = sorted(named - set(paths))
    if missing or extra:
        raise ValueError(f"spec/patch mismatch: missing {missing}, not in patch {extra}")


def plan_series(commits: Sequence[CommitSpec], contents: Mapping[str, tuple[Sequence[str] | None, Sequence[str]]]) -> dict[str, FilePlan]:
    check_coverage(commits, tuple(contents))
    rules = rules_by_file(commits)
    plans = {path: plan_file(path, orig, final, rules[path]) for path, (orig, final) in contents.items()}
    used = set().union(*(plan.commits() for plan in plans.values()))
    empty = [commits[i].subject for i in range(len(commits)) if i not in used]
    if empty:
        raise ValueError(f"commits without changes: {empty}")
    return plans


def commit_message(commit: CommitSpec, trailers: Sequence[str]) -> str:
    parts = [commit.subject]
    if commit.body.strip():
        parts.append(commit.body.strip())
    if trailers:
        parts.append("\n".join(trailers))
    return "\n\n".join(parts) + "\n"


# --- git driver ---------------------------------------------------------------

def _git(*args: str, stdin: str | None = None) -> str:
    result = subprocess.run(["git", *args], input=stdin, text=True, capture_output=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def split_lines(text: str) -> Lines:
    """Split on LF only, keeping line ends, so numbering matches git and editors.

    str.splitlines() would also split on form feeds, CR and Unicode separators.
    """
    lines = [line + "\n" for line in text.split("\n")]
    lines[-1] = lines[-1][:-1]
    return lines if lines[-1] else lines[:-1]


def _read_lines(path: Path) -> Lines | None:
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as handle:  # keep CRLF bytes as they are
        return split_lines(handle.read())


def _write_lines(path: Path, lines: Lines | None) -> None:
    if lines is None:
        if path.exists():
            path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write("".join(lines))


def collect_contents(patch: Path, paths: Sequence[str]) -> dict[str, tuple[Lines | None, Lines]]:
    if _git("status", "--porcelain").strip():
        raise RuntimeError("the upstream checkout must be clean")
    originals = {path: _read_lines(Path(path)) for path in paths}
    _git("apply", "--whitespace=nowarn", str(patch))
    finals = {path: _read_lines(Path(path)) for path in paths}
    for path, original in originals.items():
        _write_lines(Path(path), original)
    if _git("status", "--porcelain").strip():
        raise RuntimeError("could not restore the upstream checkout after reading the patch")
    return {path: (originals[path], finals[path] or []) for path in paths}


def write_series(commits: Sequence[CommitSpec], plans: Mapping[str, FilePlan], trailers: Sequence[str]) -> None:
    for index, commit in enumerate(commits):
        for path, plan in plans.items():
            _write_lines(Path(path), plan.version(index))
        present = [path for path in plans if Path(path).exists()]
        absent = [path for path in plans if not Path(path).exists()]
        if present:
            _git("add", "--", *present)
        if absent:
            _git("rm", "--quiet", "--cached", "--ignore-unmatch", "--", *absent)
        _git("commit", "--quiet", "--file=-", stdin=commit_message(commit, trailers))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", type=Path)
    parser.add_argument("patch", type=Path)
    parser.add_argument("--trailer", action="append", default=[], help="trailer line appended to every commit")
    parser.add_argument("--check", action="store_true", help="validate the spec without committing")
    args = parser.parse_args(argv)
    commits = load_spec(args.spec)
    paths = patch_paths(args.patch.read_text(encoding="utf-8"))
    plans = plan_series(commits, collect_contents(args.patch.resolve(), paths))
    if args.check:
        for index, commit in enumerate(commits):
            touched = sorted(path for path, plan in plans.items() if index in plan.commits())
            print(f"{index + 1:02d} {commit.subject}\n    " + "\n    ".join(touched))
        return 0
    write_series(commits, plans, tuple(args.trailer))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError) as error:
        print(f"split_series: {error}", file=sys.stderr)
        sys.exit(1)
