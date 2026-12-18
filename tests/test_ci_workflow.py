"""CI workflow regression tests (Prompt 6).

Structural checks that keep the GitHub Actions configuration honest:
triggers, pinned interpreter, lock-file installs, dependency consistency,
compile, full test matrix with the required security areas, result publishing,
mandatory Windows runner, headless GUI, least-privilege permissions, no secrets
on PR code, and fail-on-test-failure behaviour.
"""
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_DIR = ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOW_DIR / "windows-tests.yml"


@pytest.fixture(scope="module")
def workflow():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(doc, dict)
    return doc


@pytest.fixture(scope="module")
def triggers(workflow):
    # PyYAML parses the bare key `on` as boolean True.
    return workflow.get("on") or workflow.get(True)


def _all_steps(workflow):
    for job_name, job in workflow["jobs"].items():
        for step in job.get("steps", []):
            yield job_name, job, step


def _step_text(step) -> str:
    return "\n".join(str(step.get(k, "")) for k in ("name", "run", "uses", "if"))


def test_workflow_yaml_parses_and_has_jobs(workflow):
    assert WORKFLOW.is_file()
    assert workflow["jobs"]
    job_names = set(workflow["jobs"])
    assert "tests" in job_names
    assert any(j["runs-on"] == "windows-latest" for j in workflow["jobs"].values())


def test_triggers_cover_pr_to_main_feature_pushes_and_manual_dispatch(triggers):
    assert "pull_request" in triggers
    assert "push" in triggers
    assert "workflow_dispatch" in triggers
    assert "main" in triggers["pull_request"]["branches"]


def test_python_version_is_3119_everywhere(workflow):
    assert workflow["env"]["PYTHON_VERSION"] == "3.11.9"
    setup_steps = [s for _, _, s in _all_steps(workflow) if "setup-python" in str(s.get("uses", ""))]
    assert setup_steps, "no setup-python step found"
    for step in setup_steps:
        assert step.get("with", {}).get("python-version") == "${{ env.PYTHON_VERSION }}"
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "3.10" not in text, "legacy Python 3.10 must not remain in CI"


def test_dependencies_install_from_hash_locked_files_with_pip_check(workflow):
    install_steps = [s for _, _, s in _all_steps(workflow)
                     if "--require-hashes" in str(s.get("run", ""))]
    assert install_steps, "no hash-verified lock install step"
    runs = "\n".join(str(s.get("run", "")) for s in install_steps)
    assert "requirements/ai.lock" in runs
    assert "requirements/dev.lock" in runs
    check_steps = [s for _, _, s in _all_steps(workflow) if "pip check" in str(s.get("run", ""))]
    assert check_steps, "pip check step missing"
    # No unpinned ad-hoc installs in CI.
    for job_name, _, step in _all_steps(workflow):
        run = str(step.get("run", ""))
        assert "pip install pytest" not in run
        assert "pip install --upgrade pip" not in run
        assert "ruff" not in run or "ruff check" in run


def test_compile_and_lint_steps_present(workflow):
    runs = "\n".join(str(s.get("run", "")) for _, _, s in _all_steps(workflow))
    assert "compileall" in runs
    assert "app main.py" in runs
    assert "requirements.py" in runs
    assert "ruff check app tests" in runs


def test_full_test_matrix_runs_on_windows_and_linux_with_headless_gui(workflow):
    assert workflow["env"]["QT_QPA_PLATFORM"] == "offscreen"
    tests_job = workflow["jobs"]["tests"]
    assert tests_job["runs-on"] == "${{ matrix.os }}"
    oses = tests_job["strategy"]["matrix"]["os"]
    assert "windows-latest" in oses
    assert any(os_name.startswith("ubuntu-") for os_name in oses)
    # Python 3.11.9 Linux builds exist only up to Ubuntu 24.04.
    assert "ubuntu-24.04" in oses
    assert any("python -m pytest" in str(s.get("run", ""))
               for s in tests_job["steps"])
    # Linux GUI libs installed on the Linux leg only.
    linux_lib = [s for s in tests_job["steps"] if "apt-get install" in str(s.get("run", ""))]
    assert linux_lib and linux_lib[0].get("if") == "runner.os == 'Linux'"


def test_required_security_test_areas_are_explicit_ci_jobs(workflow):
    areas_job = workflow["jobs"]["required-test-areas"]
    matrix = areas_job["strategy"]["matrix"]
    areas = set(matrix["area"])
    for required in ("sqlite-integrity", "financial-period", "backup-restore",
                     "admin-authentication", "audio-preservation"):
        assert required in areas, f"missing required test area {required}"
    include = {entry["area"]: entry["files"] for entry in matrix["include"]}
    assert "tests/test_db_invariants.py" in include["sqlite-integrity"]
    assert "tests/test_accounting_period_guards.py" in include["financial-period"]
    assert "tests/test_backup_restore_staging.py" in include["backup-restore"]
    assert "tests/test_admin_authentication.py" in include["admin-authentication"]
    assert "tests/test_voice_audio_preservation.py" in include["audio-preservation"]


