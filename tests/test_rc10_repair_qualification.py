"""Offline workflow regressions: real guarded shell blocks; synthetic inputs only."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import textwrap

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github/workflows"
PASSED = 0


def step(filename, name):
    content = (WORKFLOWS / filename).read_text(encoding="utf-8")
    start = f"      - name: {name}\n"
    assert content.count(start) == 1, name
    return content.split(start, 1)[1].split("\n      - name:", 1)[0]


def shell(filename, name):
    source = step(filename, name)
    marker = "        run: |\n"
    assert source.count(marker) == 1, name
    body = source.split(marker, 1)[1]
    lines = []
    for line in body.splitlines():
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line)
    block = textwrap.dedent("\n".join(lines)) + "\n"
    subprocess.run(["bash", "-n"], input=block, text=True, check=True)
    return block


def passed(name):
    global PASSED
    PASSED += 1
    print(f"PASS {name}", flush=True)


def env(**kwargs):
    # Do not inherit runner token, secret or user configuration variables.
    return {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", **kwargs}


NIGHTLY = "nightly-upgrade-loop.yml"
registry_script = shell(NIGHTLY, "Prepare registry update for review")
artifact = step(NIGHTLY, "Retain registry review candidate")
assert "git push" not in registry_script and "git commit" not in registry_script
assert "if: steps.registry_review.outputs.changed == 'true'" in artifact
assert "retention-days: 1" in artifact
passed("registry: no direct push or commit; conditional retention")

for label, changed, expected, staged in [
    ("unchanged", '{"systems":[]}\n', 0, False),
    ("changed", '{"systems":["fixture"]}\n', 0, False),
    ("staged", '{"systems":["fixture"]}\n', 0, True),
    ("malformed", "not JSON", 1, False),
    ("missing", None, 1, False),
]:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        repo = root / "fixture"
        repo.mkdir()
        def git(*args):
            return subprocess.run(["git", *args], cwd=repo, check=True, text=True,
                                  capture_output=True, env=env(HOME=tmp, GIT_CONFIG_NOSYSTEM="1"))
        git("init", "-q")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        registry = repo / "SYSTEM_REGISTRY.json"
        registry.write_text('{"systems":[]}\n')
        git("add", registry.name)
        git("commit", "-qm", "synthetic fixture")
        before = git("rev-parse", "HEAD").stdout
        if changed is None:
            registry.unlink()
        else:
            registry.write_text(changed)
        if staged:
            git("add", registry.name)
        output = root / "output"
        result = subprocess.run(["bash", "-c", registry_script], cwd=repo,
            env=env(HOME=tmp, GIT_CONFIG_NOSYSTEM="1", RUNNER_TEMP=tmp, GITHUB_OUTPUT=str(output)),
            capture_output=True, text=True)
        assert (result.returncode != 0) == bool(expected), label
        assert git("rev-parse", "HEAD").stdout == before
        if expected:
            assert not output.exists(), label
        else:
            is_changed = label != "unchanged"
            assert output.read_text() == f"changed={str(is_changed).lower()}\n"
            patch = (root / "registry-update.patch").read_text()
            assert bool(patch) == is_changed
            if is_changed:
                assert "fixture" in patch
        passed(f"registry: {label}")

DASHBOARD = "update-status-dashboard.yml"
dashboard_script = shell(DASHBOARD, "Collect and validate status snapshot")
actual = (ROOT / "status.sh").read_text(encoding="utf-8")
inventory = re.search(r"^REPOS=\(\s*\n(.*?)^\)", actual, re.M | re.S)
assert inventory is not None
repos = shlex.split(inventory.group(1), comments=True)
assert len(repos) >= 3 and len(repos) == len(set(repos))
a, b, c = repos[:3]
cases = [
    ("mixed", [{"repo":a,"ci_state":"success"},{"repo":b,"ci_state":"failure"},{"repo":c,"ci_state":"pending"}], 0, f"| repositories not returned | {len(repos)-3} |", "table", False),
    ("json", [{"repo":a,"ci_state":"success"}], 0, '"reported_success": 1', "json", False),
    ("empty", [], 1, "No repository data was returned", "table", False),
    ("duplicate", [{"repo":a,"ci_state":"success"}]*2, 1, "invalid snapshot", "table", False),
    ("unexpected", [{"repo":"not-in-inventory___","ci_state":"success"}], 1, "invalid snapshot", "table", False),
    ("missing state", [{"repo":a}], 1, "invalid snapshot", "table", False),
    ("bad shape", {}, 1, "invalid snapshot", "table", False),
    ("non-object", [123], 1, "invalid snapshot", "table", False),
    ("malformed JSON", "{", 1, "invalid snapshot", "table", False),
    ("unknown state", [{"repo":a,"ci_state":"no_status"}], 0, "| reported unknown or pending | 1 |", "table", False),
    ("collector failure", [], 1, "collection failed", "table", True),
]
for name, rows, expected, message, fmt, fail in cases:
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p/"fixture.json").write_text(rows if isinstance(rows,str) else json.dumps(rows))
        # Retain the real static inventory, but never run the real network collector.
        (p/"status.sh").write_text("REPOS=(\n" + "\n".join(shlex.quote(r) for r in repos) +
                                  "\n)\n" + ("exit 9\n" if fail else "cat fixture.json\n"))
        summary = p/"summary.md"
        result = subprocess.run(["bash","-c",dashboard_script],cwd=p,
            env=env(HOME=tmp,RUNNER_TEMP=tmp,GITHUB_STEP_SUMMARY=str(summary),REPORT_FORMAT=fmt),
            capture_output=True,text=True)
        assert (result.returncode != 0)==bool(expected), (name,result.stderr)
        assert message in summary.read_text(), name
        passed(f"dashboard: {name}")

VAULT = "garcar-vault-sync.yml"
vault_script = shell(VAULT, "Validate bootstrap configuration")
fallback = step(VAULT, "GitHub-only fallback")
assert "if: success() && github.event_name == 'workflow_dispatch' && steps.config.outputs.mode == 'github_only' && steps.config.outputs.pat_ready == 'true'" in fallback
vault_source=(WORKFLOWS/VAULT).read_text()
assert vault_source.index("- name: Validate bootstrap configuration") < vault_source.index("- name: Check out repository")
passed("vault: preflight precedes setup and blocks implicit fallback")
token="fixture-token-only"
pat="fixture-pat-only"
addr="https://vault.invalid"
auth={"VAULT_ADDR":addr,"VAULT_TOKEN":token}
cases=[
 ("scheduled missing address","schedule","sync",{},"vault_address_missing",1),
 ("scheduled placeholder","schedule","sync",{"VAULT_ADDR":"https://example.com","VAULT_TOKEN":token},"vault_address_placeholder",1),
 ("scheduled placeholder uppercase","schedule","sync",{"VAULT_ADDR":"HTTPS://YOUR-VAULT-DOMAIN.COM","VAULT_TOKEN":token},"vault_address_placeholder",1),
 ("scheduled missing auth","schedule","sync",{"VAULT_ADDR":addr},"vault_authentication_missing",1),
 ("scheduled partial app role","schedule","sync",{"VAULT_ADDR":addr,"VAULT_ROLE_ID":"fixture-role"},"vault_authentication_missing",1),
 ("scheduled token configured","schedule","sync",auth,"ready",0),
 ("scheduled app role configured","schedule","sync",{"VAULT_ADDR":addr,"VAULT_ROLE_ID":"fixture-role","VAULT_SECRET_ID":"fixture-secret"},"ready",0),
 ("scheduled cannot rotate","schedule","rotate",auth,"scheduled_mode_not_sync",1),
 ("scheduled cannot fallback","schedule","github_only",{"GHPAT":pat},"scheduled_mode_not_sync",1),
 ("manual sync missing vault","workflow_dispatch","sync",{"GHPAT":pat},"vault_address_missing",1),
 ("manual dry_run missing vault","workflow_dispatch","dry_run",{"GHPAT":pat},"vault_address_missing",1),
 ("manual rotate missing vault","workflow_dispatch","rotate",{"GHPAT":pat},"vault_address_missing",1),
 ("manual explicit github_only missing PAT","workflow_dispatch","github_only",{},"github_only_token_missing",1),
 ("manual explicit github_only GHPAT","workflow_dispatch","github_only",{"GHPAT":pat},"ready",0),
 ("manual explicit github_only PAT_TOKEN","workflow_dispatch","github_only",{"PAT_TOKEN":pat},"ready",0),
 ("manual sync configured","workflow_dispatch","sync",auth,"ready",0),
 ("manual unsupported mode","workflow_dispatch","surprise",auth,"unsupported_mode",1),
 ("unexpected trigger","push","sync",auth,"unsupported_trigger",1),
 ("manual ensure missing auth","workflow_dispatch","ensure",{"VAULT_ADDR":addr},"vault_authentication_missing",1),
 ("manual full missing config","workflow_dispatch","full",{},"vault_address_missing",1),
]
for name,event,mode,values,reason,expected in cases:
    with tempfile.TemporaryDirectory() as tmp:
        output=Path(tmp)/"output"
        result=subprocess.run(["bash","-c",vault_script],cwd=tmp,
            env=env(HOME=tmp,EVENT_NAME=event,REQUESTED_MODE=mode,GITHUB_OUTPUT=str(output),**values),
            capture_output=True,text=True)
        assert result.returncode==expected, name
        outputs=output.read_text()
        assert f"preflight_reason={reason}\n" in outputs
        combined=result.stdout+result.stderr+outputs
        assert all(v not in combined for v in (token,pat,addr,"fixture-role","fixture-secret"))
        passed(f"vault: {name}")

# Run the real collector against an offline stand-in for the GitHub API.
with tempfile.TemporaryDirectory() as tmp:
    fake = Path(tmp) / "curl"
    fake.write_text("""#!/bin/bash
