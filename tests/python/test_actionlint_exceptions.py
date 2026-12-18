"""Every ignored actionlint message is a declared exception that ends on a stated date."""

import re
import unittest
from datetime import date
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[2] / ".github" / "actionlint.yaml"
DECLARATION = re.compile(r"^# exception: category [A-D], expires (\d{4}-\d{2}-\d{2})\b", re.MULTILINE)


def exception_violations(text: str, today: date) -> list[str]:
    """Name each problem: ignores without one declaration, or a declaration past its date."""
    ignores = len(re.findall(r"^\s+ignore:\s*$", text, re.MULTILINE))
    expiries = [date.fromisoformat(found) for found in DECLARATION.findall(text)]
    violations = [] if ignores == len(expiries) else [f"{ignores} ignore lists, {len(expiries)} exception declarations"]
    return violations + [f"exception expired on {expiry.isoformat()}" for expiry in expiries if expiry < today]


class ActionlintExceptionTests(unittest.TestCase):
    def test_config_declares_live_exceptions(self):
        self.assertEqual(exception_violations(CONFIG.read_text(encoding="utf-8"), date.today()), [])

    def test_undeclared_ignore_is_rejected(self):
        text = "paths:\n  a.yml:\n    ignore:\n      - 'x'\n"
        self.assertEqual(exception_violations(text, date(2026, 12, 18)), ["1 ignore lists, 0 exception declarations"])

    def test_expired_declaration_is_rejected(self):
        text = "# exception: category B, expires 2026-12-21\npaths:\n  a.yml:\n    ignore:\n      - 'x'\n"
        self.assertEqual(exception_violations(text, date(2026, 12, 21)), [])
        self.assertEqual(exception_violations(text, date(2026, 12, 22)), ["exception expired on 2026-12-21"])


if __name__ == "__main__":
    unittest.main()
