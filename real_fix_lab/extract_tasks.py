"""Extract real bug-fix units from the third-party repo into self-contained snapshots.

For each task we store:
- source files at the PARENT commit (the real buggy code)
- test files at the FIX commit (the tests the original author wrote)
- the real commit diff as evidence (sha, author, date are checkable on GitHub)

This breaks the "self-authored bug" objection: the bug and tests both come from
a real commit, and the commit SHA can be verified at repo_url/commit/<sha>.
"""
import json
import subprocess
from pathlib import Path
import io
import tarfile

LAB = Path(__file__).resolve().parent
REPO = LAB.parent / "third_party_probe"
TASKS = json.loads((LAB / "tasks.json").read_text(encoding="utf-8"))


def git(*args):
    cp = subprocess.run(["git", *args], cwd=str(REPO),
                        capture_output=True, text=True, errors="replace")
    if cp.returncode != 0:
        raise RuntimeError(f"git {args} failed: {cp.stderr}")
    return cp.stdout


def extract_tree(commit, prefix, dest):
    """Extract all files under prefix at commit into dest, preserving paths."""
    cp = subprocess.run(["git", "ls-tree", "-r", "--name-only", commit, "--", prefix],
                        cwd=str(REPO), capture_output=True, text=True, errors="replace")
    files = [f for f in cp.stdout.strip().splitlines() if f]
    for f in files:
        blob = git("show", f"{commit}:{f}")
        out = dest / f
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(blob, encoding="utf-8")
    return len(files)


for t in TASKS:
    tid = t["id"]
    d = LAB / "tasks" / tid
    bug = d / "bug"          # full source tree at parent commit
    fix = d / "fix"          # full source tree at fix commit
    for base in (bug, fix):
        if base.exists():
            import shutil
            shutil.rmtree(base)

    # Whole package so the target is self-contained and importable.
    # KEY: source = PARENT commit (real bug), tests = FIX commit (author's tests).
    n_src_bug = extract_tree(t["parent_commit"], "src", bug)
    n_tst_bug = extract_tree(t["fix_commit"], "tests", bug)
    extract_tree(t["fix_commit"], "src", fix)
    n_tst_fix = extract_tree(t["fix_commit"], "tests", fix)

    # pyproject for pytest config (from parent commit).
    for name in ("pyproject.toml",):
        try:
            (bug / name).write_text(git("show", f"{t['parent_commit']}:{name}"), encoding="utf-8")
        except Exception:
            pass

    evidence = git("show", "--format=commit %H%nAuthor: %an <%ae>%nDate: %ci%nSubject: %s%n", t["fix_commit"])
    (d / "evidence.txt").write_text(evidence, encoding="utf-8")
    print(f"{tid}: bug tree {n_src_bug} src + {n_tst_bug} test files; fix tree tests {n_tst_fix}")

print("done")
