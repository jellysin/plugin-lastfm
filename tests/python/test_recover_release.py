"""Recovery publishes the original signed bytes through a manual, main-only workflow."""

import json
import os
import re
import shutil
import subprocess  # nosec B404  # runs fixed Bash argv for local workflow fixtures
import sys
import tempfile
import unittest
from pathlib import Path
from textwrap import dedent

from tools.canary import block

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
VERIFY = ".github/actions/verify-signed"
ACTION = ROOT / VERIFY / "action.yml"
RECOVERY_VERIFY = "./build/recovery-main/" + VERIFY
PUBLISH = "jellysin/release-helper/actions/publish"
VALIDATE = "Validate recovery inputs"
TAG_CHECKOUT = "Check out the exact tag and fetch origin/main"
CHECK_RUN = "Verify the failed release run for this tag"
DOWNLOAD = "actions/download-artifact"
STAGE = "Stage the downloaded artifacts for verification"
COPY = "Copy verified signature bundles into dist"
PINNED_ACTION = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}")
BUILT_IN_CREDENTIAL_EXPRESSION = "${{ github.token }}"

# This reader accepts the layout used by release.yml and recover-release.yml.
# Each entry gives the child node and the complete line allowed under its parent.
SCRIPT_INDENT = " " * 10
VALUE = r"[A-Za-z0-9_.$/][^\t]*"
JOB_LAYOUT = {
    "jobs": (("job", r"[A-Za-z_][A-Za-z0-9_-]*:"),),
    "job": (
        ("mapping", r"(concurrency|permissions|secrets|steps|with):"),
        ("value", rf"(?:if|needs|runs-on|timeout-minutes|uses): {VALUE}"),
    ),
    "steps": (("step", rf"- (?:name|uses): {VALUE}"),),
    "step": (
        ("mapping", r"(env|with):"),
        ("run", r"run: \|"),
        ("value", rf"(?:shell|uses): {VALUE}"),
    ),
    "concurrency": (("value", rf"(?:group|cancel-in-progress|queue): {VALUE}"),),
    "permissions": (("value", r"(?:actions|attestations|contents|id-token|issues|pull-requests): (?:read|write)"),),
    "secrets": (("value", rf"(?:LASTFM_API_KEY|LASTFM_SHARED_SECRET): {VALUE}"),),
    "env": (("value", rf"(?:DISPATCH_REF|GH_TOKEN|RELEASE_TAG|RELEASE_RUN_ID): {VALUE}"),),
    "with": (("value", rf"(?:directory|fetch-depth|github-token|name|path|persist-credentials|ref|run-id|"
               rf"signer-workflow|source-ref|sparse-checkout|tag|token|verified-tag-recovery): {VALUE}"),),
}


def jobs_body(text):
    before, _, body = ("\n" + text).partition("\njobs:\n")
    return before.count("\n") + 2, body


def layout_node(parent, line):
    for node, pattern in JOB_LAYOUT.get(parent, ()):
        match = re.fullmatch(pattern, line)
        if match:
            return match[1] if node == "mapping" else node
    return None


def job_layout_violations(text):
    first_line, body = jobs_body(text)
    parents = {0: "jobs"}
    script = False
    wrong = []
    for number, line in enumerate(body.splitlines(), first_line):
        if not line.strip() or (script and line.startswith(SCRIPT_INDENT)):
            continue
        script = False
        content = line.lstrip(" ")
        if content.startswith("#"):
            continue
        indent = len(line) - len(content)
        node = layout_node(parents.get(indent - 2), content)
        parents = {depth: parent for depth, parent in parents.items() if depth < indent}
        if node is None:
            wrong.append(f"unsupported jobs layout at line {number}: {content}")
            continue
        parents[indent] = node
        script = node == "run"
    return wrong


def job_steps(text):
    """Keep ordered steps grouped by job, using the repository's workflow indentation."""
    _, jobs = jobs_body(text)
    jobs = jobs.rstrip("\n") + "\n"
    return [re.split(r"(?m)^      - ", job)[1:] for job in re.split(r"(?m)^  [\w-]+:\n", jobs)[1:]]


def step_value(step, key):
    match = re.search(rf"(?m)^(?:        )?{key}:[ ]*(.*)$", step)
    return match[1] if match else ""


