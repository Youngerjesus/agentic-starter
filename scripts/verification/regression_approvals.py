"""Apply versioned retirement decisions to an independent file inventory."""

from collections import defaultdict
from hashlib import sha256
import json
from pathlib import PurePosixPath
import re

_PYTEST_ROOT_CONFIGS = ("pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg")
_STATES = {"pending", "rejected", "approved", "withdrawn", "reactivated"}
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_PROOF = {
    "normal": "pass",
    "fault": "detected",
    "full": "included",
    "focus": "included",
}


def _valid_path(value):
    if not isinstance(value, str):
        return False
    path = PurePosixPath(value)
    return bool(path.parts and not path.is_absolute() and ".." not in path.parts and path.as_posix() == value)


def _file(nodeid):
    return nodeid.partition("::")[0]


def _nodeid(value):
    return isinstance(value, str) and "::" in value and _valid_path(_file(value)) and bool(value.partition("::")[2])


def _nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def _digest(value):
    return isinstance(value, str) and bool(_DIGEST.fullmatch(value))


def _snapshot(record, name):
    value = record.get(name)
    if not isinstance(value, dict) or any(not _valid_path(path) or not _digest(digest) for path, digest in value.items()):
        raise ValueError(f"{name} must map relative paths to SHA-256 digests")
    return value


def _proof_complete(proof):
    return (
        isinstance(proof, dict)
        and all(proof.get(field) == expected for field, expected in _PROOF.items())
        and _nonempty(proof.get("reference"))
    )


def collection_proof(group, source_files, shared_inputs, collected):
    ids = sorted(collected)
    snapshot = json.dumps([group, source_files, shared_inputs, ids], sort_keys=True, separators=(",", ":"))
    return {"source_ids": ids, "sha256": sha256(snapshot.encode()).hexdigest()}


def _collection_error(group, record):
    proof = record.get("collection_proof")
    expected = collection_proof(group, record["source_files"], record["shared_inputs"], record["source_ids"])
    if proof == expected:
        return None
    message = "missing or invalid collection_proof"
    ids = proof.get("source_ids") if isinstance(proof, dict) else None
    if isinstance(ids, list) and all(_nodeid(value) for value in ids):
        missing = sorted(set(ids) - set(record["source_ids"]))
        extra = sorted(set(record["source_ids"]) - set(ids))
        if missing or extra:
            message += f": missing source_ids={missing}, unexpected source_ids={extra}"
    return message


def _parse(group, record):
    if not _valid_path(group) or "/" in group or not isinstance(record, dict):
        raise ValueError("expected a full requirement directory name and an approval mapping")
    if set(record) - {
        "state", "decision", "reason", "source_files", "source_ids", "shared_inputs", "retired", "migrations",
        "collection_proof",
    }:
        raise ValueError("unknown approval fields")
    state = record.get("state")
    if not isinstance(state, str) or state not in _STATES or not _nonempty(record.get("reason")):
        raise ValueError("expected a valid approval state and a reason")
    if state != "pending" and not _nonempty(record.get("decision")):
        raise ValueError(f"{state} requires an owner decision reference")
    source_files = _snapshot(record, "source_files")
    shared_inputs = _snapshot(record, "shared_inputs")
    if set(source_files) & set(shared_inputs):
        raise ValueError("source_files and shared_inputs must be disjoint")
    prefix = f"requirements/{group}/tests/"
    if any(not path.startswith(prefix) for path in source_files):
        raise ValueError(f"source_files must be inside {prefix}")

    source_ids = record.get("source_ids")
    if not isinstance(source_ids, list) or not source_ids or not all(_nodeid(value) for value in source_ids):
        raise ValueError("source_ids must list the original pytest nodeids collected for this source snapshot")
    source_set = set(source_ids)
    if len(source_set) != len(source_ids):
        raise ValueError("source_ids contains duplicate original pytest nodeids")
    if any(_file(nodeid) not in source_files for nodeid in source_set):
        raise ValueError("each source_ids nodeid must have a source_files entry")

    retired, migrations = record.get("retired"), record.get("migrations")
    if not isinstance(retired, list) or not all(_nodeid(value) for value in retired):
        raise ValueError("retired must list exact original pytest nodeids")
    if not isinstance(migrations, list):
        raise ValueError("migrations must list exact original/current pytest pairs")
    for pair in migrations:
        if not isinstance(pair, dict) or (
            set(pair) - {"source", "destination", "destination_sha256", "staged", "evidence"}
            or not _nodeid(pair.get("source"))
            or not _nodeid(pair.get("destination"))
            or not _digest(pair.get("destination_sha256"))
            or not isinstance(pair.get("staged"), bool)
        ):
            raise ValueError("each migration requires exact source and destination IDs, destination_sha256 and staged")
        if _file(pair["destination"]).startswith(prefix):
            raise ValueError("migration destination must be outside the original requirement test tree")
    original_ids = [*retired, *(pair["source"] for pair in migrations)]
    destinations = [pair["destination"] for pair in migrations]
    if len(set(original_ids)) != len(original_ids) or len(set(destinations)) != len(destinations):
        raise ValueError("retirement and migration must give each test ID one disposition and use distinct destinations")
    disposition_ids = set(original_ids)
    if source_set != disposition_ids:
        missing = sorted(source_set - disposition_ids)
        extra = sorted(disposition_ids - source_set)
        raise ValueError(
            f"source_ids and dispositions differ: missing dispositions={missing}; unexpected dispositions={extra}"
        )
    return source_ids, destinations


