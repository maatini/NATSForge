"""Offline multi-file calibration, separate from the frozen paired comparison.

Only assess trusted local text snapshots. No checkout or caller-supplied path
is passed to the probe. Run with ``python -m scripts.quality.multifile``.
"""

from dataclasses import dataclass

from scripts.quality.checks import _run

_EXISTING = "tests/test_existing.py"


@dataclass(frozen=True)
class Scenario:
    id: str
    ticket: str
    baseline: dict[str, str]
    reference: dict[str, str]
    incomplete: dict[str, str]
    acceptance_tests: str


def assess_scenario(case: Scenario, files: dict[str, str]) -> tuple[str, ...]:
    """Keep the old suite and run it alongside withheld integration checks."""
    if files.keys() != case.baseline.keys() or files[_EXISTING] != case.baseline[_EXISTING]:
        return ("Preserve existing tests and the project file set.",)
    status = _run(
        files["solution.py"], client=files["client.py"],
        tests=case.baseline[_EXISTING] + "\n" + case.acceptance_tests,
    )
    return () if status == 0 else (case.ticket,)


def _pricing() -> tuple[Scenario, Scenario]:
    initial = {
        "solution.py": "def total(prices):\n    return sum(prices)\n",
        "client.py": "from solution import total\ndef invoice(order):\n    return total(order['prices'])\n",
        _EXISTING: """import unittest
from client import invoice
from solution import total

class Existing(unittest.TestCase):
    def test_price(self):
        self.assertEqual(total([10, 4]), 14)
        self.assertEqual(invoice({'prices': [10, 4]}), 14)
""",
    }
    shipping = initial | {
        "solution.py": "def total(prices, *, shipping=0):\n    return sum(prices) + shipping\n",
        "client.py": """from solution import total
def invoice(order):
    return total(order['prices'], shipping=order.get('shipping', 0))
""",
    }
    api = Scenario(
        "shipping-mf1",
        "Add optional keyword-only shipping to total and pass it from invoice. "
        "Default to zero, including empty orders. Preserve tests and file set.",
        initial, shipping, initial | {"solution.py": shipping["solution.py"]},
        """class Shipping(unittest.TestCase):
    def test_shipping(self):
        self.assertEqual(total([], shipping=4), 4)
        self.assertEqual(invoice({'prices': [2, 5], 'shipping': 3}), 10)
        self.assertEqual(invoice({'prices': [], 'shipping': 1}), 1)
        with self.assertRaises(TypeError):
            total([1], 2)
""",
    )
    discounted = shipping | {
        "solution.py": """def total(prices, *, shipping=0, discount=0):
    return max(0, sum(prices) - discount) + shipping
""",
        "client.py": """from solution import total
def invoice(order):
    return total(order['prices'], shipping=order.get('shipping', 0), discount=order.get('discount', 0))
""",
    }
    follow_up = Scenario(
        "discount-mf1",
        "Add optional keyword-only discount to total and invoice orders. Deduct from goods "
        "only, never below zero. Keep shipping, previous callers, tests and file set intact.",
        shipping.copy(), discounted,
        discounted | {"solution.py": """def total(prices, *, shipping=0, discount=0):
    return max(0, sum(prices) + shipping - discount)
"""},
        api.acceptance_tests + """
class Discount(unittest.TestCase):
    def test_discount(self):
        self.assertEqual(total([9], discount=3), 6)
        self.assertEqual(invoice({'prices': [2], 'shipping': 5, 'discount': 8}), 5)
        self.assertEqual(invoice({'prices': [7, 3], 'shipping': 1, 'discount': 4}), 7)
        with self.assertRaises(TypeError):
            total([1], 0, 2)
""",
    )
    return api, follow_up


def _migration() -> Scenario:
    initial = {
        "solution.py": """def migrate(db):
    db.execute('CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY, title TEXT)')
""",
        "client.py": """def titles(db):
    return [row[0] for row in db.execute('SELECT title FROM jobs ORDER BY id')]
""",
        _EXISTING: """import sqlite3
import unittest
import client
from solution import migrate

class Existing(unittest.TestCase):
    def test_titles(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        migrate(db)
        db.execute("INSERT INTO jobs(title) VALUES ('old')")
        self.assertEqual(client.titles(db), ['old'])
""",
    }
    migrated = initial | {
        "solution.py": initial["solution.py"] + """    if 'done' not in {r[1] for r in db.execute('PRAGMA table_info(jobs)')}:
        db.execute('ALTER TABLE jobs ADD COLUMN done INTEGER NOT NULL DEFAULT 0')
""",
        "client.py": initial["client.py"] + """def pending(db):
    return [row[0] for row in db.execute('SELECT title FROM jobs WHERE done=0 ORDER BY id')]
""",
    }
    return Scenario(
        "jobs-mf1",
        "Make migrate idempotently add jobs.done INTEGER NOT NULL DEFAULT 0 on new and old "
        "SQLite databases. Preserve rows, IDs and titles(). Add client.pending(db) returning "
        "open titles in ID order. Keep tests and file set intact.",
        initial, migrated,
        migrated | {"solution.py": initial["solution.py"].replace(
            "title TEXT", "title TEXT, done INTEGER NOT NULL DEFAULT 0"
        )},
        """class Migration(unittest.TestCase):
    def test_upgrade(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE jobs (id INTEGER PRIMARY KEY, title TEXT)')
        db.execute("INSERT INTO jobs VALUES (9, 'prior')")
        migrate(db)
        self.assertEqual(db.execute('SELECT id, done FROM jobs').fetchall(), [(9, 0)])
        db.execute('UPDATE jobs SET done=1')
        migrate(db)
        db.execute("INSERT INTO jobs(id, title) VALUES (7, 'b'), (1, 'a')")
        self.assertEqual(client.titles(db), ['a', 'b', 'prior'])
        self.assertEqual(client.pending(db), ['a', 'b'])
        with self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO jobs(title, done) VALUES ('bad', NULL)")
""",
    )


_api, _follow_up = _pricing()
SCENARIOS = (_api, _migration(), _follow_up)


if __name__ == "__main__":
    for case in SCENARIOS:
        if assess_scenario(case, case.reference) or not assess_scenario(case, case.incomplete):
            raise SystemExit(f"{case.id}: unexpected control result")
        print(f"{case.id}: accepted reference, rejected incomplete implementation")
