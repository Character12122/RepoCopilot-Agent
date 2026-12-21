"""Scan a real third-party repo history for reproducible red->green bug-fix units.

A unit is a commit C that:
- changes at least one source file under src/
- changes at least one test file under tests/
- with C's tests applied to C's parent source: the changed tests FAIL (red)
- with C's source + C's tests: the changed tests PASS (green)

We use git worktrees so the user's checkout is never disturbed.
"""
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("E:/ai-test/third_party_probe")
PY = Path("E:/ai-test/.venv/Scripts/python.exe")
OUT = Path(__file__).resolve().parent / "candidates.json"
LIMIT = int(sys.argv[2]) if len(sys.argv) > 2 else 120


def git(*args, cwd=None):
    cp = subprocess.run(["git", *args], cwd=str(cwd or REPO),
                        capture_output=True, text=True, errors="replace")
    return cp.returncode, cp.stdout or "", cp.stderr or ""


def run_tests(cwd, test_files):
    import os
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(cwd) / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [str(PY), "-m", "pytest", *test_files, "-q", "--tb=no", "-p", "no:cacheprovider"]
    cp = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                        errors="replace", env=env, timeout=180)
    out = (cp.stdout or "") + (cp.stderr or "")
    passed = cp.returncode == 0
    lines = out.strip().splitlines()
    return passed, lines[-3:], out


def main():
    rc, log, _ = git("log", "--format=%H|%s", f"-{LIMIT}")
    commits = [line.split("|", 1) for line in log.strip().splitlines() if "|" in line]
    print(f"scanning {len(commits)} commits in {REPO}")

    results = []
    for sha, msg in commits:
        rc, files, _ = git("show", "--pretty=format:", "--name-only", sha)
        changed = [f for f in files.strip().splitlines() if f]
        src = [f for f in changed if f.startswith("src/") and f.endswith(".py")]
        tst = [f for f in changed if f.startswith("tests/") and f.endswith(".py")]
        if not src or not tst:
            continue
        # skip merge commits and huge diffs
        rc, numstat, _ = git("show", "--pretty=format:", "--numstat", sha)
        added = sum(int(l.split("\t")[0]) for l in numstat.strip().splitlines()
                    if l and l.split("\t")[0].isdigit())
        if added > 60:
            continue

        parent = git("rev-parse", f"{sha}^")[1].strip()
        # worktree at parent, then overlay C's test files -> expect RED
        wt = REPO.parent / f"_scan_wt_{sha[:8]}"
        git("worktree", "add", "--detach", str(wt), parent)
        try:
            for tf in tst:
                rc, blob, _ = git("show", f"{sha}:{tf}")
                if rc == 0:
                    target = wt / tf
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(blob, encoding="utf-8")
            red_passed, red_tail, red_full = run_tests(wt, tst)
        finally:
            git("worktree", "remove", "--force", str(wt))

        if red_passed:
            continue  # tests still pass on buggy source -> not a useful unit
        red_kind = "collection_error" if "error during collection" in red_full or "collection errors" in red_full else "test_failed"

        # worktree at C -> expect GREEN
        wt2 = REPO.parent / f"_scan_wt2_{sha[:8]}"
        git("worktree", "add", "--detach", str(wt2), sha)
        try:
            green_passed, green_tail, green_full = run_tests(wt2, tst)
        finally:
            git("worktree", "remove", "--force", str(wt2))

        status = "GREEN_OK" if green_passed else "GREEN_FAIL"
        print(f"[{status}/{red_kind}] {sha[:8]} +{added} | {msg[:60]}")
        results.append({
            "sha": sha,
            "parent": parent,
            "message": msg,
            "src_files": src,
            "test_files": tst,
            "added_lines": added,
            "red_ok": True,
            "red_kind": red_kind,
            "green_ok": green_passed,
            "red_tail": red_tail,
            "green_tail": green_tail,
        })

    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    green = [r for r in results if r["green_ok"]]
    print(f"\nDONE: {len(green)} reproducible red->green units -> {OUT}")


if __name__ == "__main__":
    main()
