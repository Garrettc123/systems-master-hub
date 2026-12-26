"""Offline checks for separating CI-only edits from existing operational pushes."""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
OPERATIONS = (
    "echo-revenue-flow.yml", "full-sweep.yml",
    "platform-sweep.yml", "systems-sweep.yml",
    "empire-orchestrator.yml", "enterprise-control-plane.yml",
)
EXPECTED = [".github/workflows/**", "tests/**"]
passed = 0


def trigger(source):
    match = re.search(r"(?m)^on:\n((?:[ \t#].*\n|\n)+)", source)
    assert match, "missing workflow trigger section"
    return match.group(1)


def push_block(source):
    body = trigger(source)
    match = re.search(r"(?m)^  push:\n((?:    .*\n)+)", body)
    assert match, "missing push trigger"
    return match.group(1)


def check(label, condition):
    global passed
    assert condition, label
    passed += 1
    print(f"PASS {label}")


for file in OPERATIONS:
    source = (WORKFLOWS / file).read_text(encoding="utf-8")
    push = push_block(source)
    patterns = re.findall(r"(?m)^      - '([^']+)'$", push)
    check(f"{file}: exact CI-only exclusions", patterns == EXPECTED)
    check(f"{file}: main branch remains enabled", "    branches: [main]" in push)
    body = trigger(source)
    check(f"{file}: schedule and manual dispatch retained",
          bool(re.search(r"(?m)^  schedule:", body)) and
          bool(re.search(r"(?m)^  workflow_dispatch:", body)))


def would_trigger(paths):
    # The only patterns supported here are the two explicit directory subtrees.
    # GitHub's behavior: a main push is eligible if any changed path is not ignored.
    return any(not path.startswith((".github/workflows/", "tests/")) for path in paths)


check("workflow-only edits excluded", not would_trigger([".github/workflows/full-sweep.yml"]))
check("test-only edits excluded", not would_trigger(["tests/test_rc12_trigger_isolation.py"]))
check("mixed workflow and test edits excluded",
      not would_trigger([".github/workflows/nightly-upgrade-loop.yml", "tests/test_rc10_repair_qualification.py"]))
check("application edits still eligible", would_trigger(["scripts/service.py"]))
check("mixed application and maintenance edits remain eligible",
      would_trigger(["scripts/service.py", "tests/test_service.py"]))
check("docs edits still eligible", would_trigger(["README.md"]))
check("registry data edits still eligible", would_trigger(["SYSTEM_REGISTRY.json"]))
print(f"{passed}/{passed} trigger isolation checks passed")
