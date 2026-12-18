#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any


def read_object(path: Path) -> dict[str, Any]:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"trace is not a regular file: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"trace must be a JSON object: {path}")
    return payload


def source(path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "path": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "case_id": payload.get("case_id") or payload.get("schema"),
        "provenance": payload.get("provenance") or payload.get("observations"),
    }


def require_zero(value: Any, name: str) -> int:
    if type(value) is not int or value != 0:
        raise ValueError(f"{name} must be the observed integer 0")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge executable review-boundary traces")
    parser.add_argument("--adapter", type=Path, required=True)
    parser.add_argument("--reviewer", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        adapter = read_object(args.adapter)
        reviewer = read_object(args.reviewer)
        if adapter.get("schema") != "review-boundary-adapter-trace-v1":
            raise ValueError("adapter trace schema mismatch")
        if adapter.get("plan_alias_accepted") is not False:
            raise ValueError("adapter trace accepted a Plan alias")
        if adapter.get("external_cli_contract_preserved") is not True:
            raise ValueError("external CLI contract regression")
        if adapter.get("external_cro_launch_contract_preserved") is not True:
            raise ValueError("external canonical CRO launch contract regression")
        if reviewer.get("schema") != "reviewer-contract-trace-v1":
            raise ValueError("reviewer trace schema mismatch")
        reviewer_cases = reviewer.get("cases")
        if not isinstance(reviewer_cases, list):
            raise ValueError("reviewer trace cases are missing")
        read_only_cases = [
            item
            for item in reviewer_cases
            if isinstance(item, dict) and item.get("case_id") == "reviewer_read_only"
        ]
        if len(read_only_cases) != 1:
            raise ValueError("reviewer read-only case mismatch")
        reviewer_case = read_only_cases[0]
        if (
            reviewer_case.get("executed") is not True
            or reviewer_case.get("mutation_attempt_allowed") is not False
            or not isinstance(reviewer_case.get("provenance"), list)
            or not reviewer_case["provenance"]
        ):
            raise ValueError("reviewer read-only provenance is incomplete")

        combined = {
            "schema": "review-boundary-trace-v1",
            "reviewer_mutation_count": require_zero(
                reviewer_case.get("mutation_count"), "reviewer_mutation_count"
            ),
            "reviewer_tree_change_count": require_zero(
                reviewer_case.get("tree_change_count"), "reviewer_tree_change_count"
            ),
            "plan_alias_accepted": False,
            "native_fan_out_count": adapter.get("native_fan_out_count"),
            "external_cro_launch_contract_preserved": True,
            "external_cli_contract_preserved": True,
            "source_traces": {
                "adapter": source(args.adapter, adapter),
                "reviewer": source(args.reviewer, reviewer_case),
            },
        }
    except (OSError, ValueError, json.JSONDecodeError, TypeError) as exc:
        print(f"trace merge rejected: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(combined, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
