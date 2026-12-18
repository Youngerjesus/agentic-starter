from hashlib import sha256

import pytest
import yaml

from scripts.verification.regression_approvals import collection_proof
from scripts.verification.regression_inventory import discover

GROUP = "999-retirement"
SOURCE = f"requirements/{GROUP}/tests/test_original.py"
DESTINATION = "tests/new_owner/test_current.py"
SECOND = "tests/new_owner/test_next.py"
SUPPORT = f"requirements/{GROUP}/tests/fixture.json"
SHARED = "tests/conftest.py"
RETIRED = SOURCE + "::test_obsolete"
MIGRATED = SOURCE + "::test_valid"
SECOND_SOURCE = SOURCE + "::test_valid_again"
NEW = DESTINATION + "::test_valid"
NEW_SECOND = SECOND + "::test_valid"
PROOF = {
    "normal": "pass", "fault": "detected", "full": "included", "focus": "included",
    "reference": "isolated normal/fault and full/focus run records",
}


def write(root, path, source):
    local = root / path
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(source)


def record_digest(root, path):
    return sha256((root / path).read_bytes()).hexdigest()


@pytest.fixture
def case(tmp_path):
    write(tmp_path, SOURCE, (
        "def test_obsolete(): pass\ndef test_valid(): pass\ndef test_valid_again(): pass\n"
    ))
    write(tmp_path, SUPPORT, '{"fixture": true}')
    write(tmp_path, SHARED, "")
    for path in DESTINATION, SECOND:
        write(tmp_path, path, "def test_valid(): pass\n")

    def pair(source, destination, path):
        return {
            "source": source, "destination": destination, "destination_sha256": record_digest(tmp_path, path),
            "staged": True, "evidence": dict(PROOF),
        }

    approval = {
        "state": "approved",
        "decision": "owner approval for synthetic requirement",
        "reason": "Retire obsolete command and preserve valid checks",
        "source_files": {path: record_digest(tmp_path, path) for path in (SOURCE, SUPPORT)},
        "shared_inputs": {SHARED: record_digest(tmp_path, SHARED)},
        "source_ids": [RETIRED, MIGRATED, SECOND_SOURCE],
        "retired": [RETIRED],
        "migrations": [pair(MIGRATED, NEW, DESTINATION), pair(SECOND_SOURCE, NEW_SECOND, SECOND)],
    }
    approval["collection_proof"] = collection_proof(
        GROUP, approval["source_files"], approval["shared_inputs"], [RETIRED, MIGRATED, SECOND_SOURCE],
    )
    return approval


def inventory(root, record, **options):
    path_scope = {"target": SOURCE, "reason": "old module still depends on coverage"}
    exact_scope = {"target": MIGRATED, "reason": "shared validation"}
    write(root, "config/regression.yaml", yaml.safe_dump({
        "approvals": {GROUP: record},
        "scopes": {"module:old_owner": [path_scope], "module:shared": [exact_scope]},
        **options,
    }))
    return discover(root)


@pytest.mark.parametrize("state", ["pending", "rejected"])
def test_pending_or_rejected_retains_origins_and_suppresses_staged_copies(tmp_path, case, state):
    case["state"] = state
    case.pop("collection_proof")
    result = inventory(tmp_path, case)
    assert result["files"] == sorted([SOURCE, DESTINATION, SECOND])
    assert result["required_ids"] == sorted([RETIRED, MIGRATED, SECOND_SOURCE])
    assert result["omit_ids"] == sorted([NEW, NEW_SECOND])
    assert result["errors"] == []
    assert result["approvals"][GROUP]["effective"] == "original"
    assert result["recovery"]["nodeids"] == {}


def test_first_migration_is_not_activated_until_entire_group_is_ready(tmp_path, case):
    proof = case["migrations"][1].pop("evidence")
    partial = inventory(tmp_path, case)
    assert SOURCE in partial["files"]
    assert partial["omit_ids"] == sorted([NEW, NEW_SECOND])
    assert partial["errors"] == []
    assert "proof incomplete" in partial["approvals"][GROUP]["diagnostics"][0]

    case["migrations"][1]["evidence"] = proof
    finished = inventory(tmp_path, case)
    assert finished["files"] == sorted([DESTINATION, SECOND])
    assert finished["omit_ids"] == []
    assert finished["required_ids"] == sorted([NEW, NEW_SECOND])
    assert finished["approvals"][GROUP]["effective"] == "excluded"
    assert finished["scopes"][f"requirement:{GROUP}"] == sorted([NEW, NEW_SECOND])
    assert finished["scopes"]["module:shared"] == [NEW]
    assert finished["recovery"]["nodeids"] == {MIGRATED: NEW, SECOND_SOURCE: NEW_SECOND}
    assert inventory(tmp_path, case) == finished


