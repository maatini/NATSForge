"""Import only pinned Lite metadata; no checkout, model or test execution."""

import hashlib
import json
from collections import Counter
from pathlib import Path
from urllib.request import urlopen

from orchestrator.acceptance import contract_for, contract_hash, unique_fields

DATASET = "princeton-nlp/SWE-bench_Lite"
REVISION = "6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2"
HARNESS = "02e7a74ffd0b707aab73d203fe87bdc7c76afc8e"
TASK_DATASET = "SWE-bench/SWE-bench_Lite"
TASK_REVISION = "b0dde1093fe417d83b7184254edf8199c1f0dff5"
TASK_SHA = "66e1439ee168b8e1c08a423f695af69dfbea7119586bee601b0694bf63d09505"
ROWS_SHA = "49b51608cad90c08edd5ca9f803f93ddd4772937ca4fb19fe4575cfc18beb9f7"
SUITE = "natsforge-lite-v1"
MANIFEST = Path(__file__).resolve().parents[2] / "benchmarks" / "lite-v1.json"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def digest(value) -> str:
    return sha(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    )


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)


def write(path: Path, data) -> None:
    with path.open("x", encoding="utf-8") as fp:
        json.dump(data, fp, indent=2, sort_keys=True, allow_nan=False)
        fp.write("\n")


def checked(rows: list, expected=ROWS_SHA) -> list:
    if not isinstance(rows, list) or len(rows) != 300:
        raise ValueError("incomplete dataset")
    rows = sorted(rows, key=lambda x: x["instance_id"])
    if digest(rows) != expected:
        raise ValueError("dataset digest mismatch")
    return rows


def download(dataset=DATASET, revision=REVISION, expected=ROWS_SHA) -> list:
    rows = []
    name = dataset.replace("/", "%2F")
    for start in range(0, 300, 100):
        url = (
            f"https://datasets-server.huggingface.co/rows?dataset={name}"
            f"&config=default&split=test&offset={start}&length=100"
        )
        with urlopen(url, timeout=30) as response:
            if response.headers.get("x-revision") != revision:
                raise ValueError("dataset revision changed; use archived input")
            page = json.loads(
                response.read(10_000_000), object_pairs_hook=unique_fields
            )
        for entry in page["rows"]:
            if entry["truncated_cells"] or entry["row_idx"] != len(rows):
                raise ValueError("truncated or out-of-order dataset")
            rows.append(entry["row"])
    return checked(rows, expected)


def tests(row: dict) -> tuple[list, list]:
    fail, keep = (json.loads(row[name]) for name in ("FAIL_TO_PASS", "PASS_TO_PASS"))
    if not all(isinstance(group, list) and group for group in (fail, keep)):
        raise ValueError("empty test group")
    both = fail + keep
    if not all(isinstance(name, str) and name.strip() for name in both) or len(
        set(both)
    ) != len(both):
        raise ValueError("invalid or duplicate test IDs")
    return sorted(fail), sorted(keep)


def dossier(row: dict, mapping: list) -> dict:
    fail, keep = tests(row)
    problem = row["problem_statement"]
    if not mapping or not all(
        anchor and anchor in problem and text.strip() and len(text.splitlines()) == 1
        for anchor, text in mapping
    ):
        raise ValueError("ticket needs one original anchor per criterion")
    ticket = "".join(text + "\n" for _, text in mapping)
    contract = contract_for(ticket.encode(), "implement")
    return dict(
        instance_id=row["instance_id"],
        repo=row["repo"],
        base_commit=row["base_commit"],
        version=row["version"],
        language="Python",
        ticket=ticket,
        source_anchors=[anchor for anchor, _ in mapping],
        ticket_sha256=sha(ticket),
        contract_hash=contract_hash(contract),
        problem_sha256=sha(problem),
        row_sha256=digest(row),
        reference_sha256=sha(row["patch"]),
        test_patch_sha256=sha(row["test_patch"]),
        fail_count=len(fail),
        pass_count=len(keep),
        test_ids_sha256=digest([fail, keep]),
    )


