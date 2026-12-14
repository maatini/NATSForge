"""Frozen inputs and cost estimates for opt-in LLM runs on the v4 catalog."""

import math
import re
from collections import Counter
from decimal import Decimal
from urllib.parse import urlsplit

from orchestrator.models import EFFORT_LEVELS, LLM_ROLES
from scripts.quality.catalog import CASES, QUALITY_VERSION
from scripts.quality.report import fingerprint

BY_NAME = {case.name: case for case in CASES}
SMOKE = tuple(BY_NAME[key] for key in ("search", "unique", "labels", "clamp", "export"))
SUITES = {"smoke": SMOKE, "regression": CASES[:10], "full": CASES, "compare": CASES}
TOKENS = ("input", "output", "cache_read", "cache_write")


def positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def _profiles(config, count):
    profiles = config["profiles"]
    if not isinstance(profiles, dict) or len(profiles) != count:
        raise ValueError(f"expected {count} profile(s)")
    for name, roles in profiles.items():
        if not re.fullmatch("[A-Za-z0-9_-]{1,32}", name) or set(roles) != set(
            LLM_ROLES
        ):
            raise ValueError("each profile must specify all six roles")
        for role in roles.values():
            if (
                set(role) != {"model", "effort"}
                or role["effort"] not in EFFORT_LEVELS
                or not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,159}", role["model"]
                )
            ):
                raise ValueError("invalid model or effort")
            rate = config["prices"].get(role["model"])
            if (
                not rate
                or set(rate) != set(TOKENS)
                or not all(positive(r) for r in rate.values())
            ):
                raise ValueError(
                    "positive USD/million prices required for each model and token category"
                )
    models = {v["model"] for settings in profiles.values() for v in settings.values()}
    if set(config["prices"]) != models:
        raise ValueError("unexpected model prices")
    if count == 2 and list(profiles.values())[0] == list(profiles.values())[1]:
        raise ValueError("profiles must differ")


def validate(config, count):
    if not isinstance(config, dict) or set(config) != {
        "profiles",
        "prices",
        "gateway",
        "network",
        "runner",
        "judge",
        "limit_usd",
        "budget",
    }:
        raise ValueError("invalid live config; never store credentials in it")
    if not positive(config["limit_usd"]):
        raise ValueError("positive live budget required")
    b = config["budget"]
    if (
        set(b) != {"turns", "timeout", "repairs"}
        or not all(type(v) is int for v in b.values())
        or not 1 <= b["turns"] <= 200
        or not 1 <= b["timeout"] <= 3600
        or not 0 <= b["repairs"] <= 5
    ):
        raise ValueError("invalid stage budget")
    if config["runner"] == config["judge"] or not all(
        re.fullmatch("sha256:[0-9a-f]{64}", config[key]) for key in ("runner", "judge")
    ):
        raise ValueError("use two distinct immutable local image IDs")
    if not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", config["network"]) or config[
        "network"
    ] in ("host", "bridge", "none"):
        raise ValueError("use a dedicated internal Docker network")
    url = urlsplit(config["gateway"])
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or not re.fullmatch(
            r"https?://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._/-]*)?", config["gateway"]
        )
    ):
        raise ValueError("expected a gateway URL without credentials")
    _profiles(config, count)


def schedule(suite, config, repeats, batch):
    validate(config, 2 if suite == "compare" else 1)
    if (
        not re.fullmatch("[a-f0-9]{32}", batch)
        or type(repeats) is not int
        or not 1 <= repeats <= 10
    ):
        raise ValueError("invalid batch or repeats")
    slots = []
    names = sorted(config["profiles"])
    for case in SUITES[suite]:
        for repeat in range(1, repeats + 1):
            for name in names:
                order = len(slots) + 1
                slots.append(
                    dict(
                        order=order,
                        quality_version=QUALITY_VERSION,
                        case=case.id,
                        input_sha256=fingerprint(case),
                        profile=name,
                        repeat=repeat,
                        task_id=f"live-{batch}-{order}",
                        budget=config["budget"],
                    )
                )
            names.reverse()
    return slots


def request(slot, config):
    case = next(c for c in CASES if c.id == slot["case"])
    if fingerprint(case) != slot["input_sha256"]:
        raise ValueError("changed ticket or baseline")
    return dict(
        task_id=slot["task_id"],
        ticket=case.ticket,
        baseline=case.baseline,
        budget=slot["budget"],
        roles=config["profiles"][slot["profile"]],
        gateway=config["gateway"],
    )


def cost(roles, usage, profile, prices):
    """Never interpret missing or mismatched terminal SDK messages as free work."""
    if not roles or not usage:
        return None
    try:

        def keys(items):
            return Counter((r["role"], r["model"]) for r in items)

        if keys(roles) != keys(usage) or any(
            m["input"] + m["output"] <= 0 for m in usage
        ):
            return None
        total = Decimal(0)
        for meter in usage:
            model = meter["model"]
            if profile[meter["role"]]["model"] != model:
                return None
            for key in TOKENS:
                n = meter[key]
                if type(n) is not int or n < 0:
                    return None
                total += Decimal(str(prices[model][key])) * n
        return float(total / 1_000_000) if total > 0 else None
    except (TypeError, KeyError):
        return None