def _current_digest(root, path):
    local = root / path
    try:
        if local.resolve() == local and local.is_file():
            return sha256(local.read_bytes()).hexdigest()
    except (OSError, RuntimeError):
        return None
    return None


def _ancestor_conftests(root, test_files):
    for path in test_files:
        for parent in PurePosixPath(path).parents:
            conftest = root / parent / "conftest.py"
            if conftest.exists() or conftest.is_symlink():
                yield conftest.relative_to(root).as_posix()


def _freshness(root, record, actual_group, actual_apps, original_ids):
    source_files = record["source_files"]
    shared_inputs = record["shared_inputs"]
    missing = set(source_files) - actual_group
    added = actual_group - set(source_files)
    if missing:
        yield f"source inputs removed: {', '.join(sorted(missing))}"
    if added:
        yield f"source inputs added: {', '.join(sorted(added))}"
    original_paths = {_file(nodeid) for nodeid in original_ids}
    if not actual_apps:
        yield "approval has no discovered original app test files"
    if actual_apps - original_paths:
        yield f"original app tests without a documented disposition: {', '.join(sorted(actual_apps - original_paths))}"
    if original_paths - actual_apps:
        yield f"original app paths no longer eligible: {', '.join(sorted(original_paths - actual_apps))}"

    paths = original_paths | {_file(pair["destination"]) for pair in record["migrations"]}
    config_inputs = set(_ancestor_conftests(root, paths)) - set(source_files) - set(shared_inputs)
    if config_inputs:
        yield f"ancestor conftest inputs missing from approval: {', '.join(sorted(config_inputs))}"
    for filename in _PYTEST_ROOT_CONFIGS:
        local = root / filename
        if filename not in shared_inputs and (local.exists() or local.is_symlink()):
            yield f"root pytest configuration missing from shared_inputs: {filename}"
    for name, inputs in (("source", source_files), ("shared", shared_inputs)):
        for path in sorted(inputs):
            if path not in missing and _current_digest(root, path) != inputs[path]:
                yield f"{name} input changed or unavailable: {path}"


