"""`neon audit`: SKILL.md read or edited through Bash, and a later run of a skill already loaded in the session."""
from __future__ import annotations

import pytest

from test_finish_audit import (SESSION, at, audit_env, finish_runs, read, start_at, tool, user,  # noqa: F401
                               write_session)

from neon_mode.bashreads import skill_files

X = ".claude/skills/demo/SKILL.md"
OWNER = ("--owner", "claude", "--owner-quote", "go")


@pytest.mark.parametrize("command", [
    f"cat {X}", f"cat /repo/{X}", "cat .codex/skills/demo/SKILL.md", "cat .agents/skills/demo/SKILL.md",
    f"sed -n '1,80p' {X}", f"sed -n '1p;5p' {X}", f"sed -n -e '/a|b/p' {X}", f"sed -ne '1p' {X}",
    f"awk '/a/||/b/' {X}", f"awk -F: '{{print $1; print \"x && y\"}}' {X}", f"awk -f prog.awk {X}",
    f"head -50 {X}", f"tail -n 5 {X}", f"nl -ba {X}", f"less {X}", f"more {X}", f"bat {X}", f"cat \"{X}\"",
    f"/bin/cat {X}", f"cd /repo && head {X}", f"cd /repo; LC_ALL=C env A=b cat {X}", f"git status\ncat {X}",
    f"ls | cat {X} 2>/dev/null | wc -l", f"cat {X} > /tmp/copy", f"cat < {X}", f"cat {X} 2>&1 && echo \"it's\"",
    f"echo start # don't stop\ncat {X}", f"(cat {X})", f"echo \"$(cat {X})\"", f"t=$(cat {X}); echo $t",
    f"for i in 1 2; do cat {X}; done", f"cat a \\\n  {X}", f"cat <<'EOF' > /tmp/n\nit's\nEOF\ncat {X}",
    "cd .claude/skills/demo && cat SKILL.md", f"cat {X}; echo 'unterminated",
    "cd .claude/skills/demo && (cd .. && pwd) && cat SKILL.md", "(cd .claude/skills/demo && cat SKILL.md)",
    "cd .claude/skills/demo && (cat SKILL.md)", "cd .claude/skills && (cd ..; (cd ..)); cat demo/SKILL.md",
    "cd .claude/skills/demo; t=$(cd ..; pwd) && cat SKILL.md", "cd .claude/skills/demo; `cd ..`; cat SKILL.md",
    "cd .claude/skills/demo; echo $(cd ..) $(cat SKILL.md)", "case x in x) cd .claude/skills/demo;; esac; cat SKILL.md",
])
def test_a_bash_read_of_a_skill_text_is_seen_once(command):
    assert skill_files(command, "/repo") == (["demo"], [])


@pytest.mark.parametrize("command", [
    f"git diff {X}", f"git show HEAD:{X} | cat", f"ls {X}", f"wc -l {X}", f"grep -n x {X}", f"pytest {X}",
    f"python3 -c \"open('{X}')\"", f"echo 'cat {X}'", f"echo \"; cat {X}\"", f"# cat {X}", f"cat {X}.bak",
    f"cat <<'EOF'\ncat {X}\nEOF", f"cat > notes.md <<-EOF\n\tcat {X}\n\tEOF", f"cat <<< '{X}'",
    f"sed -n '/x/p; w {X}' other", f"cat notes.md # {X}", "cat .claude/skills/demo/references/a.md", "", "'", "$(", "`",
    "(cd .claude/skills/demo); cat SKILL.md", "(cd .claude/skills/demo); (cat SKILL.md)",
    "cat <<EOF", f"sed '{X}'", f"awk {X}", "cat '", "<", "cat <",
])
def test_what_is_not_a_read_is_not_counted(command):
    assert skill_files(command, "/repo") == ([], [])


@pytest.mark.parametrize("command", [
    f"sed -i '' 's/a/b/' {X}", f"sed -i.bak s/a/b/ {X}", f"sed -Ei s/a/b/ {X}", f"sed --in-place s/a/b/ {X}",
    f"echo x | tee -a {X}", f"echo x > {X}", f"echo x >>{X}", f"cat <<EOF > {X}\nbody\nEOF", f"printf x &> {X}",
])
def test_a_bash_edit_is_an_edit_and_not_a_read(command):
    assert skill_files(command, "/repo") == ([], ["demo"])


def test_a_deeply_nested_command_does_not_crash():
    assert skill_files("$(" * 5000) == ([], [])
    assert skill_files('"$(' * 200) == ([], [])


def bash(command, t):
    return tool("Bash", {"command": command}, t)


def human(text, t, **more):
    return {**user(text, t), "origin": {"kind": "human"}, **more}


