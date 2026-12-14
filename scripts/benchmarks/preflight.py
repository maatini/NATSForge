"""Validate operator attestations. This is not a sandbox or authentication."""

from scripts.benchmarks import lite, verify

PROBES = (
    "no_host_access",
    "no_docker_socket",
    "no_cross_run_access",
    "private_tests_hidden",
    "no_evaluator_network",
    "no_secrets",
    "model_proxy_only",
    "isolated_jetstream",
    "fresh_filesystem",
    "resource_limits_enforced",
    "licenses_reviewed",
    "offline_dependencies",
    "base_and_internal_pytest_verified",
    "tickets_confirmed",
)
LIMITS = ("cpu", "ram_mib", "disk_mib", "timeout_seconds")


def template(suite):
    return dict(
        suite_sha256=lite.digest(suite),
        probes=dict.fromkeys(PROBES, False),
        evidence_sha256=None,
        limits=dict.fromkeys(LIMITS, None),
    )


def check(suite, proof):
    if (
        proof["suite_sha256"] != lite.digest(suite)
        or set(proof["probes"]) != set(PROBES)
        or not all(v is True for v in proof["probes"].values())
        or set(proof["limits"]) != set(LIMITS)
        or not all(type(v) is int and v > 0 for v in proof["limits"].values())
    ):
        raise ValueError("incomplete isolation or ticket approval; no jobs released")
    verify.require_hash(proof["evidence_sha256"])


def templates(root, suite):
    lite.write(root / "isolation.json", template(suite))
    lite.write(
        root / "settings.json",
        dict(
            images={c["instance_id"]: None for c in suite["cases"]},
            regression=dict(instance_id=None, patch_sha256=None, failures=[]),
        ),
    )
    lite.write(
        root / "config.json",
        dict(
            commit=None,
            models_sha256=None,
            approvals_sha256=None,
            budget=dict(timeout=600, max_repairs=1, max_turns=40),
            limit_usd=0,
        ),
    )


def settings(root, suite):
    proof = lite.read(root / "isolation.json")
    check(suite, proof)
    config = lite.read(root / "settings.json")
    if set(config) != {"images", "regression"}:
        raise ValueError("unexpected settings")
    return dict(config, isolation_report_sha256=lite.digest(proof))