def apply_approvals(root, records, files, separate, group_inputs, errors):
    """Update file membership and return the per-ID parts of the selection contract."""
    if not isinstance(records, dict):
        raise ValueError("approvals must be a mapping keyed by requirement")
    declared_sources = set()
    declared_destinations = set()
    parsed = {}
    for group, record in records.items():
        try:
            original_ids, destinations = _parse(group, record)
        except ValueError as exc:
            errors.append(f"approval {group}: {exc}")
            continue
        overlap = set(destinations) & declared_destinations
        if overlap:
            raise ValueError(f"approval {group}: destination claimed by multiple approvals: {sorted(overlap)}")
        declared_sources.update(original_ids)
        declared_destinations.update(destinations)
        parsed[group] = (record, original_ids, destinations)

    chained = sorted(nodeid for nodeid in declared_destinations if any(
        _file(nodeid).startswith(f"requirements/{group}/tests/") for group in parsed
    ))
    if chained or declared_sources & declared_destinations:
        raise ValueError(f"approval destinations cannot belong to another retirement group: {chained}")

    omitted, required = set(), set()
    replacements = defaultdict(list)
    node_recovery, reports = {}, {}
    fully_migrated = set()
    for group, (record, original_ids, destinations) in sorted(parsed.items()):
        state = record["state"]
        group_paths = set(group_inputs.get(group, ()))
        app_paths = group_paths & files
        freshness_errors = list(_freshness(root, record, group_paths, app_paths, original_ids))
        if state == "approved" and (error := _collection_error(group, record)):
            freshness_errors.append(error)
        diagnostics = list(freshness_errors)
        invalidated = list(diagnostics)
        changed_staged = []
        ready = []
        for pair in record["migrations"]:
            target = _file(pair["destination"])
            present = target in files and _current_digest(root, target) == pair["destination_sha256"]
            if not present:
                message = f"migration destination changed or unavailable: {pair['destination']}"
                diagnostics.append(message)
                local = root / target
                changed_copy = pair["staged"] and (local.exists() or local.is_symlink())
                if changed_copy:
                    changed_staged.append(message)
                if changed_copy or target in files or _proof_complete(pair.get("evidence")):
                    invalidated.append(message)
            elif not _proof_complete(pair.get("evidence")):
                diagnostics.append(f"migration proof incomplete: {pair['source']} -> {pair['destination']}")
            ready.append(present)

        active = state == "approved" and not diagnostics
        restored = state in {"withdrawn", "reactivated"} and not diagnostics
        if active:
            files.difference_update(app_paths)
            required.update(destinations)
            for path in sorted(app_paths):
                separate.append({
                    "path": path, "category": "approved-retirement", "reason": record["reason"], "command": None,
                })
        else:
            if restored:
                # Keep originals collectible so pytest can verify every omitted ID.
                # A fully migrated file contributes only its replacements to focused selection.
                fully_migrated.update(app_paths - {_file(nodeid) for nodeid in record["retired"]})
            # During rollback the plugin checks known original IDs still collect when their file bytes match.
            intact = {
                path for path in app_paths & set(record["source_files"])
                if _current_digest(root, path) == record["source_files"][path]
            }
            retained = record["retired"] if restored else original_ids
            required.update(nodeid for nodeid in retained if _file(nodeid) in intact)

        for pair, present in zip(record["migrations"], ready, strict=True):
            source, destination = pair["source"], pair["destination"]
            if active or restored:
                required.add(destination)
                node_recovery[source] = destination
                replacements[_file(source)].append((source, destination))
                if restored:
                    omitted.add(source)
            elif present and pair["staged"] and not freshness_errors and source in required:
                # The collector rejects the run if this original is absent from the active population.
                omitted.add(destination)

        if state in {"withdrawn", "reactivated"}:
            blocking = diagnostics
        elif state == "approved":
            blocking = invalidated
        else:
            blocking = freshness_errors + changed_staged
        errors.extend(f"approval {group}: {message}; review the retirement evidence" for message in blocking)
        reports[group] = {
            "state": state,
            "effective": "excluded" if active else "restored" if restored else "original",
            "decision": record.get("decision"),
            "reason": record["reason"],
            "diagnostics": diagnostics,
            "source_files": sorted(app_paths),
            "source_hashes": record["source_files"],
            "shared_inputs": record["shared_inputs"],
            "source_ids": sorted(original_ids),
            "retired": record["retired"],
            "migrations": record["migrations"],
        }

    return {
        "approvals": reports,
        "omit_ids": sorted(omitted),
        "required_ids": sorted(required),
        "recovery": {"nodeids": node_recovery, "files": {}},
        "scope_recovery": dict(replacements),
        "fully_migrated": fully_migrated,
    }
