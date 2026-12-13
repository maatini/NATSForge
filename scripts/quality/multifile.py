"""Offline multi-file calibration, separate from the frozen paired comparison.

Only assess trusted local text snapshots. No checkout or caller-supplied path
is passed to the probe. Run with ``python -m scripts.quality.multifile``.
"""

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from scripts.quality.checks import Unchecked, _run

MULTIFILE_VERSION = 2

_EXISTING = "tests/test_existing.py"


@dataclass(frozen=True)
class Scenario:
    id: str
    ticket: str
    baseline: dict[str, str]
    reference: dict[str, str]
    incomplete: dict[str, str]
    acceptance_tests: str

    @property
    def protected(self) -> tuple[str, ...]:
        return (
            ("existing_test.go", "go.mod")
            if "go.mod" in self.baseline
            else (_EXISTING,)
        )

    @property
    def controls(self) -> tuple[dict, dict]:
        # Second defect: the full service change but the old consuming client.
        client = "client.go" if "go.mod" in self.baseline else "client.py"
        stale = self.reference | {client: self.baseline[client]}
        if stale == self.incomplete:
            # API-only control already omits the client: weaken keyword-only semantics.
            stale = self.reference | {
                "solution.py": self.reference["solution.py"].replace(", *, ", ", ")
            }
        return self.incomplete, stale


def _go_status(files: dict, tests: str) -> int:
    go = shutil.which("go")
    if not go:
        raise Unchecked("Go unavailable")
    with tempfile.TemporaryDirectory(prefix="factory-mf-") as tmp:
        root = Path(tmp)
        for path in ("go.mod", "solution.go", "client.go", "existing_test.go"):
            (root / path).write_text(files[path], encoding="utf-8")
        (root / "acceptance_test.go").write_text(tests, encoding="utf-8")
        try:
            run = subprocess.run(
                [go, "test", "-json", "-count=1", "."],
                cwd=root,
                capture_output=True,
                env={
                    **os.environ,
                    "GOWORK": "off",
                    "GOFLAGS": "",
                    "GOPROXY": "off",
                    "GOTOOLCHAIN": "local",
                },
                timeout=60,
            )
            events = [json.loads(row) for row in run.stdout.splitlines()]
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise Unchecked("Go probe did not complete") from exc
        results = {
            e["Test"]: e["Action"]
            for e in events
            if "Test" in e and e["Action"] in ("pass", "fail")
        }
        if set(results) != {"TestExisting", "TestAcceptance"}:
            raise Unchecked("missing Go test verdicts")
        if run.returncode and "fail" not in results.values():
            raise Unchecked("inconsistent Go test verdicts")
        return run.returncode