def script_body(step):
    _, _, body = step.partition("\n        run: |\n")
    lines = []
    for line in body.splitlines(keepends=True):
        if line.strip() and not line.startswith(SCRIPT_INDENT):
            break
        lines.append(line)
    return dedent("".join(lines))


def verify_before_publish(text, verifier):
    if job_layout_violations(text):
        return False
    uses = [(job, index, step) for job, steps in enumerate(job_steps(text)) for index, step in enumerate(steps)]
    verifiers = [(job, index, step) for job, index, step in uses if step_value(step, "uses") == verifier]
    publishers = [(job, index, step) for job, index, step in uses if step_value(step, "uses").startswith(PUBLISH + "@")]
    if len(verifiers) != 1 or len(publishers) != 1:
        return False
    (verify_job, verify_index, _), (publish_job, publish_index, _) = verifiers[0], publishers[0]
    return verify_job == publish_job and verify_index < publish_index


def required_dispatch_inputs(lines):
    dispatch = block(lines, "on:")
    trigger = [line for line in dispatch if len(line) - len(line.lstrip()) <= 6]
    inputs = re.findall(r"(?m)^        (?:required|type): .+$", "\n".join(dispatch))
    return trigger == ["  workflow_dispatch:", "    inputs:", "      tag:", "      run-id:"] and inputs == [
        "        required: true", "        type: string",
    ] * 2


def scope_violations(text):
    lines = text.splitlines()
    wrong = job_layout_violations(text)
    if not required_dispatch_inputs(lines):
        wrong.append("manual dispatch with required string tag and run ID")
    permissions = re.search(r"(?m)^    permissions:\n((?: {6}[^\n]*\n)+)", text)
    if re.findall(r"(?m)^ *permissions:.*$", text) != ["permissions: {}", "    permissions:"] or not permissions or (
        permissions[1].splitlines() != ["      contents: write", "      attestations: read", "      actions: read"]
    ):
        wrong.append("only the publish job receives the three required permissions")
    if len(job_steps(text)) != 1 or re.findall(r"(?m)^    if: .+$", text) != ["    if: github.ref == 'refs/heads/main'"]:
        wrong.append("one job guarded to main")
    if not re.search(r"(?m)^    timeout-minutes: [1-9][0-9]*$", text):
        wrong.append("bounded job duration")
    if block(lines, "concurrency:") != [
        "  # One queue per ref and tag: a recovery for another tag, or a dispatch from another ref, never replaces a pending one.",
        "  group: recover-release-${{ github.ref }}-${{ inputs.tag }}", "  cancel-in-progress: false",
        "  # Group names ignore case, so keep every pending recovery instead of replacing it.", "  queue: max",
    ] or not re.search(
        r"(?m)^      group: publish-refs/tags/\$\{\{ inputs\.tag \}\}\n      cancel-in-progress: false$", text
    ):
        wrong.append("one recovery at a time per tag and shared publication group for the tag")
    return wrong


def release_run_check_in_order(steps):
    expected = [TAG_CHECKOUT, CHECK_RUN, DOWNLOAD]
    names = [step_value(step, "name") or step_value(step, "uses").partition("@")[0] for step in steps]
    return [name for name in names if name in expected] == expected


def recovery_step_violations(steps):
    scripts = [(step_value(step, "name"), script) for step in steps if (script := script_body(step))]
    uses = [action.partition(" #")[0] for step in steps if (action := step_value(step, "uses"))]
    actions = [action.partition("@")[0] for action in uses]
    wrong = []
    expected_actions = ["actions/checkout", "actions/checkout", DOWNLOAD, RECOVERY_VERIFY, PUBLISH]
    if actions != expected_actions or [name for name, _ in scripts] != [VALIDATE, CHECK_RUN, STAGE]:
        wrong.append("only the expected recovery actions and scripts")
    if not all(action == RECOVERY_VERIFY or PINNED_ACTION.fullmatch(action) for action in uses):
        wrong.append("every remote action pinned to a full commit SHA")
    if any("${{" in script for _, script in scripts):
        wrong.append("no expressions in shell scripts")
    if not release_run_check_in_order(steps):
        wrong.append("failed release run verification between tag checkout and artifact download")
    return wrong


