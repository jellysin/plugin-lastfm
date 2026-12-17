"""Recovery publishes the original signed bytes through a manual, main-only workflow."""

import os
import re
import subprocess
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
STAGE = "Stage the downloaded artifacts for verification"
COPY = "Copy verified signature bundles into dist"


def job_steps(text):
    """Keep ordered steps grouped by job, using the repository's workflow indentation."""
    jobs = "\n".join(block(text.splitlines(), "jobs:")) + "\n"
    return [re.split(r"(?m)^      - ", job)[1:] for job in re.split(r"(?m)^  [\w-]+:\n", jobs)[1:]]


def step_value(step, key):
    match = re.search(rf"(?m)^(?:        )?{key}:[ ]*(.*)$", step)
    return match[1] if match else ""


def script_body(step):
    match = re.search(r"(?m)^(?:        )?run:[ ]*(.*)\n((?: {10}.*\n)*)", step)
    if not match:
        return ""
    return dedent(match[2]) if match[1].startswith(("|", ">")) else match[1]


def verify_before_publish(text, verifier):
    uses = [(job, index, step) for job, steps in enumerate(job_steps(text)) for index, step in enumerate(steps)]
    verifiers = [(job, index, step) for job, index, step in uses if step_value(step, "uses") == verifier]
    publishers = [(job, index, step) for job, index, step in uses if step_value(step, "uses").startswith(PUBLISH + "@")]
    if len(verifiers) != 1 or len(publishers) != 1:
        return False
    (verify_job, verify_index, verify), (publish_job, publish_index, publish) = verifiers[0], publishers[0]
    return verify_job == publish_job and verify_index < publish_index and all(
        not re.search(r"(?m)^        (?:if|continue-on-error):", step) for step in (verify, publish)
    )


def scope_violations(text):
    lines = text.splitlines()
    trigger = [line for line in block(lines, "on:") if len(line) - len(line.lstrip()) <= 6]
    wrong = []
    if trigger != ["  workflow_dispatch:", "    inputs:", "      tag:", "      run-id:"] or re.findall(
        r"(?m)^        (?:required|type): .+$", "\n".join(block(lines, "on:"))
    ) != ["        required: true", "        type: string"] * 2:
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
    if block(lines, "concurrency:") != ["  group: recover-release", "  cancel-in-progress: false"] or not re.search(
        r"(?m)^      group: publish-refs/tags/\$\{\{ inputs\.tag \}\}\n      cancel-in-progress: false$", text
    ):
        wrong.append("one recovery at a time and shared publication group for the tag")
    return wrong


def execution_violations(text, release):
    steps = [step for job in job_steps(text) for step in job]
    scripts = [(step_value(step, "name"), script_body(step)) for step in steps if script_body(step)]
    actions = [step_value(step, "uses") for step in steps if step_value(step, "uses")]
    wrong = []
    if re.search(r"\bsecrets\s*[.\[:]", text):
        wrong.append("only the built-in token")
    expected_actions = ["actions/checkout", "actions/checkout", "actions/download-artifact", RECOVERY_VERIFY, PUBLISH]
    if [action.split("@")[0] for action in actions] != expected_actions or [name for name, _ in scripts] != [VALIDATE, STAGE]:
        wrong.append("only checkout, artifact staging, verification and publication")
    if any("${{" in script for _, script in scripts):
        wrong.append("no expressions in shell scripts")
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
    return subprocess.run(  # noqa: S603 - fixed Bash invocation for local workflow fixtures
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
            ("group: recover-release", "group: recover-${{ inputs.tag }}", "one recovery at a time and shared publication group for the tag"),
            ("group: publish-refs/tags/", "group: another-publication-", "one recovery at a time and shared publication group for the tag"),
            ("token: ${{ github.token }}", "token: ${{ secrets.RELEASE_TOKEN }}", "only the built-in token"),
            ("actions/download-artifact@", "actions/attest@", "only checkout, artifact staging, verification and publication"),
            ("actions/download-artifact@", "jellysin/release-helper/actions/package@", "only checkout, artifact staging, verification and publication"),
            ('"$RELEASE_TAG" =~', '"${{ inputs.tag }}" =~', "no expressions in shell scripts"),
            ('"$RELEASE_RUN_ID" =~', '"${{ inputs.run-id }}" =~', "no expressions in shell scripts"),
            ("verified-tag-recovery: true", "verified-tag-recovery: false", "verified tag recovery enabled"),
        )
        for old, new, expected in changes:
            with self.subTest(expected=expected, planted=new):
                self.assertIn(old, self.recovery)
                planted = self.recovery.replace(old, new, 1)
                self.assertIn(expected, scope_violations(planted) + execution_violations(planted, self.release))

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

    def test_validation_script_rejects_malformed_values(self):
        first = job_steps(self.recovery)[0][0]
        self.assertEqual(VALIDATE, step_value(first, "name"))
        with tempfile.TemporaryDirectory() as directory:
            for tag, run_id, expected in (
                ("v0.6.0", "50116254697", 0), ("main", "123", 1), ("v00.6.0", "123", 1),
                ("v0.6.0-rc.1", "123", 1), ("v0.6.0\n", "123", 1), ("v0.6.0", "12 3", 1), ("v0.6.0", "", 1),
            ):
                with self.subTest(tag=tag, run_id=run_id):
                    result = bash(script_body(first), directory, RELEASE_TAG=tag, RELEASE_RUN_ID=run_id)
                    self.assertEqual(expected, result.returncode, result.stderr)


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