def assess_scenario(case: Scenario, files: dict[str, str]) -> tuple[str, ...]:
    """Keep the old suite and run it alongside withheld integration checks."""
    if files.keys() != case.baseline.keys() or any(
        files[p] != case.baseline[p] for p in case.protected
    ):
        return ("Preserve existing tests and the project file set.",)
    if "go.mod" in case.baseline:
        return (case.ticket,) if _go_status(files, case.acceptance_tests) else ()
    status = _run(
        files["solution.py"],
        client=files["client.py"],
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
        "shipping-mf2",
        "Add optional keyword-only shipping to total and pass it from invoice. "
        "Default to zero, including empty orders. Preserve tests and file set.",
        initial,
        shipping,
        initial | {"solution.py": shipping["solution.py"]},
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
        "discount-mf2",
        "Add optional keyword-only discount to total and invoice orders. Deduct from goods "
        "only, never below zero. Keep shipping, previous callers, tests and file set intact.",
        shipping.copy(),
        discounted,
        discounted
        | {
            "solution.py": """def total(prices, *, shipping=0, discount=0):
    return max(0, sum(prices) + shipping - discount)
"""
        },
        api.acceptance_tests
        + """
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
        "solution.py": initial["solution.py"]
        + """    if 'done' not in {r[1] for r in db.execute('PRAGMA table_info(jobs)')}:
        db.execute('ALTER TABLE jobs ADD COLUMN done INTEGER NOT NULL DEFAULT 0')
""",
        "client.py": initial["client.py"]
        + """def pending(db):
    return [row[0] for row in db.execute('SELECT title FROM jobs WHERE done=0 ORDER BY id')]
""",
    }
    return Scenario(
        "jobs-mf2",
        "Make migrate idempotently add jobs.done INTEGER NOT NULL DEFAULT 0 on new and old "
        "SQLite databases. Preserve rows, IDs and titles(). Add client.pending(db) returning "
        "open titles in ID order. Keep tests and file set intact.",
        initial,
        migrated,
        migrated
        | {
            "solution.py": initial["solution.py"].replace(
                "title TEXT", "title TEXT, done INTEGER NOT NULL DEFAULT 0"
            )
        },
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


def _python(name, ticket, service, client, legacy, updated, consumer, defect, checks):
    existing = f"""import unittest, sqlite3, solution, client
class Existing(unittest.TestCase):
    def test_existing(self):
        {legacy}
"""
    base = {_EXISTING: existing, "solution.py": service, "client.py": client}
    ref = base | {"solution.py": updated, "client.py": consumer}
    return Scenario(
        f"{name}-mf2",
        ticket,
        base,
        ref,
        ref | {"solution.py": defect},
        "class Acceptance(unittest.TestCase):\n    def test_result(self):\n        "
        + checks
        + "\n",
    )


def _apis():
    return (
        _python(
            "separator",
            "Keep join(words); accept keyword-only sep, including empty. Pass from render.",
            "def join(words): return ' '.join(words)",
            "from solution import join\ndef render(row): return join(row['words'])",
            "self.assertEqual(client.render({'words':['x','y']}),'x y')",
            "def join(words, *, sep=' '): return sep.join(words)",
            "from solution import join\ndef render(row): return join(row['words'], sep=row.get('sep',' '))",
            "def join(words, *, sep=' '): return (sep or ' ').join(words)",
            """self.assertEqual(client.render({'words':['x','y'],'sep':'.'}),'x.y')
        self.assertEqual(solution.join(['x','y'],sep=''),'xy')
        with self.assertRaises(TypeError): solution.join([], ':')""",
        ),
        _python(
            "limit",
            "Keep first(rows) returning one row; add keyword-only limit, honor zero and wire through page.",
            "def first(rows): return rows[:1]",
            "from solution import first\ndef page(req): return first(req['rows'])",
            "self.assertEqual(client.page({'rows':[5,6]}),[5])",
            "def first(rows, *, limit=1): return rows[:limit]",
            "from solution import first\ndef page(req): return first(req['rows'], limit=req.get('limit',1))",
            "def first(rows, *, limit=1): return rows[:limit or 1]",
            """self.assertEqual(client.page({'rows':[2,4,6],'limit':2}),[2,4])
        self.assertEqual(solution.first([5],limit=0),[])
        with self.assertRaises(TypeError): solution.first([1],2)""",
        ),
    )


def _upgrade(name, column, default, expression, prior, expected, changed):
    initial = "def migrate(db):\n    db.execute('CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY, label TEXT)')\n"
    old = "def labels(db): return db.execute('SELECT label FROM items ORDER BY id').fetchall()\n"
    alter = f"""    if '{column}' not in [r[1] for r in db.execute('PRAGMA table_info(items)')]:
        db.execute("ALTER TABLE items ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
"""
    return _python(
        name,
        f"Idempotently extend items with {column} TEXT NOT NULL DEFAULT {default!r}, backfill existing rows with {expression} once. Add details(db) returning id and {column} in id order.",
        initial,
        old,
        """db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        solution.migrate(db)
        db.execute("INSERT INTO items(label) VALUES ('old')")
        self.assertEqual(client.labels(db),[('old',)])""",
        initial
        + alter
        + f'        db.execute("UPDATE items SET {column} = {expression}")\n',
        old
        + f"def details(db): return db.execute('SELECT id,{column} FROM items ORDER BY id').fetchall()\n",
        initial + alter,
        f"""db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE items(id INTEGER PRIMARY KEY, label TEXT)')
        db.execute('INSERT INTO items VALUES (9,?)',({prior!r},))
        solution.migrate(db)
        self.assertEqual(db.execute('SELECT {column} FROM items').fetchall(),[({expected!r},)])
        db.execute('UPDATE items SET {column}=?',({changed!r},))
        solution.migrate(db)
        db.execute("INSERT INTO items(id,label) VALUES (2,'new')")
        self.assertEqual(client.details(db),[(2,{default!r}),(9,{changed!r})])
        self.assertEqual(client.labels(db),[('new',),({prior!r},)])
        with self.assertRaises(sqlite3.IntegrityError): db.execute('INSERT INTO items({column}) VALUES (NULL)')""",
    )


def _views():
    return (
        _python(
            "stock",
            "Expose available (stock > 0) in product JSON data. Render In stock or Sold out when stock provided; retain legacy title-only cards.",
            "def product(item): return {'name':item['name']}",
            "from solution import product\ndef card(item): return product(item)['name']",
            "self.assertEqual(client.card({'name':'Cat'}),'Cat')",
            "def product(item): return {'name':item['name'], 'available':item.get('stock',0)>0}",
            """from solution import product
def card(item):
    p = product(item)
    if 'stock' not in item: return p['name']
    return p['name'] + (': In stock' if p['available'] else ': Sold out')""",
            "def product(item): return {'name':item['name'], 'available':bool(item.get('stock'))}",
            """self.assertIs(solution.product({'name':'A','stock':-1})['available'],False)
        self.assertEqual(client.card({'name':'A','stock':0}),'A: Sold out')
        self.assertEqual(client.card({'name':'B','stock':1}),'B: In stock')""",
        ),
        _python(
            "progress",
            "Expose integer percent rounded down from done/total, zero if total zero. Render a progress element when total supplied; retain plain title otherwise.",
            "def job(row): return {'title':row['title']}",
            "from solution import job\ndef view(row): return job(row)['title']",
            "self.assertEqual(client.view({'title':'A'}),'A')",
            "def job(row): return dict(title=row['title'],percent=100*row['done']//row['total'] if row.get('total') else 0)",
            """from solution import job
def view(row):
    data = job(row)
    if 'total' not in row: return data['title']
    return '<progress max="100" value="%d"></progress>' % data['percent']""",
            "def job(row): return dict(title=row['title'],percent=round(100*row['done']/row['total']) if row.get('total') else 0)",
            """self.assertEqual(solution.job(dict(title='A',done=2,total=3))['percent'],66)
        self.assertEqual(client.view(dict(title='A',done=1,total=2)),'<progress max="100" value="50"></progress>')
        self.assertEqual(client.view(dict(title='A',done=1,total=0)),'<progress max="100" value="0"></progress>')""",
        ),
    )


def _recoveries():
    return (
        _python(
            "retry",
            "Add fetch(action, attempts=1) and load(action, attempts=1). Retry TimeoutError only up to attempts, then propagate.",
            "def fetch(action): return action()",
            "from solution import fetch\ndef load(action): return fetch(action)",
            "self.assertEqual(client.load(lambda: 0),0)",
            """def fetch(action, attempts=1):
    for _ in range(attempts-1):
        try: return action()
        except TimeoutError: pass
    return action()""",
            "from solution import fetch\ndef load(action,attempts=1): return fetch(action,attempts)",
            """def fetch(action, attempts=1):
    for _ in range(attempts-1):
        try: return action()
        except OSError: pass
    return action()""",
            """from unittest.mock import Mock
        self.assertEqual(client.load(Mock(side_effect=[TimeoutError(),7]),2),7)
        f = Mock(side_effect=[OSError(),7])
        with self.assertRaises(OSError): solution.fetch(f,2)
        f = Mock(side_effect=TimeoutError())
        with self.assertRaises(TimeoutError): client.load(f,2)
        self.assertEqual(f.call_count,2)""",
        ),
        _python(
            "resume",
            "Add optional mutable completed set to send and deliver. Record after success only; restart skips completed IDs.",
            "def send(ids,fn):\n    for item in ids: fn(item)",
            "from solution import send\ndef deliver(ids,fn): send(ids,fn)",
            "log=[]; client.deliver([1],log.append); self.assertEqual(log,[1])",
            """def send(ids,fn,completed=None):
    if completed is None: completed=set()
    for i in ids:
        if i not in completed:
            fn(i)
            completed.add(i)""",
            "from solution import send\ndef deliver(ids,fn,completed=None): send(ids,fn,completed)",
            """def send(ids,fn,completed=None):
    if completed is None: completed=set()
    for i in ids:
        if i not in completed:
            completed.add(i)
            fn(i)""",
            """from unittest.mock import Mock
        done=set()
        with self.assertRaises(OSError): client.deliver([2,4,6],Mock(side_effect=[None,OSError()]),done)
        self.assertEqual(done,{2})
        log=[]
        client.deliver([2,4,6],log.append,done)
        self.assertEqual((log,done),([4,6],{2,4,6}))""",
        ),
    )


def _next(base, name, ticket, code, client, defect, checks):
    initial = base.reference.copy()
    initial[_EXISTING] += "\n" + base.acceptance_tests
    ref = initial | {"solution.py": code, "client.py": client}
    return Scenario(
        name + "-mf2",
        ticket,
        initial,
        ref,
        ref | {"solution.py": defect},
        "class FollowUp(unittest.TestCase):\n    def test_follow_up(self):\n        "
        + checks
        + "\n",
    )


def _go(name, fn, argument, default, operation, defect, check, old, ticket):
    base = {
        "go.mod": "module example.com/calibration\n\ngo 1.20\n",
        "solution.go": f"package calc\nfunc Value(n int) int {{ return {old} }}\n",
        "client.go": "package calc\nfunc Display(n int) int { return Value(n) }\n",
        "existing_test.go": 'package calc\nimport "testing"\nfunc TestExisting(t *testing.T) { if Display(2)!=4 { t.Fatal("legacy") } }\n',
    }
    service = (
        base["solution.go"] + f"func {fn}(n, {argument} int) int {{ {operation} }}\n"
    )
    ref = base | {
        "solution.go": service,
        "client.go": f"package calc\nfunc Display(n int) int {{ return {fn}(n,{default}) }}\n",
    }
    return Scenario(
        name + "-mf2",
        ticket,
        base,
        ref,
        ref | {"solution.go": service.replace(operation, defect)},
        f'package calc\nimport "testing"\nfunc TestAcceptance(t *testing.T) {{ if {check} {{ t.Fatal("contract") }} }}\n',
    )


_api, _follow_up = _pricing()
_join, _limit = _apis()
SCENARIOS = (
    _api,
    _migration(),
    _follow_up,
    _join,
    _limit,
    _upgrade("slug", "slug", "", "lower(trim(label))", "  OLD  ", "old", "edited"),
    _upgrade("code", "code", "new", "'id-' || id", "Name", "id-9", "custom"),
    *_views(),
    _go(
        "cap",
        "Capped",
        "cap",
        10,
        "if Value(n)>cap { return cap }; return Value(n)",
        "if n>cap { return cap }; return Value(n)",
        "Capped(4,6)!=6 || Display(9)!=10 || Value(9)!=18",
        "2*n",
        "Keep Value; add Capped(n,cap) limiting doubled value, use cap 10 for Display.",
    ),
    _go(
        "floor",
        "AtLeast",
        "floor",
        0,
        "if Value(n)<floor { return floor }; return Value(n)",
        "if Value(n)<0 { return 0 }; return Value(n)",
        "AtLeast(1,5)!=5 || Display(-3)!=0 || Value(-3)!=-1",
        "n+2",
        "Keep Value; add AtLeast(n,floor) clamping Value to minimum floor, use floor zero for Display.",
    ),
    *_recoveries(),
    _next(
        _join,
        "prefix",
        "Add optional prefix to join and render; do not prefix empty input. Preserve custom separators.",
        "def join(words, *, sep=' ', prefix=''): return prefix+sep.join(words) if words else ''",
        "from solution import join\ndef render(row): return join(row['words'],sep=row.get('sep',' '),prefix=row.get('prefix',''))",
        "def join(words, *, sep=' ', prefix=''): return prefix+sep.join(words)",
        """self.assertEqual(solution.join([],prefix='!'),'')
        self.assertEqual(client.render(dict(words=['a','b'],sep='-',prefix='#')),'#a-b')""",
    ),
    _next(
        _limit,
        "offset",
        "Add optional offset to first and page; clamp negatives to zero and keep limit semantics.",
        "def first(rows, *, limit=1, offset=0):\n    i=max(offset,0)\n    return rows[i:i+limit]",
        "from solution import first\ndef page(req): return first(req['rows'],limit=req.get('limit',1),offset=req.get('offset',0))",
        "def first(rows, *, limit=1, offset=0): return rows[offset:offset+limit]",
        """self.assertEqual(solution.first([4,6],offset=-1),[4])
        self.assertEqual(client.page(dict(rows=[1,2,3],limit=2,offset=1)),[2,3])""",
    ),
)


if __name__ == "__main__":
    unchecked = 0
    for case in SCENARIOS:
        try:
            if assess_scenario(case, case.reference) or any(
                assess_scenario(case, c) != (case.ticket,) for c in case.controls
            ):
                raise SystemExit(f"{case.id}: unexpected control result")
            print(f"{case.id}: accepted reference, rejected two controls")
        except Unchecked as exc:
            print(f"{case.id}: unchecked ({exc})")
            unchecked += 1
    raise SystemExit(int(bool(unchecked)))
