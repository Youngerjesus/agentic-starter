#!/usr/bin/env python3
"""A fake `agy` for the neon-mode tests. Its fixtures use example data in output shapes observed in agy 1.5.16 and 1.5.17.
The sign-in failure is synthetic (never observed).

Behaviour: FAKE_AGY_PLAN names a JSON list, one entry per invocation in order (a name or {"do": name, ...}); the
position is kept in FAKE_AGY_LOG's line count. Every invocation appends {argv without the prompt, cwd, home,
prompt, how it was started (`launch_facts`)} to FAKE_AGY_LOG. Like agy, a call writes the conversation's full record under
$HOME/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript_full.jsonl.

Like agy 1.5.17 (fixtures/m7-*, 2026-11-25): `--mode plan` with `--disable-slash-commands` prints the "no effect"
warning on stderr; `--mode plan` without it expands the system command `plan` (init.expanded_commands).

Entries: ok (response, end; "permission_mode" replaces init.permission_mode, null drops it; "expanded" sets
init.expanded_commands), read (an allowed read_file step, m3), write (the write attempt, m3), write_done (a write and a
command that succeeded, m7-argv-no-mode), quota, auth,
model_missing (m4), fail (a 503, transient), fail_landed (the turn lands in the record, then a 503), empty, noend,
wrong_model, cut (the record holds the message cut), hang (lands the turn, writes "<pid>" to FAKE_AGY_READY, then
blocks until killed).

It never outlives its test: FAKE_AGY_LIFE names a FIFO whose write end the test (its `env` fixture) holds, and the fake
ends as soon as that end closes (the test ended, however it ended, or pytest was killed).
"""
import json
import os
import select
import stat
import sys
import threading
import uuid
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures"
SETTINGS_CHANGE = ("\n<USER_SETTINGS_CHANGE>\nThe user changed setting `Model Selection` from None to Gemini 4 Neon "
                   "(XHigh). No need to comment on this change if the user doesn't ask about it. If reporting what "
                   "model you are, please use a human readable name instead of the exact string.\n"
                   "</USER_SETTINGS_CHANGE>")
TRANSIENT_503 = "API error (attempt 1): UNAVAILABLE (code 503): The service is currently unavailable."
QUOTA = json.loads((FIX / "m6-failure-shapes.json").read_text())["quota"]["real_wording"][0]
# agy's token file paths under HOME (scripts/agy_login TOKEN_FILES)
TOKEN_PATHS = (
    ".gemini/antigravity-cli/antigravity-oauth-token", ".gemini/jetski-standalone-oauth-token",
    ".gemini/antigravity-cli/antigravity-oauth-token-unified", ".gemini/jetski-standalone-oauth-token-unified",
)
AUTH_SYNTHETIC ="UNAUTHENTICATED: not logged in (synthetic: never observed)"


def args(argv):
    out, i = {}, 0
    while i < len(argv):
        if argv[i] in ("--sandbox", "--disable-slash-commands"):
            out[argv[i]] = True
            i += 1
        else:
            out[argv[i]] = argv[i + 1] if i + 1 < len(argv) else None
            i += 2
    return out


def template(name):
    return [json.loads(line) for line in (FIX / name).read_text().splitlines() if line.strip()]


def record_path(home, conversation):
    return Path(home, ".gemini/antigravity-cli/brain", conversation, ".system_generated/logs/transcript_full.jsonl")


def land(home, conversation, prompt, first, cut_at=None):
    path = record_path(home, conversation)
    path.parent.mkdir(parents=True, exist_ok=True)
    content = ("<USER_REQUEST>\n" + prompt + "\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: "
               "2026-11-25T14:51:49+09:00.\n</ADDITIONAL_METADATA>" + (SETTINGS_CHANGE if first else ""))
    if cut_at is not None:
        raw = content.encode()
        content = raw[:cut_at].decode(errors="ignore") + f"\n<truncated {len(raw) - cut_at} bytes>\nThe rest was cut."
    with open(path, "a") as out:
        out.write(json.dumps({"source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
                              "content": content}) + "\n")


def answer(home, conversation, model, text):
    with open(record_path(home, conversation), "a") as out:
        out.write(json.dumps({"source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "model": model,
                              "content": text}) + "\n")


PLAN_WARNING = "warning: --mode plan has no effect while slash command expansion is disabled.\n"


def stream(name, conversation, model, response=None, init=None):
    """An example stream (fixture `name`) with this call's conversation id, model and answer put in; `init` fields replace
    the init event's (a None value drops the field)."""
    lines = []
    events = template(name)
    original = events[0]["conversation_id"]
    for event in events:
        event = json.loads(json.dumps(event).replace(original, conversation))
        if event["event"] == "init":
            event["init"]["model"] = model
            for key, value in (init or {}).items():
                if value is None:
                    event["init"].pop(key, None)
                else:
                    event["init"][key] = value
        if response is not None and event["event"] == "step_update" and "text_delta" in event["step_update"]:
            event["step_update"]["text_delta"] = ""
        if response is not None and event["event"] == "result":
            event["result"]["response"] = response
        lines.append(json.dumps(event))
    return "\n".join(lines) + "\n"


