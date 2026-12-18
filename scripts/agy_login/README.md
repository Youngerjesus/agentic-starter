# agy login guard

This Python utility protects the shared macOS Keychain login when a tool runs `agy` with a temporary home directory. If a Keychain update fails, `agy` may save a token to a file and then remove its Keychain entry. The guard places nonempty directories at known fallback token paths so that file writes fail before the entry can be removed.

## Usage

The [implementation](./__init__.py) uses the Python standard library. Callers build the command and environment, manage the temporary home, and decide when to retry. Use the normal interactive login flow when a person needs to sign in.

| Caller task | API |
| --- | --- |
| Prepare a temporary home | Use `make_login_home(home, real_home=...)` or call `block_token_files(home, real_home=...)` on an existing directory. Both preserve the unified login marker when present. |
| Restrict token writes | Include `token_write_rules(home)` in the sandbox profile. Keep token directories nonempty. |
| Launch a noninteractive process | `run(argv, timeout=..., env=...)` closes stdin and starts a new session. A custom `start` function must also create a new session. On timeout the guard stops the process group, collects available output for a bounded time, and raises `subprocess.TimeoutExpired`. |
| Set the print timeout | `with_default_print_timeout(args)` supplies `--print-timeout=1800s` when absent. `print_timeout_seconds(args)` returns `None` for duplicate or unparseable values. |
| Classify failures | Apply `is_auth_failure(stderr)` and `auth_line(stderr)` to full stderr. Check `is_usage_limit(text)` separately. |
| Save diagnostics | `run` returns raw output. Use `mask_secrets(text)` before sharing it. Before removing the home, call `keep_login_evidence(home, folder, label=...)` with a non-sensitive label to preserve recognized login events. |

## Retry policy

After authentication fails, pause regular calls and notify `LoginWait(interval_seconds)` with `failed(at)`. When `probe_due(at)` returns true, call `probe_started(at)`, send `PROBE_PROMPT` through the usual execution path, then call `probe_ended(passed)`. Success resumes regular calls. Failure starts a new waiting interval. The caller supplies the clock, serializes probes, sets a timeout, and decides whether each probe succeeded.

## Offline tests

Run `python3 -m pytest -q tests/agy_login` from the repository root. The [tests](../../tests/agy_login/test_agy_login_guard.py) cover temporary homes, redaction, login evidence, process cleanup, and probe intervals.
