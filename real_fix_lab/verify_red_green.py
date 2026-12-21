"""Verify every task is a valid red/green unit: bug tree fails, fix tree passes."""
import json
import os
import subprocess
from pathlib import Path

LAB = Path(__file__).resolve().parent
PY = LAB.parent / ".venv" / "Scripts" / "python.exe"
TASKS = json.loads((LAB / "tasks.json").read_text(encoding="utf-8"))


def run(cwd, test_rel):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(cwd) / "src")
    env["PYTHONIOENCODING"] = "utf-8"
    cp = subprocess.run(
        [str(PY), "-m", "pytest", test_rel, "-q", "--tb=no", "-p", "no:cacheprovider"],
        cwd=str(cwd), capture_output=True, text=True, errors="replace", env=env, timeout=180,
    )
    out = (cp.stdout or "") + (cp.stderr or "")
    return cp.returncode == 0, out.strip().splitlines()[-1] if out.strip() else ""


ok = 0
for t in TASKS:
    tid = t["id"]
    test_rel = t["test_files"][0]
    bug = LAB / "tasks" / tid / "bug"
    fix = LAB / "tasks" / tid / "fix"
    bug_pass, bug_tail = run(bug, test_rel)
    fix_pass, fix_tail = run(fix, test_rel)
    good = (not bug_pass) and fix_pass
    ok += good
    print(f"[{ 'OK' if good else 'BAD' }] {tid} | bug={bug_tail} | fix={fix_tail}")

print(f"\n{ok}/{len(TASKS)} valid red/green units")