def execution_violations(text, release):
    wrong = recovery_step_violations([step for job in job_steps(text) for step in job])
    if re.search(r"\bsecrets\s*[.\[:]", text):
        wrong.append("only the built-in token")
    publishers = [step for job in job_steps(text) for step in job if step_value(step, "uses").startswith(PUBLISH + "@")]
    if [re.findall(r"(?m)^          token: (.*)$", step) for step in publishers] != [[BUILT_IN_CREDENTIAL_EXPRESSION]]:
        wrong.append("publisher receives the built-in token")
    publish_pattern = rf"{re.escape(PUBLISH)}@[0-9a-f]{{40}}"
    if not re.findall(publish_pattern, release) or re.findall(publish_pattern, text) != re.findall(publish_pattern, release):
        wrong.append("same pinned publisher as release")
    if [line for line in text.splitlines() if "verified-tag-recovery:" in line] != ["          verified-tag-recovery: true"]:
        wrong.append("verified tag recovery enabled")
    if not verify_before_publish(text, RECOVERY_VERIFY):
        wrong.append("verification before publication in the same job")
    return wrong


def bash(script, directory, **variables):
    # Run only the local workflow script under test, with Actions' Bash error handling.
    return subprocess.run(  # nosec B603  # noqa: S603 - fixed Bash argv for local workflow fixtures, no shell wrapper
        ["bash", "--noprofile", "--norc", "-p", "-e", "-o", "pipefail", "-c", script],  # noqa: S607 - standard Bash executable
        cwd=directory, env={**os.environ, **variables}, capture_output=True, text=True, timeout=10, check=False,
    )


class RecoveryWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.recovery = (WORKFLOWS / "recover-release.yml").read_text(encoding="utf-8")
        self.release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")

    def test_workflow_keeps_every_limit(self):
        self.assertEqual([], scope_violations(self.recovery) + execution_violations(self.recovery, self.release))

    def test_each_planted_limit_violation_is_reported(self):
        changes = (
            ("  workflow_dispatch:", "  push:\n  workflow_dispatch:", "manual dispatch with required string tag and run ID"),
            ("type: string", "type: number", "manual dispatch with required string tag and run ID"),
            ("actions: read", "id-token: write", "only the publish job receives the three required permissions"),
            ("actions: read", "actions: read\n      issues : write", "only the publish job receives the three required permissions"),
            ("refs/heads/main", "refs/heads/feature", "one job guarded to main"),
            ("jobs:\n", "jobs:\n  extra:\n    runs-on: ubuntu-24.04\n", "one job guarded to main"),
            ("timeout-minutes: 15", "timeout-minutes: 0", "bounded job duration"),
            ("group: recover-release-${{ github.ref }}-${{ inputs.tag }}", "group: recover-release", "one recovery at a time per tag and shared publication group for the tag"),
            ("group: recover-release-${{ github.ref }}-${{ inputs.tag }}", "group: recover-release-${{ inputs.tag }}", "one recovery at a time per tag and shared publication group for the tag"),
            ("  queue: max\n", "", "one recovery at a time per tag and shared publication group for the tag"),
            ("  queue: max\n", "  queue: single\n", "one recovery at a time per tag and shared publication group for the tag"),
            ("group: publish-refs/tags/", "group: another-publication-", "one recovery at a time per tag and shared publication group for the tag"),
            ("\n          token: ${{ github.token }}", "\n          token: ${{ github.actor }}", "publisher receives the built-in token"),
            ("token: ${{ github.token }}", "token: ${{ secrets.RELEASE_TOKEN }}", "only the built-in token"),
            ("actions/download-artifact@", "actions/attest@", "only the expected recovery actions and scripts"),
            ("actions/download-artifact@", "jellysin/release-helper/actions/package@", "only the expected recovery actions and scripts"),
            ('"$RELEASE_TAG" =~', '"${{ inputs.tag }}" =~', "no expressions in shell scripts"),
            ('"$RELEASE_RUN_ID" =~', '"${{ inputs.run-id }}" =~', "no expressions in shell scripts"),
            ("verified-tag-recovery: true", "verified-tag-recovery: false", "verified tag recovery enabled"),
        )
        for old, new, expected in changes:
            with self.subTest(expected=expected, planted=new):
                self.assertIn(old, self.recovery)
                planted = self.recovery.replace(old, new, 1)
                self.assertIn(expected, scope_violations(planted) + execution_violations(planted, self.release))

        for action, mutable in (("actions/checkout", "main"), (DOWNLOAD, "v8")):
            with self.subTest(unpinned=action):
                current = re.search(rf"{re.escape(action)}@[0-9a-f]{{40}}", self.recovery)
                self.assertIsNotNone(current, action)
                planted = self.recovery.replace(current[0], f"{action}@{mutable}", 1)
                self.assertIn("every remote action pinned to a full commit SHA", execution_violations(planted, self.release))

        pinned = re.search(rf"{re.escape(PUBLISH)}@([0-9a-f]{{40}})", self.release)[1]
        planted = self.recovery.replace(pinned, ("0" if pinned[0] != "0" else "1") + pinned[1:], 1)
        self.assertIn("same pinned publisher as release", execution_violations(planted, self.release))

    def test_verify_and_publish_are_ordered_in_the_same_job(self):
        for text, verifier in ((self.release, "./" + VERIFY), (self.recovery, RECOVERY_VERIFY)):
            with self.subTest(verifier=verifier):
                self.assertTrue(verify_before_publish(text, verifier))
                step = f"      - uses: {verifier}"
                self.assertIn(step, text)
                skipped = text.replace(step, f"{step}\n        if: false", 1)
                separated = text.replace(
                    "      - name: Verify bytes", "  other:\n    steps:\n      - name: Verify bytes", 1,
                )
                verify = text.index(step)
                publish = text.index("      - name: Verify bytes", verify)
                reversed_steps = text[:verify] + text[publish:] + text[verify:publish]
                self.assertFalse(verify_before_publish(skipped, verifier))
                self.assertFalse(verify_before_publish(separated, verifier))
                self.assertFalse(verify_before_publish(reversed_steps, verifier))
                self.assertFalse(verify_before_publish(text.replace(step, "      - uses: ./wrong-verifier"), verifier))
                self.assertFalse(verify_before_publish(text + "\n  duplicate:\n    steps:\n" + text[publish:], verifier))

    def test_unrecognized_job_layout_is_reported(self):
        publish = "      - name: Verify bytes, resume missing draft uploads and publish\n"
        changes = (
            ("publisher key with space before colon", publish + "        if : always()\n"),
            ("publisher quoted key", publish + '        "if": always()\n'),
            ("flow-style step", "      - {name: Extra, run: echo extra}\n" + publish),
        )
        self.assertIn(publish, self.recovery)
        for label, replacement in changes:
            with self.subTest(label):
                planted = self.recovery.replace(publish, replacement, 1)
                wrong = scope_violations(planted) + execution_violations(planted, self.release)
                self.assertTrue(any("unsupported jobs layout" in issue for issue in wrong), wrong)

    def test_blank_line_inside_run_keeps_following_expression_in_the_script(self):
        anchor = "          for directory in dist signatures; do"
        expression = "echo '${{ inputs.tag }}'"
        self.assertIn(anchor, self.recovery)
        planted = self.recovery.replace(anchor, f"          echo before\n\n          {expression}\n{anchor}", 1)
        stage = next(step for step in job_steps(planted)[0] if step_value(step, "name") == STAGE)
        with self.subTest("unindented blank line before expression"):
            self.assertIn(f"echo before\n\n{expression}", script_body(stage))
            self.assertIn("no expressions in shell scripts", execution_violations(planted, self.release))

    def test_run_verification_must_follow_tag_checkout_and_precede_download(self):
        start = self.recovery.index(f"      - name: {CHECK_RUN}\n")
        download = self.recovery.index(f"      - uses: {DOWNLOAD}@")
        after = self.recovery.index(f"      - name: {STAGE}\n")
        checkout = self.recovery.index(f"      - name: {TAG_CHECKOUT}\n")
        check = self.recovery[start:download]
        removed = self.recovery[:start] + self.recovery[download:]
        for label, planted in (
            ("removed", removed),
            ("after download", self.recovery[:start] + self.recovery[download:after] + check + self.recovery[after:]),
            ("before tag checkout", removed[:checkout] + check + removed[checkout:]),
        ):
            with self.subTest(label):
                self.assertIn(
                    "failed release run verification between tag checkout and artifact download",
                    execution_violations(planted, self.release),
                )

    def test_validation_script_rejects_malformed_values(self):
        first = job_steps(self.recovery)[0][0]
        self.assertEqual(VALIDATE, step_value(first, "name"))
        with tempfile.TemporaryDirectory() as directory:
            for tag, run_id, ref, expected in (
                ("v0.6.0", "50116254697", "refs/heads/main", 0), ("main", "123", "refs/heads/main", 1),
                ("v00.6.0", "123", "refs/heads/main", 1), ("v0.6.0-rc.1", "123", "refs/heads/main", 1),
                ("v0.6.0\n", "123", "refs/heads/main", 1), ("v0.6.0", "12 3", "refs/heads/main", 1),
                ("v0.6.0", "", "refs/heads/main", 1), ("v0.6.0", "123", "refs/heads/Main", 1),
                ("v0.6.0", "123", "refs/heads/main-copy", 1), ("v0.6.0", "123", "", 1),
            ):
                with self.subTest(tag=tag, run_id=run_id, ref=ref):
                    result = bash(script_body(first), directory, RELEASE_TAG=tag, RELEASE_RUN_ID=run_id, DISPATCH_REF=ref)
                    self.assertEqual(expected, result.returncode, result.stderr)


