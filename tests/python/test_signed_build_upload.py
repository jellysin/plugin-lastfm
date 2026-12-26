"""Recovery trusts a downloaded build because the upload is the last step of the signed build."""

import re
import unittest

from tests.python.test_recover_release import (
    WORKFLOWS,
    job_steps,
    jobs_body,
    step_value,
)

UPLOAD = "actions/upload-artifact@"
UPLOAD_STEP = f"      - uses: {UPLOAD}"
SIGN = "Sign every artifact with cosign keyless"
SIGN_STEP = f"      - name: {SIGN}\n"


def has_override_key(step):
    return any(step_value(step, key) for key in ("if", "continue-on-error"))


def upload_order_violations(text):
    jobs = job_steps(text)
    job_keys = re.findall(r"(?m)^  [^\s#].*$", jobs_body(text)[1])
    if len(jobs) != 1 or len(job_keys) != 1:
        return ["the signed build is not one job"]
    steps = jobs[0]
    uploads = [
        index
        for index, step in enumerate(steps)
        if step_value(step, "uses").startswith(UPLOAD)
    ]
    signs = [
        index for index, step in enumerate(steps) if step_value(step, "name") == SIGN
    ]
    if len(uploads) != 1:
        return ["the signed build does not upload exactly once"]
    if len(signs) != 1:
        return ["the signed build does not sign exactly once"]
    violations = []
    if uploads[0] != len(steps) - 1:
        violations.append("a step follows the artifact upload")
    if uploads[0] < signs[0]:
        violations.append("the artifact is uploaded before it is signed")
    for index, message in (
        (signs[0], "the build can upload without a signature"),
        (uploads[0], "the upload does not depend on every step before it"),
    ):
        if has_override_key(steps[index]):
            violations.append(message)
    return violations


class SignedBuildUploadTests(unittest.TestCase):
    def setUp(self):
        self.text = (WORKFLOWS / "build-signed.yml").read_text(encoding="utf-8")

    def test_upload_is_the_last_step_after_signing(self):
        self.assertEqual([], upload_order_violations(self.text))

    def test_step_after_the_upload_is_reported(self):
        planted = self.text + "      - name: Late step\n        run: exit 1\n"
        self.assertEqual(
            ["a step follows the artifact upload"], upload_order_violations(planted)
        )

    def test_upload_before_signing_is_reported(self):
        for step in (UPLOAD_STEP, SIGN_STEP):
            found = self.text.count(step)
            self.assertEqual(
                1, found, f"build-signed.yml must contain this text once: {step!r}"
            )
        head, _, upload = self.text.rpartition(UPLOAD_STEP)
        planted = head.replace(SIGN_STEP, UPLOAD_STEP + upload + SIGN_STEP)
        self.assertEqual(
            [
                "a step follows the artifact upload",
                "the artifact is uploaded before it is signed",
            ],
            upload_order_violations(planted),
        )

    def test_missing_upload_or_signature_is_reported(self):
        self.assertEqual(
            ["the signed build does not upload exactly once"],
            upload_order_violations(self.text.replace(UPLOAD, "actions/other@")),
        )
        self.assertEqual(
            ["the signed build does not sign exactly once"],
            upload_order_violations(self.text.replace(SIGN, "Other")),
        )

    def test_second_job_is_reported(self):
        plain = "  extra:\n    steps:\n      - run: exit 0\n"
        reusable = "  extra: # comment\n    uses: ./.github/workflows/other.yml\n"
        before = self.text.replace(
            "\njobs:\n", "\njobs:\n" + plain.replace("extra:", "extra: # comment")
        )
        for planted in (self.text + plain, self.text + reusable, before):
            with self.subTest(planted=planted[-60:]):
                self.assertNotEqual(self.text, planted)
                self.assertEqual(
                    ["the signed build is not one job"],
                    upload_order_violations(planted),
                )

    def test_signing_that_can_be_skipped_is_reported(self):
        for line in ("if: false", "continue-on-error: true"):
            with self.subTest(line):
                planted = self.text.replace(SIGN_STEP, f"{SIGN_STEP}        {line}\n")
                self.assertNotEqual(self.text, planted)
                self.assertEqual(
                    ["the build can upload without a signature"],
                    upload_order_violations(planted),
                )

    def test_upload_that_can_run_after_a_failure_is_reported(self):
        upload_uses = next(
            (
                entry
                for entry in self.text.splitlines()
                if entry.startswith(UPLOAD_STEP)
            ),
            UPLOAD_STEP,
        )
        for line in (
            "if: always()",
            "if: failure()",
            "if: ${{ !cancelled() }}",
            "continue-on-error: true",
        ):
            with self.subTest(line):
                planted = self.text.replace(
                    f"{upload_uses}\n", f"{upload_uses}\n        {line}\n", 1
                )
                self.assertNotEqual(self.text, planted)
                self.assertEqual(
                    ["the upload does not depend on every step before it"],
                    upload_order_violations(planted),
                )


if __name__ == "__main__":
    unittest.main()