def select(rows: list, tickets: dict) -> dict:
    if len({r["instance_id"] for r in rows}) != len(rows):
        raise ValueError("duplicate instance")
    ranking = sorted(rows, key=lambda r: sha(SUITE + ":" + r["instance_id"]))
    counts = Counter()
    cases, excluded = [], []
    for row in ranking:
        key = row["instance_id"]
        if counts[row["repo"]] >= 2:
            excluded.append({"instance_id": key, "reason": "repository limit"})
            continue
        if key not in tickets:
            raise ValueError(f"no reviewed mapping for {key}")
        cases.append(dossier(row, tickets[key]))
        counts[row["repo"]] += 1
        if len(cases) == 5:
            break
    if len(cases) != 5:
        raise ValueError("not enough distinct projects")
    return dict(
        suite=SUITE,
        status="draft",
        dataset=DATASET,
        revision=REVISION,
        task_dataset=TASK_DATASET,
        task_revision=TASK_REVISION,
        tasks_sha256=TASK_SHA,
        split="test",
        rows_sha256=ROWS_SHA,
        harness_commit=HARNESS,
        cases=cases,
        excluded=excluded,
    )


def load(rows: list) -> tuple[dict, dict]:
    rows = checked(rows)
    manifest = read(MANIFEST)
    tickets = {
        c["instance_id"]: list(
            zip(c["source_anchors"], c["ticket"].splitlines(), strict=True)
        )
        for c in manifest["cases"]
    }
    if digest(select(rows, tickets)) != digest(manifest):
        raise ValueError("pilot manifest differs from dataset or contract")
    return manifest, {r["instance_id"]: r for r in rows if r["instance_id"] in tickets}


def match_task(source, task):
    for key in (
        "instance_id",
        "repo",
        "base_commit",
        "version",
        "problem_statement",
        "patch",
        "test_patch",
    ):
        if source[key] != task[key]:
            raise ValueError(f"wrong task {key}")
    for key, names in zip(("FAIL_TO_PASS", "PASS_TO_PASS"), tests(source), strict=True):
        if sorted(task[key]) != names:
            raise ValueError(f"wrong task {key}")
    if not all(task[k] for k in ("image", "eval_script", "eval_type", "log_parser")):
        raise ValueError("incomplete harness data")
    return task


def inputs(rows, tasks):
    suite, selected = load(rows)
    versions = {t["instance_id"]: t for t in checked(tasks, TASK_SHA)}
    return suite, selected, {k: match_task(v, versions[k]) for k, v in selected.items()}


def prepare(root: Path, rows: list, tasks: list) -> dict:
    suite, selected, executable = inputs(rows, tasks)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    write(root / "dataset.json", checked(rows))
    write(root / "tasks.json", checked(tasks, TASK_SHA))
    write(root / "manifest.json", suite)
    for case in suite["cases"]:
        key = case["instance_id"]
        folder = root / key
        folder.mkdir()
        (folder / "ticket.md").write_bytes(case["ticket"].encode())
        write(folder / "task.json", [executable[key]])
        write(
            folder / "reference.json",
            [
                {
                    "instance_id": key,
                    "model_name_or_path": "reference",
                    "model_patch": selected[key]["patch"],
                }
            ],
        )
    return suite


def archive(root):
    suite, selected, tasks = inputs(
        read(root / "dataset.json"), read(root / "tasks.json")
    )
    if digest(read(root / "manifest.json")) != digest(suite):
        raise ValueError("archived manifest mismatch")
    for c in suite["cases"]:
        folder = root / c["instance_id"]
        if (folder / "ticket.md").read_bytes() != c["ticket"].encode() or read(
            folder / "task.json"
        ) != [tasks[c["instance_id"]]]:
            raise ValueError("archived ticket or task mismatch")
    return suite, selected, tasks


def protected_paths(test_patch):
    paths = set()
    for line in test_patch.splitlines():
        if line.startswith("diff --git "):
            _, _, before, after = line.split()
            if not before.startswith("a/") or not after.startswith("b/"):
                raise ValueError("unsupported test patch")
            paths.update((before[2:], after[2:]))
    if not paths:
        raise ValueError("missing test patch paths")
    return sorted(paths)