class ReleaseRunTests(unittest.TestCase):
    TAG = "v0.6.0"
    RUN_ID = "50116254697"
    COMMIT = "a" * 40
    REPO = "jellysin/plugin-lastfm"

    def setUp(self):
        workflow = (WORKFLOWS / "recover-release.yml").read_text(encoding="utf-8")
        self.assertEqual([], job_layout_violations(workflow))
        checks = [step for step in job_steps(workflow)[0] if step_value(step, "name") == CHECK_RUN]
        self.assertEqual(1, len(checks))
        self.script = script_body(checks[0])
        self.assertTrue(self.script)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        (self.root / "bash").symlink_to(shutil.which("bash"))
        (self.root / "python3").symlink_to(sys.executable)
        self.stub("gh", f'''
            [[ $# -eq 4 && $1 == api && $2 == repos/{self.REPO}/actions/runs/{self.RUN_ID} &&
               $3 == --header && $4 == 'X-GitHub-Api-Version: 2026-03-10' ]] || exit 98
            printf '%s' "$FIXTURE_RESPONSE"
            exit "$FIXTURE_STATUS"
        ''')
        self.stub("git", f'''
            [[ $# -eq 4 && $1 == rev-parse && $2 == --verify && $3 == --end-of-options &&
               $4 == 'refs/tags/{self.TAG}^{{commit}}' ]] || exit 98
            printf '%s\\n' '{self.COMMIT}'
        ''')
        self.run_metadata = {
            "path": ".github/workflows/release.yml",
            "event": "workflow_dispatch",
            "head_branch": self.TAG,
            "head_sha": self.COMMIT,
            "status": "completed",
            "conclusion": "failure",
            "repository": {"full_name": self.REPO},
            "head_repository": {"full_name": self.REPO},
        }

    def stub(self, command, body):
        path = self.root / command
        path.write_text("#!/bin/bash -p\n" + dedent(body), encoding="utf-8")
        path.chmod(0o700)

    def verify_run(self, response, status=0):
        return bash(
            self.script, self.root, PATH=str(self.root), RELEASE_TAG=self.TAG, RELEASE_RUN_ID=self.RUN_ID,
            GITHUB_REPOSITORY=self.REPO, FIXTURE_RESPONSE=response, FIXTURE_STATUS=str(status),
        )

    def test_failed_release_run_at_the_tag_is_accepted(self):
        result = self.verify_run(json.dumps(self.run_metadata))
        self.assertEqual(0, result.returncode, result.stderr)

    def test_run_validation_imports_json_from_the_standard_library(self):
        (self.root / "json.py").write_text('raise RuntimeError("imported local json.py")\n', encoding="utf-8")
        result = self.verify_run(json.dumps(self.run_metadata))
        self.assertEqual(0, result.returncode, result.stderr)

    def test_each_wrong_run_field_is_reported(self):
        changes = (
            ("path", ".github/workflows/recover-release.yml"),
            ("event", "push"),
            ("head_branch", "main"),
            ("head_sha", "b" * 40),
            ("status", "in_progress"),
            ("conclusion", "cancelled"),
            ("repository.full_name", "other/plugin-lastfm"),
            ("head_repository.full_name", "other/plugin-lastfm"),
        )
        for field, value in changes:
            with self.subTest(field=field):
                key, _, nested = field.partition(".")
                run = {**self.run_metadata, key: {nested: value} if nested else value}
                result = self.verify_run(json.dumps(run))
                self.assertNotEqual(0, result.returncode)
                self.assertIn(f"Release run field differs: {field}\n", result.stderr)

    def test_multiple_mismatches_are_all_reported(self):
        run = {**self.run_metadata, "status": "in_progress", "conclusion": None}
        result = self.verify_run(json.dumps(run))
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(
            ["Release run field differs: status", "Release run field differs: conclusion"],
            result.stderr.splitlines(),
        )

    def test_unusable_api_responses_are_refused(self):
        for label, response, status, message in (
            ("failed", json.dumps(self.run_metadata), 1, "Could not read the release workflow run."),
            ("empty", "", 0, "Release workflow run response is empty or invalid."),
            ("malformed", "{", 0, "Release workflow run response is empty or invalid."),
            ("non-object", "null", 0, "Release workflow run response is empty or invalid."),
        ):
            with self.subTest(label):
                result = self.verify_run(response, status)
                self.assertNotEqual(0, result.returncode)
                self.assertIn(message, result.stderr)

    def test_unresolvable_tag_is_refused(self):
        self.stub("git", "exit 1\n")
        result = self.verify_run(json.dumps(self.run_metadata))
        self.assertNotEqual(0, result.returncode)
        self.assertIn("Could not resolve the release tag to a commit.", result.stderr)


