"""Run the application regression against one staged candidate."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager, nullcontext, suppress
from datetime import datetime
import importlib.util
import json
import os
import re
from pathlib import Path
import secrets
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


PYTEST_ARTIFACT_DIR = "pytest"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="scripts/verify --regression", allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--fast", action="store_true")
    modes.add_argument("--focus", nargs="+", metavar="PATH")
    modes.add_argument("--replay", metavar="RUN")
    modes.add_argument("--recheck", metavar="RUN")
    parser.add_argument("--module", action="append", default=[])
    parser.add_argument("--requirement", action="append", default=[])
    args = parser.parse_args(argv)
    if (args.module or args.requirement) and not args.fast:
        parser.error("--module and --requirement require --fast")
    scopes = [("module", name) for name in args.module]
    scopes.extend(("requirement", name) for name in args.requirement)
    if any(not name.strip() or name != name.strip() for _, name in scopes):
        parser.error("--module and --requirement need nonempty names")
    if args.replay == "" or args.recheck == "":
        parser.error("RUN must be a run ID, directory, or path to result.json")
    args.scopes = list(dict.fromkeys(f"{kind}:{name}" for kind, name in scopes))
    args.mode = "focus" if args.scopes else "fast" if args.fast else "full"
    if args.focus:
        args.mode = "targeted"
        for target in args.focus:
            path, sep, node = target.partition("::")
            if (not path or path.startswith(("-", "@", "/")) or ".." in Path(path).parts
                    or Path(path).as_posix() in (".", "tests", "requirements", "benchmarks")
                    or (sep and not node)):
                parser.error(f"invalid offline app test path: {target!r}")
    if args.replay is not None:
        args.mode = "replay"
    if args.recheck is not None:
        args.mode = "recheck"
    return args


def write_json(path: Path, data: dict) -> None:
    temporary = path.with_name(f".{path.name}.parent")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    except OSError:
        with suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise


def read_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: JSON 객체가 필요합니다")
    return data


def previous_result(value: str, output: Path) -> Path:
    path = Path(value).expanduser()
    if path.is_dir():
        path /= "result.json"
    if path.is_file():
        return path.resolve()
    if not path.is_absolute() and len(path.parts) == 1 and path.name.isalnum():
        matches = sorted(output.glob(f"*/{path.name}/result.json"))
        if len(matches) == 1:
            return matches[0].resolve()
        if len(matches) > 1:
            raise ValueError(f"실행 번호가 여러 번 발견됐습니다. 결과 폴더를 지정하세요: {value}")
    raise ValueError(f"이전 result.json을 찾을 수 없습니다: {value}")


def read_parent_result(path: Path) -> dict:
    prior = read_json(path)
    canonical = path.with_name("result.json")
    child = path.parent.parent / PYTEST_ARTIFACT_DIR
    # The volume may resolve different spellings of the same pytest directory.
    # Before parent_final, only the parent recorded all three preparation stages.
    legacy = {"candidate_setup_seconds", "inventory_seconds", "common_checks_seconds"} <= prior.keys()
    if (not canonical.is_file() or not path.samefile(canonical)
            or (child.is_dir() and path.parent.samefile(child))
            or prior.get("parent_final", legacy) is not True):
        raise ValueError(f"이전 실행의 최종 result.json을 지정하세요: {path}")
    if prior.get("mode") == "targeted":
        raise ValueError("개별 검사 기록은 --focus로 다시 실행하세요")
    if prior.get("status") not in {"passed", "failed"} or not prior.get("population"):
        raise ValueError(f"이전 실행에 완결된 검사 모집단이 없습니다: {path}")
    return prior


def pytest_commands(root: Path, workers: int) -> tuple[list[list[str]], list[str]]:
    git = shutil.which("git")
    if git is None:
        raise ValueError("git을 찾을 수 없습니다")
    pytest = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "-o", "addopts="]
    checks = [
        [git, "diff", "--check"],
        [*pytest, ".claude/skills/neon-mode/tests/test_import_contract.py"],
        [sys.executable, "tests/dev/test_agents_skills_links.py"],
        [sys.executable, "tests/dev/test_check_src_readmes.py"],
    ]
    regression = [
        *pytest, "--rootdir", str(root), "--import-mode=prepend", "-o", "pythonpath=src",
        "-o", f"faulthandler_timeout={os.environ.get('VERIFY_HANG_TRACE_SECONDS', '300')}",
        "-o", "tmp_path_retention_policy=failed",
        "-p", "scripts.verification.regression_plugin",
        "-p", "scripts.verification.regression_imports",
        "-p", "tests.fast_test_io",
    ]
    if workers > 1:
        regression.extend(["-n", str(workers), "--dist", "loadfile", "--no-loadscope-reorder"])
    return checks, regression


class ChildRunner:
    """Keep the registration alive while a guardian owns subprocess cleanup."""

    log: Path | None = None
    child: subprocess.Popen | None = None
    signum: int | None = None

    def interrupt(self, signum: int, _frame: object) -> None:
        if self.signum is None:
            self.signum = signum
        if self.child is not None:
            self.child.send_signal(signum)

    @contextmanager
    def handle_signals(self):
        handlers = {number: signal.signal(number, self.interrupt)
                    for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        try:
            yield
        finally:
            for number, handler in handlers.items():
                signal.signal(number, handler)

    @property
    def interruption(self) -> int:
        return 128 + self.signum if self.signum else 0

    def run(self, command: list[str], *, root: Path, env: dict[str, str], temp: Path,
            guardian: Path) -> int:
        if self.interruption:
            return self.interruption
        try:
            os.fstat(9)
        except OSError:
            registration = ()
        else:
            registration = (9,)
        timeout = os.environ.get("VERIFY_REGRESSION_TIMEOUT_SECONDS") or "300"
        argv = [
            sys.executable, str(guardian),
            "--timeout-seconds", timeout,
            "--term-grace-seconds", os.environ.get("VERIFY_REGRESSION_TERM_GRACE_SECONDS") or "1.0",
            "--tmp-parent", str(temp), "--", *command,
        ]
        # Guardian code starts the isolated command in a separate session and closes the registration fd there.
        with self.log.open("wb") if self.log else nullcontext() as output:
            self.child = subprocess.Popen(argv, cwd=root, env=env, pass_fds=registration,
                                          stdout=output, stderr=subprocess.STDOUT if output else None)
        try:
            if self.signum is not None:
                self.child.send_signal(self.signum)
            status = self.child.wait()
            return self.interruption or (status if status >= 0 else 128 - status)
        finally:
            self.child = None


def read_phase_journal(path: Path, selected: set[str], errors: list[str], *, unverified=False) -> list[dict]:
    kind = "미검증" if unverified else "실패"
    records = []
    seen = set()
    try:
        stream = path.open("rb")
    except FileNotFoundError:
        return records
    except OSError as exc:
        errors.append(f"pytest {kind} 기록을 열 수 없습니다: {exc}")
        return records
    try:
        with stream:
            for number, line in enumerate(stream, 1):
                try:
                    record = json.loads(line)
                    if (
                        not isinstance(record, dict)
                        or set(record) != {"id", "phase", "reason"}
                        or not all(isinstance(value, str) for value in record.values())
                        or record["phase"] not in {"setup", "call", "teardown"}
                    ):
                        raise ValueError(f"{kind} 기록 형식 오류")
                    if record["id"] not in selected:
                        raise ValueError(f"선택되지 않은 검사 ID: {record['id']}")
                    key = record["id"] if unverified else (record["id"], record["phase"])
                    if key in seen:
                        raise ValueError(f"중복 {kind} 기록: {key}")
                    seen.add(key)
                    records.append(record)
                except ValueError as exc:
                    errors.append(f"{path.name} {number}번째 줄: {exc}")
    except OSError as exc:
        errors.append(f"pytest {kind} 기록을 읽을 수 없습니다: {exc}")
    return records


def collect_pytest_result(pytest_dir: Path, request: dict, result: dict, status: int) -> dict | None:
    try:
        collected = read_json(pytest_dir / "result.json")
    except (OSError, ValueError) as exc:
        result["errors"].append(f"pytest 결과를 읽을 수 없습니다: {exc}")
        return

    final = collected.get("status") in ("passed", "failed")
    if not final:
        result["errors"].append(f"pytest가 최종 결과를 남기지 않았습니다 (종료 {status})")
        if collected.get("status") != "running":
            return

    list_fields = ("population", "selected", "executed", "failed", "errors")
    if not all(isinstance(collected.get(key), list)
               and all(isinstance(item, str) for item in collected[key]) for key in list_fields):
        result["errors"].append("pytest 결과에서 검사 ID 또는 오류 목록이 빠졌거나 형식이 다릅니다")
        return
    identity = ("candidate", "mode", "scopes", "seed")
    if any(collected.get(key) != request[key] for key in identity):
        result["errors"].append("pytest 결과의 후보, 모드, 범위 또는 시드가 요청과 다릅니다")
        return

    parent_fields = (*identity, "previous", "status", "exitstatus", "elapsed_seconds", "errors",
                     "incomplete_approvals", "approval_collections", "required_roots_disabled")
    result.update({key: value for key, value in collected.items() if key not in parent_fields})
    complete = (final and collected.get("execution_count_complete") is True
                and status in (0, 1) and collected.get("exitstatus") == status)
    result["execution_count_complete"] = complete
    result["errors"].extend(collected["errors"])
    before_validation = len(result["errors"])
    selected = set(result["selected"])
    failures = read_phase_journal(pytest_dir / "failures.jsonl", selected, result["errors"])
    records = read_phase_journal(pytest_dir / "unverified.jsonl", selected, result["errors"], unverified=True)
    observed = {record["id"]: record["reason"] for record in records}
    for key in ("unverified", "skipped"):
        mapping = collected.get(key, {} if key == "skipped" or not final else None)
        if not isinstance(mapping, dict) or not all(
            nodeid in selected and isinstance(reason, str) for nodeid, reason in mapping.items()
        ):
            result["errors"].append(f"pytest {key} 기록의 형식 또는 선택 ID가 잘못되었습니다")
            result[key] = {}

    failed = {failure["id"] for failure in failures}
    if final:
        if collected.get("unverified") != observed:
            result["errors"].append("pytest 최종 결과와 미검증 기록이 일치하지 않습니다")
        if collected.get("failures", []) != failures or sorted(failed) != sorted(result["failed"]):
            result["errors"].append("pytest 최종 결과와 실패 기록이 일치하지 않습니다")
        if not status and (not complete or collected["status"] != "passed" or collected.get("exitstatus") != 0
                           or result.get("unverified") or not result["population"] or not result["executed"]):
            result["errors"].append("pytest 종료 상태와 최종 결과가 일치하지 않습니다")
        if complete and len(result["errors"]) == before_validation:
            return collected.get("approval_collections", {})
    # Compare the original report first, then keep journal evidence for recheck
    # even when a completed report omitted a required skip.
    result.setdefault("unverified", {}).update(observed)
    result.setdefault("skipped", {}).update(observed)
    if not complete:
        result["related_executed_count"] = None
        for details in result.get("scope_results", {}).values():
            details["executed_count"] = None
        result["failures"] = failures
        result["failed"] = sorted(failed | set(result["failed"]))


def narrow_inventory(inventory: dict, targets: list[str]) -> None:
    """Select only offline files discovered on the staged candidate, never raw pytest arguments."""
    files = set()
    for target in targets:
        name, sep, _ = target.partition("::")
        path = Path(name).as_posix()
        matches = {item for item in inventory["files"]
                   if item == path or (not sep and item.startswith(path + "/"))}
        if not matches:
            inventory["errors"].append(f"실행 가능한 오프라인 앱 검사가 없습니다: {target}")
        files.update(matches)
    inventory["files"] = sorted(files)
    for key in ("omit_ids", "required_ids"):
        inventory[key] = [node for node in inventory.get(key, []) if node.partition("::")[0] in files]
    # Partial collection cannot certify migrations. Exclusions were already applied by discover().
    inventory["approvals"] = {}


def compact_reason(message: str) -> str:
    lines = message.strip().splitlines()
    if not lines:
        return ""
    cause = next((line for line in reversed(lines) if re.match(r"E +[\w.]+:", line)), None)
    cause = cause or next((line for line in lines if line.startswith("E ")), None)
    if lines[0].startswith("collection error "):
        label, _, detail = lines[0].partition(": ")
        reason = cause or (lines[-1] if len(lines) > 1 else detail)
        # Keep both the file and exception within the existing console budget.
        label_budget = max(240 // 2, 240 - len(reason) - 2)
        if len(label) > label_budget:
            prefix = "collection error ..."
            label = prefix + label[-(label_budget - len(prefix)):]
        summary = f"{label}: {reason}"
    else:
        # Preserve the exception even if the first line is a large array.
        summary = " ".join(dict.fromkeys([lines[0], cause or lines[-1]]))
        if len(summary) > 240:
            summary = cause or lines[-1]
    return summary if len(summary) <= 240 else summary[:237] + "..."


def run_candidate(root: Path, run_dir: Path, request: dict, result: dict, runner: ChildRunner) -> int:
    from scripts.verification.pipe_capacity import capacity
    from scripts.verification.regression_candidate import snapshot
    from scripts.verification.regression_inventory import discover
    from scripts.verification.regression_isolation import isolated_command

    workers = int(os.environ.get("VERIFY_WORKER_BUDGET") or max(1, (os.cpu_count() or 2) // 2))
    if request["mode"] == "targeted":
        workers = 1
    if workers < 1:
        raise ValueError("VERIFY_WORKER_BUDGET에는 양의 정수가 필요합니다")
    if workers > 1 and importlib.util.find_spec("xdist") is None:
        workers = 1
    pytest_dir = run_dir / PYTEST_ARTIFACT_DIR
    pytest_request = pytest_dir / "request.json"
    os.environ["VERIFY_WORKER_BUDGET"] = str(workers)
    os.environ["VERIFY_REGRESSION_REQUEST"] = str(pytest_request)
    result["workers"] = workers
    try:
        pipe_bytes = capacity()
    except OSError:
        pipe_bytes = 0
    if 0 < pipe_bytes < 16384:
        print(f"[verify] 경고: 이 기계의 새 파이프가 {pipe_bytes}바이트만 받습니다(평소 16384 이상). "
              "파이프로 말하는 시험이 느려질 수 있습니다.", file=sys.stderr)

    start = time.monotonic()
    # The guardian and xdist workers each add a directory level.
    # Keep Unix socket paths short even with a long TMPDIR.
    temp_parent = "/tmp" if Path("/tmp").is_dir() else None
    targets = tuple(Path(target.partition("::")[0]).as_posix() for target in request.get("targets", ()))
    candidate = snapshot(root, local_only=True) if targets else snapshot(root)
    with candidate as staged, TemporaryDirectory(prefix="v", dir=temp_parent) as temporary:
        result["candidate_setup_seconds"] = time.monotonic() - start
        request.update(candidate=staged.candidate, commit=staged.commit, workers=workers)
        result.update(candidate=staged.candidate, commit=staged.commit)
        if runner.interruption:
            return runner.interruption

        start = time.monotonic()
        inventory = discover(staged.root, targets=targets) if targets else discover(staged.root)
        if request["mode"] == "targeted":
            narrow_inventory(inventory, request["targets"])
        result["inventory_seconds"] = time.monotonic() - start
        request["inventory"] = inventory
        result["required_roots_disabled"] = inventory["required_roots_disabled"]
        if result["required_roots_disabled"]:
            print("[verify] 경고: required_roots: [] 설정으로 필수 경로 점검이 꺼졌습니다.", file=sys.stderr)
        result["incomplete_approvals"] = {
            group: {key: report[key] for key in ("state", "effective", "reason", "diagnostics")}
            for group, report in inventory.get("approvals", {}).items()
            if report["state"] in {"pending", "approved"} and report["effective"] == "original"
        }
        write_json(run_dir / "request.json", request)
        separate = Counter(entry["category"] for entry in inventory["separate"])
        if separate:
            print(f"[verify] 별도 분류 {sum(separate.values())}건, 경로·사유·실행법은 request.json에 기록")
        if inventory["errors"] or not inventory["files"]:
            result["errors"].extend(inventory["errors"] or ["앱 회귀 검사 파일이 없습니다"])
            return 1
        write_json(pytest_request, request)

        checks, regression = pytest_commands(staged.root, workers)
        if request["mode"] == "targeted":
            checks = []
        temp = Path(temporary).resolve()
        guardian = staged.root / "scripts/verification/process_guardian.py"
        start = time.monotonic()
        for index, command in enumerate(checks):
            runner.log = run_dir / f"common-{index}.log"
            isolated, environment = isolated_command(command, root=staged.root, output=pytest_dir,
                                                       cache=staged.cache, temp=temp)
            status = runner.run(isolated, root=staged.root, env=environment, temp=temp, guardian=guardian)
            if status:
                result["errors"].append(f"공통 점검 종료 {status}: {' '.join(command)}")
                return status
            runner.log = None
        result["common_checks_seconds"] = time.monotonic() - start

        isolated, environment = isolated_command(regression, root=staged.root, output=pytest_dir,
                                                   cache=staged.cache, temp=temp)
        result["execution_count_complete"] = False
        runner.log = run_dir / "pytest.log"
        status = runner.run(isolated, root=staged.root, env=environment, temp=temp, guardian=guardian)
        if not status:
            runner.log = None
        proofs = collect_pytest_result(pytest_dir, request, result, status)

        try:
            staged.verify()
        except ValueError as exc:
            result["errors"].append(str(exc))
        else:
            result["approval_collections"] = proofs or {}
        if status:
            result["errors"].append(f"pytest/실행 보호기 종료 {status}")
        return status or bool(result["errors"] or result["failed"])


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    start = time.monotonic()
    root = Path.cwd().resolve()
    output = Path(os.environ.get("VERIFY_REGRESSION_OUTPUT_DIR") or
                  Path.home() / ".local/share/codex-template/verification").expanduser().resolve()
    date = datetime.now().astimezone().date().isoformat()
    run_dir = output / date / secrets.token_hex(8)
    run_dir.mkdir(mode=0o700, parents=True)
    print(f"[verify] run_dir={run_dir}", flush=True)

    request = {
        "mode": args.mode, "scopes": args.scopes, "seed": secrets.randbits(64),
        "inventory": None, "candidate": None, "previous": None,
    }
    result = {
        "mode": args.mode, "scopes": args.scopes, "seed": request["seed"], "candidate": None,
        "previous": None, "population": [], "selected": [], "executed": [], "failed": [],
        "skipped": {}, "unverified": {}, "collection_skipped": {},
        "approval_collections": {}, "errors": [], "scope_results": {},
        "collection_seconds": None, "execution_seconds": None, "selection_mode": args.mode,
        "status": "running", "exitstatus": None, "execution_count_complete": True,
    }
    if args.focus:
        request["targets"] = result["targets"] = args.focus
    write_json(run_dir / "result.json", result)
    write_json(run_dir / "request.json", request)
    runner = ChildRunner()
    status = 1
    with runner.handle_signals():
        try:
            pytest_dir = run_dir / PYTEST_ARTIFACT_DIR
            pytest_dir.mkdir(mode=0o700)
            previous_value = args.replay or args.recheck
            if previous_value is not None:
                previous = previous_result(previous_value, output)
                prior = read_parent_result(previous)
                # The child can read the local copy. Keep the original link in the final result.
                local_previous = pytest_dir / "previous.json"
                write_json(local_previous, prior)
                request.update(previous=str(local_previous), previous_source=str(previous))
                result["previous"] = str(previous)
                if args.replay:
                    request.update(seed=prior["seed"], scopes=prior["scopes"])
                    result.update(seed=prior["seed"], scopes=prior["scopes"])
            status = run_candidate(root, run_dir, request, result, runner)
        except (ImportError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            result["errors"].append(str(exc))
        status = runner.interruption or status
        if status == 3:
            result["errors"].append("하위 검사 실행 오류 (종료 3)")
        if status and result["status"] == "running" and not result["errors"]:
            result["errors"].append(f"회귀 검사가 완료되지 않았습니다 (종료 {status})")
        result.update(parent_final=True, status="failed" if status else "passed", exitstatus=int(status),
                      elapsed_seconds=time.monotonic() - start)
        try:
            write_json(run_dir / "result.json", result)
        except OSError as exc:
            print(f"[verify] 최종 결과를 기록할 수 없습니다: {exc}", file=sys.stderr)
            return int(status or 1)

    complete = result["execution_count_complete"]
    unknown = "중단으로 실행 수 미확정"
    if result.get("scope_results"):
        related = (f"{result.get('related_count', 0)}건 중 {result.get('related_executed_count', 0)}건 실행"
                   if complete else unknown)
        print(f"[verify] 관련 검사 {related}")
        for scope, details in result["scope_results"].items():
            executed = f"실행 {details['executed_count']}건" if complete else unknown
            print(f"[verify] {scope}: 수집 {details['collected_count']}건, {executed}")
    total = f"executed={len(result['executed'])}" if complete else unknown
    for group, report in result.get("incomplete_approvals", {}).items():
        state = "승인 대기" if report["state"] == "pending" else "승인 후 이관·증빙 확인 필요"
        print(f"[verify] {group} 제외 미완료 ({state}, 원본 유지) — {report['reason']}")
        for diagnostic in report["diagnostics"]:
            print(f"[verify] {group} {diagnostic}")
    for failure in result.get("failures", [])[:5]:
        print(f"[verify] {failure['id']} ({failure['phase']}): {compact_reason(failure['reason'])}", file=sys.stderr)
    collection_error = any(error.startswith("collection error ") for error in result["errors"])
    try:
        if status and not result.get("failures") and not collection_error and runner.log and runner.log.is_file():
            with runner.log.open(encoding="utf-8", errors="replace") as stream:
                reason = ""
                for line in stream:
                    if line.startswith(("[guardian] spawned ", "[guardian] readiness observed ",
                                        "[guardian] cleanup started ", "[guardian] removed left-over ",
                                        "[guardian] exiting status=")):
                        continue
                    if (line.startswith(("E ", "ERROR ", "FAILED ", "fatal:", "error:"))
                            or "Error:" in line or re.search(r":\d+: (?!in )", line)
                            or (line.startswith("[guardian]") and "timeout expired" in line)):
                        reason = line.strip()
                        break
                    if re.search(r":\d+: in ", line):
                        continue
                    if not reason and line.strip() and "%" not in line and not line.startswith(("=", ".", "_")):
                        reason = line.strip()
            if reason:
                print(f"[verify] {runner.log.name}: {compact_reason(reason)}", file=sys.stderr)
    except OSError as exc:
        print(f"[verify] 실패 요약을 읽을 수 없습니다 ({runner.log}): {exc}", file=sys.stderr)
    errors = result["errors"]
    for error in (errors if len(errors) <= 7 else [*errors[:5], "… result.json", *errors[-2:]]):
        print(f"[verify] {compact_reason(error)}", file=sys.stderr)
    print(f"[verify] mode={args.mode} status={result['status']} population={len(result['population'])} "
          f"selected={len(result['selected'])} {total} "
          f"skipped={len(result['skipped'])} failed={len(result['failed'])} "
          f"allowed_skipped={len(result['skipped'].keys() - result['unverified'].keys())} "
          f"unverified={len(result['unverified'])} "
          f"elapsed={result['elapsed_seconds']:.2f}s exit={int(status)}", flush=True)
    return int(status)


def release_registration() -> None:
    # An ended run must disappear immediately; young unlocked entries otherwise count as starting.
    filename = os.environ.get("VERIFY_REGRESSION_RUN_FILE")
    if filename:
        from scripts.verification.regression_runs import unlink_registration

        with suppress(FileNotFoundError):
            unlink_registration(Path(filename), 9)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    finally:
        release_registration()
