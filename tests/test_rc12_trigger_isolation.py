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
EXPECTED = [".github/workflows/**", "tests/**", "status.sh", "vercel.json"]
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


def exclusions(push):
    # Accept only the precise, reviewed push mapping. An inclusion filter
    # would reverse the policy and must never satisfy this test.
    lines = [line for line in push.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if lines[:2] != ["    branches: [main]", "    paths-ignore:"]:
        raise ValueError("expected main push with paths-ignore")
    if lines[2:] != [f"      - '{pattern}'" for pattern in EXPECTED]:
        raise ValueError("unexpected push filters")
    return tuple(line.strip()[3:-1] for line in lines[2:])


filters = []
for file in OPERATIONS:
    source = (WORKFLOWS / file).read_text(encoding="utf-8")
    push = push_block(source)
    prefixes = exclusions(push)
    filters.append(prefixes)
    check(f"{file}: exact CI-only exclusions", prefixes == tuple(EXPECTED))
    try:
        exclusions(push.replace("paths-ignore:", "paths:"))
    except ValueError:
        passed += 1
        print(f"PASS {file}: rejects reversed filter")
    else:
        raise AssertionError(file)
    check(f"{file}: main branch remains enabled", "    branches: [main]" in push)
    body = trigger(source)
    check(f"{file}: schedule and manual dispatch retained",
          bool(re.search(r"(?m)^  schedule:", body)) and
          bool(re.search(r"(?m)^  workflow_dispatch:", body)))


def would_trigger(paths):
    def matches(path, pattern):
        return path.startswith(pattern[:-2]) if pattern.endswith("/**") else path == pattern
    # GitHub's behavior: a main push is eligible if any changed path is not ignored.
    decisions = {any(not any(matches(path, rule) for rule in prefixes) for path in paths) for prefixes in filters}
    assert len(decisions) == 1
    return decisions.pop()


check("workflow-only edits excluded", not would_trigger([".github/workflows/full-sweep.yml"]))
check("test-only edits excluded", not would_trigger(["tests/test_rc12_trigger_isolation.py"]))
check("mixed workflow and test edits excluded",
      not would_trigger([".github/workflows/nightly-upgrade-loop.yml", "tests/test_rc10_repair_qualification.py"]))
check("application edits still eligible", would_trigger(["scripts/service.py"]))
check("mixed application and maintenance edits remain eligible",
      would_trigger(["scripts/service.py", "tests/test_service.py"]))
check("docs edits still eligible", would_trigger(["README.md"]))
check("registry data edits still eligible", would_trigger(["SYSTEM_REGISTRY.json"]))

check("dashboard and deployment config isolated", not would_trigger(["status.sh", "vercel.json"]))
check("similar names still eligible", would_trigger(["status.sh.bak"]))
import json
assert json.loads((ROOT/"vercel.json").read_text())["git"]["deploymentEnabled"] is False
print(f"{passed}/{passed} trigger isolation checks passed")