case "${!#}" in
  */check-runs*) printf '%s' "$CHECKS" ;;
  */status) printf '%s' "$COMBINED" ;;
  *) printf '%s' "$FIXTURE" ;;
esac
""")
    fake.chmod(0o700)
    description = 'C:\\workspace "test"\nsecond\tline — ✓'
    fixture = dict(description=description, language='A"B', open_issues_count=3)
    settings = env(HOME=tmp, FIXTURE=json.dumps(fixture),
                   COMBINED=json.dumps(dict(state="success", sha="a"*40, total_count=1)),
                   CHECKS=json.dumps(dict(total_count=0, check_runs=[])))
    settings["PATH"] = tmp + os.pathsep + settings["PATH"]
    raw = subprocess.check_output(["bash", str(ROOT/"status.sh"), "--repo", "fixture",
                                  "--format", "json"], cwd=tmp, env=settings, timeout=10)
    record, = json.loads(raw)
    assert record["description"] == description and record["language"] == fixture["language"]
    assert record["open_issues"] == 3 and record["ci_state"] == "success"
    passed("dashboard: real collector JSON round trip")
    for state, count, results, extra, expected in [
        ("success", 1, ["failure"], 0, "failure"),
        ("failure", 1, ["success"], 0, "failure"),
        ("success", 1, [None], 0, "pending"),
        ("pending", 0, ["success", "skipped"], 0, "success"),
        ("pending", 1, ["success"], 0, "pending"),
        ("pending", 0, [], 0, "no_status"),
        ("success", 1, ["success"], 1, "unknown"),
        ("success", 1, ["cancelled"], 0, "failure"),
        ("success", 1, [], 0, "unknown"),
    ]:
        runs = [dict(status="completed" if c else "queued", conclusion=c) for c in results]
        settings["COMBINED"] = json.dumps(dict(state=state, total_count=count, sha="a"*40))
        settings["CHECKS"] = json.dumps(dict(total_count=len(runs)+extra, check_runs=runs)) if results or count==0 else "null"
        raw = subprocess.check_output(["bash", str(ROOT/"status.sh"), "--repo", "fixture",
                                       "--format", "json"], cwd=tmp, env=settings, timeout=10)
        assert json.loads(raw)[0]["ci_state"] == expected, raw
        passed(f"collector: {state}/{count} with {results} and {extra} omitted -> {expected}")
print(f"{PASSED}/{PASSED} offline regression checks passed")