def test_audit_counts_a_bash_read_without_a_run_and_matches_one_with_a_run(env):
    audit_env(env)
    write_session(env, [user("go", 0), bash(f"git log; sed -n '1,9p' {X}", 1), bash(f"wc -l {X}", 2), user("ok", 9)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and len(out["failures"]) == 1 and "read demo (root): 실행 기록이 없음" in out["failures"][0]
    run_id = start_at(env, 5, *OWNER)
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and [m["run_id"] for m in out["matched"]] == [run_id], out


def test_audit_excludes_a_bash_read_inside_the_run_or_before_an_edit(env):
    audit_env(env)
    write_session(env, [user("go", 0), bash(f"cat {X}", 1), bash(f"sed -i '' s/a/b/ {X}", 2), bash("cat 'oops", 3)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["counted"] == 0 and len(out["excluded"]) == 1
    start_at(env, 5, *OWNER)
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1), bash(f"cat {X}", 10)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["excluded"][0]["rule"] == "같은 스킬의 열린 실행 안의 읽기"


# --- sequential reuse ------------------------------------------------------------------------------------------------

def two_runs(env, finish_at, second_at):
    audit_env(env)
    first = start_at(env, 5, *OWNER)
    if finish_at is not None:
        finish_runs(env, {first: finish_at})
    return first, start_at(env, second_at, *OWNER)


def audit_with(env, *between, invocation=True):
    opened = [tool("Skill", {"skill": "demo"}, 1)] if invocation else []
    write_session(env, [human("go", 0), *opened, *between, human("bye", 600)])
    return env.neon("audit", "--session", SESSION)


def test_a_second_run_after_a_new_owner_turn_is_accepted(env):
    two_runs(env, 20, 40)
    code, out = audit_with(env, human("한 가지 더", 30))
    assert code == 0 and out["verdict"] == "pass", out


def test_a_message_the_owner_queued_while_a_turn_ran_is_an_owner_turn(env):
    two_runs(env, 20, 40)
    queued = {"type": "attachment", "timestamp": at(30), "isSidechain": False, "attachment": {
        "type": "queued_command", "prompt": "더", "commandMode": "prompt", "origin": {"kind": "human"},
        "humanTurn": True}}
    assert audit_with(env, queued)[0] == 0
    queued["attachment"].update(origin={"kind": "peer"}, humanTurn=False)
    assert audit_with(env, queued)[0] == 1


@pytest.mark.parametrize("record", [
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "done"}]}},
    {"type": "user", "isMeta": True, "message": {"role": "user", "content": "hook text"}},
    {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "summary"}},
    {"type": "user", "isSidechain": True, "message": {"role": "user", "content": "to a subagent"}},
    {"type": "user", "origin": {"kind": "peer"}, "message": {"role": "user", "content": "from a subagent"}},
    {"type": "user", "origin": {"kind": "task-notification"}, "message": {"role": "user", "content": "task ended"}},
    {"type": "user", "message": {"role": "user", "content": "<task-notification>x</task-notification>"}},
    {"type": "user", "message": {"role": "user", "content": "<local-command-stdout>x</local-command-stdout>"}},
    {"type": "user", "message": {"role": "user", "content": "<system-reminder>\nx\n</system-reminder>"}},
    {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": [
        {"type": "text", "text": "<system-reminder>\nx\n</system-reminder>"}]}},
    {"type": "user", "origin": {"kind": "human"}, "message": {"role": "user", "content": "<bash-input>ls</bash-input>"}},
    {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
    {"type": "user", "message": {"role": "user", "content": ""}},
    {"type": "user", "message": "odd"},
], ids=["tool-result", "meta", "compact", "sidechain", "peer", "notification", "tagged", "stdout", "reminder",
        "human-reminder", "terminal", "interrupt", "empty", "odd"])
def test_what_the_owner_did_not_say_is_no_owner_turn(env, record):
    _, second = two_runs(env, 20, 40)
    code, out = audit_with(env, {**record, "timestamp": at(30)})
    assert code == 1 and out["failures"] == [f"run {second} (demo): 이 실행을 연 스킬 호출이 없음"], out


@pytest.mark.parametrize("text", ["plain words", "<system-reminder>x</system-reminder> and then words",
                                  "<command-name>/model</command-name>"])
def test_a_turn_recorded_without_an_origin_counts_when_it_is_the_owners_text(env, text):
    two_runs(env, 20, 40)
    assert audit_with(env, user(text, 30))[0] == 0


@pytest.mark.parametrize("finish_at, second_at, turn_at", [
    (None, 40, 30),  # the first run is not finished
    (50, 40, 30),    # they overlap
    (20, 40, 10),    # the owner spoke only before the first run ended
    (20, 40, 50),    # only after the second one started
    (20, 40, 20),    # not after the end
])
def test_a_second_run_without_its_own_owner_turn_fails(env, finish_at, second_at, turn_at):
    audit_env(env)
    first = start_at(env, 5, *OWNER)
    second = start_at(env, second_at, *OWNER)
    if finish_at is not None:
        finish_runs(env, {first: finish_at})
    code, out = audit_with(env, human("더", turn_at))
    assert code == 1 and out["failures"] == [f"run {second} (demo): 이 실행을 연 스킬 호출이 없음"], out


def test_a_second_run_without_any_invocation_is_still_an_orphan(env):
    first, second = two_runs(env, 20, 40)
    code, out = audit_with(env, human("더", 30), invocation=False)
    assert code == 1 and {f.split()[1] for f in out["failures"]} == {first, second}
    code, out = audit_with(env, human("더", 30), read("inner", 2), invocation=False)  # another skill's invocation
    assert code == 1 and any(second in f for f in out["failures"])


def test_one_owner_turn_allows_one_more_run(env):
    _, second = two_runs(env, 20, 40)
    finish_runs(env, {second: 50})
    third = start_at(env, 55, *OWNER)
    code, out = audit_with(env, human("더", 30))
    assert code == 1 and out["failures"] == [f"run {third} (demo): 이 실행을 연 스킬 호출이 없음"], out
    assert audit_with(env, human("더", 30), human("또", 52))[0] == 0


def test_a_reused_run_still_needs_a_true_mode_basis(env):
    audit_env(env)
    first = start_at(env, 5, *OWNER)
    finish_runs(env, {first: 20})
    lying = start_at(env, 40, "--owner", "claude", "--owner-quote", "이번엔 Claude만")
    code, out = audit_with(env, human("더", 30))
    assert code == 1 and len(out["failures"]) == 1 and f"run {lying}" in out["failures"][0]
    assert "소유자 지정 근거" in out["failures"][0]
