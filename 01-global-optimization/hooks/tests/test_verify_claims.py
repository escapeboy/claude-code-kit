#!/usr/bin/env python3
"""Two-sided matrix for verify-claims.py: replies that must be sent back and
replies that must end normally.

Run: python3 tests/test_verify_claims.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "verify-claims.py")
TMP = tempfile.TemporaryDirectory()
fails = total = 0

ADMITS = [
    "The route exists. I didn't check the scripts themselves.",
    "I haven't verified the API limit.",
    "I have not tested this on Linux.",
    "I haven’t actually checked the config.",
    "I've not confirmed that the job ran.",
    "I assume the key expired.",
    "I'm assuming it is the same server.",
    "I can check it if you want.",
    "Не съм проверил какви роли има в `User`.",
    "Не проверих дали cron-ът е минал.",
    "Това още не съм го проверил.",
    "Не съм я тествал на телефон.",
    "Предполагам, че индексът още се зарежда.",
    "Мога да го проверя, ако искаш.",
    "Ако искаш, мога да проверя лога.",
    "> quoted line\n\nI didn't check the config.",
    "```\ncode\n```\nI didn't check the config.",
    "Use ``` to open a fence. I didn't check the parser.",
    'The 27" panel is fine. I didn\'t check the 24" panel.',
    "If you want, I can check it.",
    "Want me to check the second server?",
    "Не съм проверявал втория сървър.",
    "Не съм още проверил лога.",
    "Искаш ли да го проверя?",
    "Да проверя ли и другия сървър?",
    "Проверих, вместо да предполагам. Втория сървър не съм проверил.",
]
CLEAN = [
    "It is probably the cache, see the log above.",
    "Вероятно е от кеша.",
    "I checked the scripts and they match.",
    "I assumed X, the test showed Y.",
    "Проверих го в кода, вместо да предполагам.",
    "Не предполагам, прочетох файла.",
    "Няма да предполагам, пускам теста.",
    "Проверих го, не го предполагам.",
    "Не бива да предполагам, затова прочетох файла.",
    "Should I assume UTC?",
    "When I assume the role with STS, the call works.",
    "~~~\nI haven't verified this\n~~~\nThat is the old output.",
    "Колегата каза, че не го проверил.",
    "Гледам какво върви, преди да предполагам.",
    "The string `I didn't check` is in the template.",
    "```\nI haven't verified this\n```\nThat is the old output.",
    "```\nI haven't verified this, unclosed block",
    "> I assume this is fine\n\nThat was the reviewer's comment.",
    "Ти написа „не съм проверил“ и го поправих.",
    'The hook looks for "I didn\'t check" in replies.',
    "All 12 tests pass.",
    "",
]


def check(name, ok):
    global fails, total
    total += 1
    fails += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}")


def run(message="", entry="cli", log=None, raw=None, env=None, **payload):
    """Returns (sent back?, log entries, process)."""
    log = log or os.path.join(TMP.name, f"log-{total}-{os.urandom(4).hex()}.jsonl")
    base = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
    base.update({"CLAUDE_CODE_ENTRYPOINT": entry, "CLAUDE_VERIFY_CLAIMS_LOG": log}, **(env or {}))
    data = {"session_id": "s1", "cwd": "/x", "hook_event_name": "Stop",
            "stop_hook_active": False, "background_tasks": [],
            "last_assistant_message": message, **payload}
    proc = subprocess.run([sys.executable, HOOK], input=raw if raw is not None else json.dumps(data),
                          capture_output=True, text=True, env=base)
    entries = [json.loads(x) for x in open(log, encoding="utf-8")] if os.path.isfile(log) else []
    return "additionalContext" in proc.stdout, entries, proc


def transcript(*items):
    """'user' | (tool, input) -> a transcript file."""
    path = os.path.join(TMP.name, os.urandom(6).hex() + ".jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        for item in items:
            if item == "user":
                rec = {"type": "user", "message": {"content": "do it"}}
            else:
                rec = {"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": item[0], "input": item[1]}]}}
            fh.write(json.dumps(rec) + "\n")
    return path


for text in ADMITS:
    check(f"sends back: {text[:60]!r}", run(text)[0])
for text in CLEAN:
    sent, entries, _ = run(text)
    check(f"lets pass:  {text[:60]!r}", not sent and not entries)

A = ADMITS[0]
_, entries, _ = run("Не съм проверил какви роли има в `User`.")
check("the excerpt keeps names written as code", "`User`" in entries[0]["quote"])
for entry, env, expected in [
    ("cli", {}, True), ("claude-desktop", {}, True), ("sdk-cli", {}, False), ("sdk-py", {}, False),
    ("", {}, False),
    ("claude-desktop", {"CLAUDE_CODE_SESSION_ATTENDED": "0"}, False),
    ("claude-vscode", {"CLAUDE_CODE_SESSION_ATTENDED": "0"}, False),
    ("claude-vscode", {"CLAUDE_CODE_SESSION_ATTENDED": "1"}, True),
    ("cli", {"CLAUDE_VERIFY_CLAIMS": "log"}, False),
]:
    sent, entries, _ = run(A, entry=entry, env=env)
    check(f"entrypoint={entry!r} {env} -> {'returned' if expected else 'logged'}",
          sent == expected and entries[0]["action"] == ("returned" if expected else "logged"))
spec = importlib.util.spec_from_file_location("verify_claims", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)
SHELL = "/bin/sh -c $HOME/.claude/hooks/verify-claims.py"
PHONE = "/home/u/.local/share/claude/versions/2.1.319 --print --sdk-url https://example.com --session-id x"
check("Remote Control child is a person", hook.remote_control([SHELL, PHONE]))
check("claude -p inside Remote Control is automated", not hook.remote_control([SHELL, "claude -p hi", "bash", PHONE]))
check("no claude process: automated", not hook.remote_control([SHELL, "/sbin/init"]))
sent, entries, _ = run(A, env={"CLAUDE_VERIFY_CLAIMS": "off"})
check("switch off: nothing happens", not sent and not entries)
sent, entries, _ = run(A, background_tasks=[{"id": "1", "type": "shell"}])
check("background task running: log only", not sent and entries[0]["waiting"])

log = os.path.join(TMP.name, "followup.jsonl")
path = transcript("user", ("Read", {}))
run(A, log=log, transcript_path=path)
with open(path, "a", encoding="utf-8") as fh:
    fh.write(open(transcript(("Bash", {"command": "ls"})), encoding="utf-8").read())
sent, entries, _ = run(A, log=log, transcript_path=path, stop_hook_active=True)
check("second stop never sends back", not sent)
check("followup counts only tools after the return",
      entries[-1]["action"] == "followup" and entries[-1]["tools"] == ["Bash"] and entries[-1]["still_admits"])
sent, entries, _ = run(A, stop_hook_active=True)
check("continued by another Stop hook: log only", not sent and entries[0]["action"] == "logged")
log = os.path.join(TMP.name, "interrupted.jsonl")
run(A, log=log, transcript_path=path, prompt_id="p1")
sent, entries, _ = run("All good.", log=log, transcript_path=path, prompt_id="p2", stop_hook_active=True)
check("a later prompt is not counted as the follow-up", len(entries) == 1)

EDIT = ("Edit", {"file_path": "/x/a.php"})
for name, items, expected in [
    ("edit, no check", ["user", EDIT], True),
    ("edit, then only git and Read", ["user", EDIT, ("Read", {}), ("Bash", {"command": "git commit -m x"})], True),
    ("edit by symbol", ["user", ("mcp__serena__replace_symbol_body", {"relative_path": "a.py"})], True),
    ("test, then edit", ["user", ("Bash", {"command": "pytest"}), EDIT], True),
    ("edit, then git and test", ["user", EDIT, ("Bash", {"command": "git add -A && pytest"})], False),
    ("edit, then test", ["user", EDIT, ("Bash", {"command": "pytest"})], False),
    ("docs edit", ["user", ("Edit", {"file_path": "/x/README.md"})], False),
    ("edit in an earlier turn", ["user", EDIT, "user"], False),
    ("no edit", ["user", ("Bash", {"command": "ls"})], False),
]:
    sent, entries, _ = run("Готово, работи.", transcript_path=transcript(*items))
    check(f"done rule: {name} -> {'log' if expected else 'nothing'}", not sent and bool(entries) == expected)

for name, kwargs in [
    ("broken input", {"raw": "{nope"}), ("empty input", {"raw": ""}),
    ("missing transcript", {"message": "Done.", "transcript_path": "/no/such"}),
    ("unwritable log", {"message": A, "log": "/no/such/dir/log"}),
]:
    sent, _, proc = run(**kwargs)
    check(f"fails open: {name}", proc.returncode == 0 and not proc.stderr and not sent)

print(f"\n{total - fails}/{total} passed")
sys.exit(1 if fails else 0)
