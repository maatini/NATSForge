"""Explicit, serial CLI batch. The operator process never executes generated code."""

import json
import math
import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from orchestrator.acceptance import unique_fields
from scripts.benchmarks.lite import digest, read, write
from scripts.live import plan
from scripts.quality.report import summarize


def container(cfg, mode, name):
    network = cfg["network"] if mode == "runner" else "none"
    return [
        "docker",
        "run",
        "--rm",
        "--pull=never",
        "--name",
        name,
        "--init",
        "-i",
        "--read-only",
        "--user=10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--network=" + network,
        "--pids-limit=256",
        "--cpus=2",
        "--memory=2g",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=512m,mode=1777",
        cfg[mode],
    ]


def preflight(cfg):
    def inspect(*args):
        # Docker inspect is read-only and carries no provider credentials.
        return json.loads(subprocess.check_output(["docker", *args], timeout=15))[0]

    net = inspect("network", "inspect", cfg["network"])
    if (
        net["Internal"] is not True
        or net["Driver"] != "bridge"
        or len(net["Containers"]) != 1
        or next(iter(net["Containers"].values()))["Name"]
        != urlsplit(cfg["gateway"]).hostname
    ):
        raise ValueError(
            "require dedicated internal bridge with only the gateway connected"
        )
    for mode in ("runner", "judge"):
        image = inspect("image", "inspect", cfg[mode])
        if (
            image["Id"] != cfg[mode]
            or (image["Config"].get("Labels") or {}).get("natsforge.live") != mode
        ):
            raise ValueError("incorrect live image")


def _invoke(cfg, mode, payload, timeout):
    name = "nf-live-" + uuid.uuid4().hex
    try:
        result = subprocess.run(
            container(cfg, mode, name),
            input=json.dumps(payload).encode(),
            capture_output=True,
            timeout=timeout,
            check=True,
        )
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)
        raise
    return json.loads(result.stdout, object_pairs_hook=unique_fields)


def one(cfg, slot, token):
    payload = plan.request(slot, cfg)
    b = slot["budget"]
    start = time.monotonic()
    answer = _invoke(
        cfg,
        "runner",
        dict(payload, gateway_token=token),
        (10 + 2 * b["repairs"]) * b["timeout"] + 120,
    )
    duration = time.monotonic() - start
    if answer["task_id"] != slot["task_id"] or token in json.dumps(
        answer, ensure_ascii=False
    ):
        raise ValueError("unexpected task or credential in output")
    usage, roles = answer["usage"], answer["roles"]
    price = plan.cost(roles, usage, payload["roles"], cfg["prices"])
    row = dict(
        slot,
        **{
            k: answer[k]
            for k in ("successful", "approved", "classified", "repairs", "files")
        },
        seconds=duration,
        cost_usd=price,
        failure=None,
    )
    judged = _invoke(cfg, "judge", [row], 180)["runs"][0]
    if any(
        judged[k] != row[k]
        for k in (
            "task_id",
            "profile",
            "case",
            "repeat",
            "input_sha256",
            "approved",
            "successful",
        )
    ):
        raise ValueError("unexpected assessment")
    return dict(
        judged,
        roles=roles,
        usage=usage,
        gate=answer["gate"],
        review=answer["review"],
        completion_id=answer["completion_id"],
        changeset_hash=answer["changeset_hash"],
        status="unchecked" if judged["failed_criteria"] is None else "complete",
    )


def _failed(slot, reason, seconds):
    case = next(c for c in plan.CASES if c.id == slot["case"])
    return dict(
        slot,
        expected=case.strategy,
        seconds=seconds,
        classified=None,
        approved=False,
        successful=False,
        repairs=0,
        cost_usd=None,
        failure=reason,
        unchecked_reason=reason,
        failed_criteria=None,
        status="unchecked",
        roles=[],
        usage=[],
    )


def _stop(row, spent, limit):
    if row["cost_usd"] is None:
        return "unknown_cost"
    if spent >= limit:
        return "budget_exhausted"
    if row["status"] != "complete":
        return "unchecked"
    if row.get("approved") and row.get("failed_criteria"):
        return "false_approval"
    return None


def run(suite, cfg, root, repeats, token):
    batch = uuid.uuid4().hex
    slots = plan.schedule(suite, cfg, repeats, batch)
    preflight(cfg)
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    protocol = dict(
        suite=suite, config=cfg, repeats=repeats, batch=batch, schedule=slots
    )
    write(root / "protocol.json", protocol)
    rows = []
    stop = None
    for slot in slots:
        started = time.monotonic()
        try:
            row = one(cfg, slot, token)
        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError,
            subprocess.SubprocessError,
            OSError,
        ) as exc:
            row = _failed(slot, type(exc).__name__, time.monotonic() - started)
        rows.append(row)
        write(root / f"{slot['task_id']}.json", row)
        spent = math.fsum(r["cost_usd"] or 0 for r in rows)
        stop = _stop(row, spent, cfg["limit_usd"])
        if stop:
            break
    result = dict(
        protocol_sha256=digest(protocol), stop=stop, planned=len(slots), runs=rows
    )
    write(root / "series.json", dict(result, runs=[digest(row) for row in rows]))
    return result


def report(root: Path):
    protocol = read(root / "protocol.json")
    series = read(root / "series.json")
    slots = plan.schedule(
        protocol["suite"], protocol["config"], protocol["repeats"], protocol["batch"]
    )
    if slots != protocol["schedule"] or digest(protocol) != series["protocol_sha256"]:
        raise ValueError("protocol mismatch")
    n = len(series["runs"])
    if n == 0 or n > len(slots) or (n != len(slots) and not series["stop"]):
        raise ValueError("incomplete live series")
    rows = []
    for slot, checksum in zip(slots[:n], series["runs"], strict=True):
        row = read(root / f"{slot['task_id']}.json")
        if digest(row) != checksum or any(
            row[k] != v for k, v in slot.items() if k != "quality_version"
        ):
            raise ValueError("observation mismatch")
        rows.append(row)
    graded = summarize(rows)
    return dict(
        graded,
        token_totals=token_totals(rows),
        planned=len(slots),
        stop=series["stop"],
        complete=n == len(slots),
        comparable=n == len(slots)
        and not series["stop"]
        and protocol["suite"] == "compare",
        suite=protocol["suite"],
        protocol_sha256=series["protocol_sha256"],
    )


def token_totals(rows):
    totals = {}
    for row in rows:
        profile = totals.setdefault(row["profile"], {})
        for entry in row["usage"]:
            counts = profile.setdefault(entry["role"], dict.fromkeys(plan.TOKENS, 0))
            for key in plan.TOKENS:
                counts[key] += entry[key]
    return totals