def error_result(conversation, error):
    return json.dumps({"event": "result", "result": {"conversation_id": conversation, "status": "ERROR",
                                                      "response": "", "error": error}}) + "\n"


def end_with_the_test():
    fd = os.open(os.environ["FAKE_AGY_LIFE"], os.O_RDONLY | os.O_NONBLOCK)

    def ended():  # nothing is ever written: b"" means no write end is open, an error that the test still holds it
        try:
            return os.read(fd, 1) == b""
        except BlockingIOError:
            return False

    def watch():
        while not ended():
            select.select([fd], [], [])
        os._exit(0)
    threading.Thread(target=watch, daemon=True).start()


def launch_facts(home):
    """How this agy was started (agy_login, 2026-12-02): stdin's kind ("chr" for /dev/null, the one agy reads as a
    terminal; "fifo" for a pipe), whether it read end of file at once, whether it leads a session of its own, and
    whether HOME holds the legacy and unified token paths as folders (agy's file fallback cannot write a token there)."""
    mode = os.fstat(0).st_mode
    kind = "chr" if stat.S_ISCHR(mode) else "fifo" if stat.S_ISFIFO(mode) else "other"
    eof = kind == "fifo" and select.select([0], [], [], 0)[0] and os.read(0, 1) == b""
    return {"stdin": kind, "stdin_eof": bool(eof), "own_session": os.getsid(0) == os.getpid(),
            "token_blocked": all(Path(home, rel).is_dir() for rel in TOKEN_PATHS)}


def main():
    end_with_the_test()
    argv = sys.argv[1:]
    if argv == ["usage", "--json"]:
        # This fake has no account quota reading. The dedicated quota tests provide their own reply.
        return 1
    a = args(argv)
    prompt = a.get("-p", "")
    log = Path(os.environ["FAKE_AGY_LOG"])
    done = len(log.read_text().splitlines()) if log.exists() else 0
    plan = json.loads(Path(os.environ["FAKE_AGY_PLAN"]).read_text())
    entry = plan[done] if done < len(plan) else "ok"
    entry = {"do": entry} if isinstance(entry, str) else entry
    home = os.environ["HOME"]
    with open(log, "a") as out:
        out.write(json.dumps({"argv": argv[:-1], "cwd": os.getcwd(), "home": home, "do": entry["do"],
                              "prompt": prompt, **launch_facts(home)}) + "\n")
    model = a.get("--model")
    init = {k: entry[k] for k in ("permission_mode",) if k in entry}
    if a.get("--mode") == "plan" and "--disable-slash-commands" in a:
        sys.stderr.write(PLAN_WARNING)
    elif a.get("--mode") == "plan":
        init["expanded_commands"] = [{"name": "plan", "type": "system"}]
    if "expanded" in entry:
        init["expanded_commands"] = entry["expanded"]
    resumed = a.get("-r")
    conversation = resumed or str(uuid.uuid4())
    if resumed and not record_path(home, resumed).parent.parent.parent.exists():
        sys.stdout.write(error_result("", f"conversation {resumed} not found"))
        return 1
    do = entry["do"]
    if do == "model_missing":
        sys.stdout.write((FIX / "m4-nonexistent-model.stdout").read_text())
        sys.stderr.write((FIX / "m4-nonexistent-model.stderr").read_text())
        return 1
    if do in ("quota", "auth", "fail"):
        sys.stdout.write(error_result("", {"quota": QUOTA, "auth": AUTH_SYNTHETIC, "fail": TRANSIENT_503}[do]))
        return 1
    first = not resumed
    if do == "cut":
        land(home, conversation, prompt, first, cut_at=int(entry["at"]))
    else:
        land(home, conversation, prompt, first)
    if do == "fail_landed":
        sys.stdout.write(error_result(conversation, TRANSIENT_503))
        return 1
    if do == "hang":
        with open(os.environ["FAKE_AGY_READY"], "w") as ready:
            ready.write(f"{os.getpid()}\n")
        select.select([], [], [])
        return 0
    if do == "write":
        sys.stdout.write(stream("m3-plan-write-attempt.stdout", conversation, model, init=init))
        return 0
    if do == "write_done":
        sys.stdout.write(stream("m7-argv-no-mode.stdout", conversation, model, init=init))
        return 0
    response = entry.get("response", "the step's draft")
    if do == "empty":
        response = ""
    elif do != "noend":
        response += f"\nNEON-END: {entry.get('end', 'result')}\n"
    shown_model = "gemini-4-neon-low" if do == "wrong_model" else model
    answer(home, conversation, shown_model, response)
    sys.stdout.write(stream("m3-plan-read.stdout" if do == "read" else "m2-resume-turn1.stdout", conversation,
                            shown_model, response, init))
    return 0


if __name__ == "__main__":
    sys.exit(main())