class CopyVerifiedBundlesTests(unittest.TestCase):
    def setUp(self):
        text = ACTION.read_text(encoding="utf-8")
        before, step, copy = text.partition(f"    - name: {COPY}\n")
        self.assertTrue(step, "verify-signed must copy the verified bundles into dist")
        self.assertIn("cosign verify-blob --bundle", before)
        self.assertIn("gh attestation verify", before)
        match = re.match(r"      if: success\(\)\n      shell: bash\n      run: \|\n((?: {8}.*\n)+)", copy)
        self.assertIsNotNone(match, "the copy step must run only after successful verification")
        self.script = dedent(match[1])
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.dist = self.root / "dist"
        self.signatures = self.root / "signatures"
        self.dist.mkdir()
        self.signatures.mkdir()
        self.assets = ("checksums.txt", "plugin.zip")
        for asset in self.assets:
            (self.dist / asset).write_bytes(b"artifact")
            (self.signatures / f"{asset}.sigstore.json").write_bytes(asset.encode())

    def test_bundles_land_next_to_the_assets(self):
        result = bash(self.script, self.root)
        self.assertEqual(0, result.returncode, result.stderr)
        for asset in self.assets:
            self.assertEqual(asset.encode(), (self.dist / f"{asset}.sigstore.json").read_bytes())
            self.assertEqual(b"artifact", (self.dist / asset).read_bytes())

    def test_existing_destination_is_never_overwritten(self):
        existing = self.dist / "checksums.txt.sigstore.json"
        existing.write_bytes(b"existing")
        result = bash(self.script, self.root)
        self.assertNotEqual(0, result.returncode)
        self.assertEqual(b"existing", existing.read_bytes())

    def test_missing_bundle_fails_before_copying(self):
        missing = "plugin.zip.sigstore.json"
        (self.signatures / missing).unlink()
        result = bash(self.script, self.root)
        self.assertNotEqual(0, result.returncode)
        self.assertIn(missing, result.stderr)
        self.assertEqual([], list(self.dist.glob("*.sigstore.json")))


if __name__ == "__main__":
    unittest.main()