def test_junit_results_and_artifacts_are_published(workflow):
    tests_job = workflow["jobs"]["tests"]
    runs = "\n".join(str(s.get("run", "")) for s in tests_job["steps"])
    assert "--junitxml=" in runs
    assert "GITHUB_STEP_SUMMARY" in runs
    uploads = [s for s in tests_job["steps"]
               if "upload-artifact" in str(s.get("uses", ""))]
    assert uploads, "no artifact upload step"
    assert any("test-results" in str(s.get("with", {}).get("path", "")) for s in uploads)


def test_permissions_are_least_privilege_and_write_only_on_main_publish(workflow):
    assert workflow["permissions"] == {"contents": "read"}
    for job_name, job in workflow["jobs"].items():
        perms = job.get("permissions")
        if perms:
            assert perms == {"contents": "write"}, job_name
            # The only write-capable job must be gated to main pushes, never PRs.
            condition = str(job.get("if", ""))
            assert "github.event_name == 'push'" in condition
            assert "refs/heads/main" in condition
        else:
            # Jobs without explicit permissions inherit contents: read only.
            assert workflow["permissions"] == {"contents": "read"}


def test_no_secrets_used_in_pr_reachable_jobs(workflow):
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "secrets." not in text, "workflow must not reference repository secrets"
    assert "pull_request_target" not in text, "pull_request_target runs untrusted code unsafely"
    # Checkout steps must not persist credentials.
    checkouts = [s for _, _, s in _all_steps(workflow) if "checkout" in str(s.get("uses", ""))]
    assert checkouts
    for step in checkouts:
        assert step.get("with", {}).get("persist-credentials") is False


def test_failures_are_not_masked(workflow):
    for job_name, job, step in _all_steps(workflow):
        assert step.get("continue-on-error") is not True, f"{job_name}: {step.get('name')}"
        run = str(step.get("run", ""))
        assert "|| true" not in run, f"{job_name}: {step.get('name')} masks failures"
        assert "|| exit 0" not in run
    for job_name, job in workflow["jobs"].items():
        assert job.get("continue-on-error") is not True, job_name


def test_windows_build_job_runs_smoke_test_and_exe_build(workflow):
    build = workflow["jobs"]["windows-build"]
    assert build["runs-on"] == "windows-latest"
    runs = "\n".join(str(s.get("run", "")) for s in build["steps"])
    assert "windows_smoke_test.py" in runs
    assert "build_windows.py" in runs
    assert "dist\\AMS\\AMS.exe" in runs
    assert "requirements/build.lock" in runs
    # Upload of the EXE artifact must fail if missing.
    uploads = [s for s in build["steps"] if "upload-artifact" in str(s.get("uses", ""))]
    assert uploads and uploads[0]["with"]["if-no-files-found"] == "error"


def test_dependency_consistency_job_verifies_installed_versions(workflow):
    job = workflow["jobs"]["dependency-consistency"]
    runs = "\n".join(str(s.get("run", "")) for s in job["steps"])
    assert "verify_lock_installation.py" in runs
    assert "pip check" in runs
    assert "test_dependency_lock.py" in runs
    assert (ROOT / "tests" / "verify_lock_installation.py").is_file()


def test_verify_lock_installation_script_reports_matches_and_mismatches(tmp_path):
    import subprocess
    import sys

    script = ROOT / "tests" / "verify_lock_installation.py"
    match = subprocess.run(
        [sys.executable, str(script), "requirements/dev.lock"],
        capture_output=True, text=True, check=False,
    )
    assert match.returncode == 0, match.stdout + match.stderr
    assert "matches" in match.stdout

    fake = tmp_path / "fake.lock"
    fake.write_text("definitely-not-installed-package==9.9.9 \\\n    --hash=sha256:" + "0" * 64 + "\n",
                    encoding="utf-8")
    mismatch = subprocess.run(
        [sys.executable, str(script), str(fake)],
        capture_output=True, text=True, check=False,
    )
    assert mismatch.returncode == 1
    assert "missing" in mismatch.stdout.lower() or "definitely-not-installed-package" in mismatch.stdout


def test_no_other_workflows_with_unsafe_patterns():
    for path in WORKFLOW_DIR.glob("*.y*ml"):
        text = path.read_text(encoding="utf-8")
        assert "pull_request_target" not in text, path.name
        assert "secrets." not in text, path.name