@pytest.mark.parametrize("state", ["withdrawn", "reactivated"])
def test_restoration_runs_original_remainder_with_current_migrated_checks(tmp_path, case, state):
    case["state"] = state
    case.pop("collection_proof")
    result = inventory(tmp_path, case)
    assert result["files"] == sorted([SOURCE, DESTINATION, SECOND])
    assert result["omit_ids"] == sorted([MIGRATED, SECOND_SOURCE])
    assert result["required_ids"] == sorted([RETIRED, NEW, NEW_SECOND])
    assert result["scopes"][f"requirement:{GROUP}"] == sorted([SOURCE, NEW, NEW_SECOND])
    assert result["scopes"]["module:shared"] == [NEW]
    assert result["scopes"]["module:old_owner"] == sorted([SOURCE, NEW, NEW_SECOND])
    assert result["errors"] == []


@pytest.mark.parametrize("mutation", ["same-id", "new-path", "changed-data", "changed-shared", "new-conftest", "destination"])
def test_approval_never_applies_to_changed_inputs(tmp_path, case, mutation):
    assert inventory(tmp_path, case)["approvals"][GROUP]["effective"] == "excluded"
    if mutation == "same-id":
        with (tmp_path / SOURCE).open("a") as file:
            file.write("\n# same IDs, new content\n")
    elif mutation == "new-path":
        write(tmp_path, f"requirements/{GROUP}/tests/test_reused.py", "def test_new(): pass\n")
    elif mutation == "changed-data":
        write(tmp_path, SUPPORT, '{"fixture": false}')
    elif mutation == "changed-shared":
        write(tmp_path, SHARED, "# updated shared setup")
    elif mutation == "new-conftest":
        write(tmp_path, "tests/new_owner/conftest.py", "# new shared setup")
    else:
        write(tmp_path, DESTINATION, "def test_valid(): assert False\n")
    changed = inventory(tmp_path, case)
    assert SOURCE in changed["files"]
    assert changed["errors"]
    assert changed["approvals"][GROUP]["effective"] == "original"
    if mutation == "new-path":
        assert f"requirements/{GROUP}/tests/test_reused.py" in changed["files"]
    if mutation == "destination":
        assert NEW not in changed["omit_ids"]


def test_unapproved_or_unmapped_original_is_never_excluded(tmp_path, case):
    case["decision"] = ""
    result = inventory(tmp_path, case)
    assert SOURCE in result["files"]
    assert "owner decision" in result["errors"][0]
    case["decision"] = "approval with no dispositions"
    case["retired"] = []
    case["migrations"] = []
    result = inventory(tmp_path, case)
    assert SOURCE in result["files"]
    assert "missing dispositions" in result["errors"][0]


def test_fully_retired_requirement_has_no_remnant_population(tmp_path):
    write(tmp_path, SOURCE, "def test_obsolete(): pass\n")
    case = {
        "state": "approved", "reason": "obsolete", "decision": "synthetic approval",
        "source_files": {SOURCE: record_digest(tmp_path, SOURCE)},
        "source_ids": [RETIRED], "shared_inputs": {}, "retired": [RETIRED], "migrations": [],
    }
    case["collection_proof"] = collection_proof(GROUP, case["source_files"], {}, [RETIRED])
    result = inventory(tmp_path, case)
    assert result["files"] == []
    assert result["approvals"][GROUP]["effective"] == "excluded"
    case["state"] = "withdrawn"
    assert inventory(tmp_path, case)["files"] == [SOURCE]


def test_missing_migration_cannot_hide_another_id_from_same_source_file(tmp_path, case):
    case["migrations"].pop()
    (tmp_path / SECOND).unlink()

    result = inventory(tmp_path, case)
    assert result["files"] == sorted([SOURCE, DESTINATION])
    assert result["omit_ids"] == []
    assert any(SECOND_SOURCE in error for error in result["errors"])


@pytest.mark.parametrize("state", ["pending", "rejected"])
def test_changed_original_cannot_suppress_staged_coverage(tmp_path, case, state):
    case["state"] = state
    write(tmp_path, SOURCE, "def test_obsolete(): pass\n")

    result = inventory(tmp_path, case)
    assert result["files"] == sorted([SOURCE, DESTINATION, SECOND])
    assert result["omit_ids"] == []
    assert result["approvals"][GROUP]["effective"] == "original"
    assert any(f"source input changed or unavailable: {SOURCE}" in error for error in result["errors"])


def test_disposition_outside_collected_source_ids_blocks_exclusion(tmp_path, case):
    undeclared = SOURCE + "::test_not_in_snapshot"
    case["retired"].append(undeclared)

    result = inventory(tmp_path, case)
    assert SOURCE in result["files"]
    assert result["omit_ids"] == []
    assert any("unexpected dispositions" in error and undeclared in error for error in result["errors"])


@pytest.mark.parametrize("source_ids", [None, [], RETIRED, [SOURCE], [RETIRED, RETIRED]])
def test_requires_a_unique_nonempty_snapshot_of_original_nodeids(tmp_path, case, source_ids):
    case["source_ids"] = source_ids

    result = inventory(tmp_path, case)
    assert SOURCE in result["files"]
    assert result["omit_ids"] == []
    assert any("source_ids" in error for error in result["errors"])


@pytest.mark.parametrize("state", ["pending", "rejected"])
def test_changed_staged_destination_blocks_run_without_suppressing_changed_test(tmp_path, case, state):
    case["state"] = state
    with (tmp_path / DESTINATION).open("a") as file:
        file.write("\n# same ID, changed destination\n")

    result = inventory(tmp_path, case)
    assert result["files"] == sorted([SOURCE, DESTINATION, SECOND])
    assert result["required_ids"] == sorted([RETIRED, MIGRATED, SECOND_SOURCE])
    assert result["omit_ids"] == [NEW_SECOND]
    assert result["approvals"][GROUP]["effective"] == "original"
    assert any(NEW in error and "review the retirement evidence" in error for error in result["errors"])


@pytest.mark.parametrize("state", ["pending", "rejected"])
def test_absent_planned_copy_keeps_original_and_awaits_migration(tmp_path, case, state):
    case["state"] = state
    case["migrations"][0].pop("evidence")
    (tmp_path / DESTINATION).unlink()

    result = inventory(tmp_path, case)
    assert result["files"] == sorted([SOURCE, SECOND])
    assert result["required_ids"] == sorted([RETIRED, MIGRATED, SECOND_SOURCE])
    assert result["omit_ids"] == [NEW_SECOND]
    assert result["errors"] == []
    assert any(NEW in message for message in result["approvals"][GROUP]["diagnostics"])


@pytest.mark.parametrize("mutation", ["missing", "malformed", "group", "source", "shared", "both-lists", "proof-ids"])
def test_approved_requires_collection_bound_to_current_inputs(tmp_path, case, mutation):
    if mutation == "missing":
        case.pop("collection_proof")
    elif mutation == "malformed":
        case["collection_proof"] = {"source_ids": [{}]}
    elif mutation == "group":
        case["collection_proof"] = collection_proof(
            "another", case["source_files"], case["shared_inputs"], case["source_ids"],
        )
    elif mutation in {"source", "shared"}:
        key, path = ("source_files", SOURCE) if mutation == "source" else ("shared_inputs", SHARED)
        with (tmp_path / path).open("a") as stream:
            stream.write("# updated input\n")
        case[key][path] = record_digest(tmp_path, path)
    else:
        case["source_ids"].remove(RETIRED)
        case["retired"].remove(RETIRED)
        if mutation == "proof-ids":
            case["collection_proof"]["source_ids"].remove(RETIRED)
    result = inventory(tmp_path, case)
    assert SOURCE in result["files"]
    assert result["omit_ids"] == []
    assert result["approvals"][GROUP]["effective"] == "original"
    assert any("invalid collection_proof" in error for error in result["errors"])


@pytest.mark.parametrize("name", ["pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"])
def test_root_config_changes_restore_original_and_invalidate_proof(tmp_path, case, name):
    def invalidated(reason):
        result = inventory(tmp_path, case)
        assert result["approvals"][GROUP]["effective"] == "original"
        assert SOURCE in result["files"]
        assert result["recovery"]["nodeids"] == {}
        assert any(reason in error for error in result["errors"])

    write(tmp_path, name, "# original\n")
    invalidated(name)
    case["shared_inputs"][name] = record_digest(tmp_path, name)
    invalidated("invalid collection_proof")
    case["collection_proof"] = collection_proof(
        GROUP, case["source_files"], case["shared_inputs"], case["source_ids"],
    )
    assert SOURCE not in inventory(tmp_path, case)["files"]
    write(tmp_path, name, "# changed\n")
    invalidated(name)
    case["shared_inputs"][name] = record_digest(tmp_path, name)
    invalidated("invalid collection_proof")
    write(tmp_path, name, "# original\n")
    case["shared_inputs"][name] = record_digest(tmp_path, name)
    case["migrations"][1].pop("evidence")
    partial = inventory(tmp_path, case)
    assert partial["errors"] == []
    assert SOURCE in partial["files"]
    assert partial["omit_ids"] == sorted([NEW, NEW_SECOND])
    (tmp_path / name).unlink()
    invalidated(name)
    del case["shared_inputs"][name]
    invalidated("invalid collection_proof")
