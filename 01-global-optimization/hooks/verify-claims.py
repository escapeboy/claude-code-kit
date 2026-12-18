#!/usr/bin/env python3
"""Stop — when a reply admits it did not check something, send Claude back once to check it.

Why: "verify, don't assume" in CLAUDE.md did not stop replies that end with
"I didn't check X" when X was one read-only command away. The hook asks for the
check, never for a rewording: a hook that only punished the words would teach
the model to hide the uncertainty.

Rules:
  1. First-person admission or an offer to check ("I can check it if you want")
     -> one return per reply. Hedges such as "probably" do not count; code,
     quotes and blockquotes are ignored.
  2. "Done/fixed/works" after a code edit with no check since -> log only.

Only conversations with a person are sent back (terminal, desktop, IDE, Remote
Control). Automated runs (`claude -p`, SDK) are logged: there "I didn't test
this" is often a verifier's honest note, and an extra turn may break its output
format. While a background task runs the hook only logs, because the check may be
what is still running.

Log: ~/.claude/hooks/verify-claims.log.jsonl (local, short excerpts of replies).
A "followup" line records which tools ran after a return, so you can see whether
returns lead to real checks.

CLAUDE_VERIFY_CLAIMS=log never sends back, =off disables the hook.
Patterns are English and Bulgarian; add your language to ADMISSION, NEGATED, DONE.
Fails open: on any error the turn ends normally.
"""

import json
import os
import re
import subprocess
import sys
import time

LOG = os.environ.get("CLAUDE_VERIFY_CLAIMS_LOG") or os.path.expanduser(
    "~/.claude/hooks/verify-claims.log.jsonl")
TAIL = 2 * 1024 * 1024

BG_FILLER = r"(?:(?:го|я|ги|още|все още|лично|сам|изрично|реално) ){0,3}"
BG_CHECK = r"(?:провер|потвърд|проверява|тества|пробва)"
ADMISSION = re.compile(
    r"\bI(?: have|'ve)? ?(?:haven't|have not|didn't|did not|not)(?: \w+ly| yet)? "
    r"(?:verif(?:y|ied)|check(?:ed)?|test(?:ed)?|confirm(?:ed)?)\b"
    r"|(?<!should )(?<!can )(?<!if )(?<!when )\bI(?: assume|'m assuming| am assuming)\b"
    r"|\bI can (?:check|verify|confirm)\b[^.\n]{0,60}\bif you(?:'d)? (?:want|like)\b"
    r"|\bif you(?:'d)? (?:want|like),? I can (?:check|verify|confirm)\b"
    r"|\b(?:do you )?want me to (?:check|verify|confirm)\b"
    r"|\bне " + BG_FILLER + r"(?:съм|сме) " + BG_FILLER + BG_CHECK + r"(?:ил|ила|или|л|ла|ли)\b"
    r"|\bне " + BG_FILLER + BG_CHECK + r"(?:их|ихме|х|хме)\b"
    r"|\bпредполагам(?:е)?\b"
    r"|\bмога да (?:(?:го|я|ги) )?проверя\b[^.\n]{0,60}\bако (?:искаш|искате|кажеш)\b"
    r"|\bако (?:искаш|искате),? (?:мога да|ще) (?:(?:го|я|ги) )?проверя\b"
    r"|\b(?:искаш|искате) ли да (?:(?:го|я|ги) )?проверя\b"
    r"|\bда (?:(?:го|я|ги) )?проверя ли\b",
    re.IGNORECASE)
NEGATED = re.compile(
    r"\b(?:не|няма|без|вместо|преди)(?: (?:бива|искам|трябва|мога))?(?: да)?(?: само)?"
    r"(?: (?:го|я|ги))? предполагам(?:е)?\b", re.IGNORECASE)
DONE = re.compile(
    r"(?<!not )(?<!не )\b(?:done|fixed|works|working now|готово|готова|поправих|поправено|оправих|оправено|работи)\b",
    re.IGNORECASE)

# Fences only at line start; a `"` after a digit is an inch mark, not an opening quote.
NOT_PROSE = re.compile(
    r"^[ \t]*(```|~~~).*?(?:^[ \t]*\1|\Z)|`[^`\n]*`|^[ \t]*>[^\n]*"
    r"|„[^“”\"\n]{0,400}[“”\"]|“[^”\n]{0,400}”|«[^»\n]{0,400}»|(?<!\d)\"[^\"\n]{0,400}\"",
    re.DOTALL | re.MULTILINE)

EDIT_TOOL = re.compile(
    r"^(?:Edit|Write|MultiEdit|NotebookEdit)$"
    r"|__(?:replace_\w+|insert_(?:after|before)_symbol|rename_symbol|create_text_file)$")
NOT_A_CHECK = re.compile(r"^(?:Read|Grep|Glob|Todo\w+|Task\w*|ToolSearch|Skill|AskUserQuestion)$")
GIT_ONLY = re.compile(r"^\s*git [^&;|\n]*$")
DOCS = re.compile(r"\.(?:md|mdx|txt|rst)$", re.IGNORECASE)

FEEDBACK = (
    "Your reply says you did not check something: «{quote}».\n"
    "If you can settle it now with a read-only check (read a file, query, list, "
    "fetch, run an existing test), do it. Cover every such point in the reply, not only this one.\n"
    "Then add only what you found, and correct the reply where it was wrong. Do not repeat the rest.\n"
    "If a point cannot be checked from here, say in one line what is missing (access, "
    "a device, a decision by the user).\n"
    "Do not just drop or reword the caveat. This is not permission for anything that "
    "changes state: no deploys, writes to shared systems, messages or deletions.\n"
    "Answer in the language of the conversation.")


def blank(match):
    return " " * len(match.group())


def prose(text):
    """Text with code and quotes blanked out; positions stay those of the original."""
    return NOT_PROSE.sub(blank, text.replace("’", "'"))


def excerpt(text, match, before=80, after=160):
    return " ".join(text[max(0, match.start() - before):match.end() + after].split())


def find_admission(message):
    match = ADMISSION.search(NEGATED.sub(blank, prose(message)))
    return excerpt(message, match) if match else None


def ancestors(pid):
    """Command lines of `pid` and its parents, nearest first."""
    for _ in range(8):
        out = subprocess.run(["ps", "-o", "ppid=,args=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=2).stdout.split(None, 1)
        if len(out) < 2:
            return
        yield out[1].strip()
        pid = out[0]


def remote_control(commands):
    """Is the nearest `claude` process a Remote Control child?"""
    for command in commands:
        program = command.split(None, 1)[0]
        if os.path.basename(program) == "claude" or "/claude/versions/" in program:
            return " --sdk-url " in command
    return False


def mode(env):
    """'person' when someone is in the conversation, else 'automated'."""
    entry = env.get("CLAUDE_CODE_ENTRYPOINT", "")
    if entry == "cli":
        return "person"
    if entry and not entry.startswith("sdk"):
        # Desktop, IDE. `claude -p` started from one keeps its entrypoint, but is unattended.
        return "automated" if env.get("CLAUDE_CODE_SESSION_ATTENDED") == "0" else "person"
    # A Remote Control child also reports `sdk-cli`. Its env marker is inherited by any
    # `claude -p` started inside it, so the process tree decides.
    if env.get("CLAUDE_CODE_ENVIRONMENT_KIND") == "bridge" and remote_control(ancestors(os.getppid())):
        return "person"
    return "automated"


def records(path, start=None):
    """Transcript records from byte `start`, or from the last TAIL bytes."""
    with open(path, "rb") as fh:
        size = fh.seek(0, os.SEEK_END)
        fh.seek(start if start is not None else max(0, size - TAIL))
        for line in fh:
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and not rec.get("isSidechain"):
                yield rec


def blocks(rec):
    content = (rec.get("message") or {}).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def tool_calls(recs):
    """Tool calls since the last message typed by the user."""
    calls = []
    for rec in recs:
        kinds = {b.get("type") for b in blocks(rec)}
        if rec.get("type") == "user" and not rec.get("isMeta") and "text" in kinds and "tool_result" not in kinds:
            calls = []
        elif rec.get("type") == "assistant":
            calls += [(b.get("name", ""), b.get("input") or {}) for b in blocks(rec) if b.get("type") == "tool_use"]
    return calls


def unchecked_edit(calls):
    """File of the last code edit when nothing that could check it ran afterwards."""
    edited = None
    for name, args in calls:
        if EDIT_TOOL.search(name):
            path = str(args.get("file_path") or args.get("relative_path") or args.get("notebook_path") or "")
            if not DOCS.search(path):
                edited = path or name
        elif NOT_A_CHECK.match(name) or (name == "Bash" and GIT_ONLY.match(str(args.get("command", "")))):
            continue
        else:
            edited = None
    return edited


def log(data, **fields):
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "session": data.get("session_id"),
             "prompt": data.get("prompt_id"), "cwd": data.get("cwd"), **fields}
    fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def last_entry(session):
    try:
        with open(LOG, "rb") as fh:
            fh.seek(max(0, fh.seek(0, os.SEEK_END) - 256 * 1024))
            lines = fh.read().splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("session") == session:
            return entry
    return None


def main():
    switch = os.environ.get("CLAUDE_VERIFY_CLAIMS", "on").lower()
    if switch == "off":
        return
    data = json.load(sys.stdin)
    message = data.get("last_assistant_message") or ""
    transcript = data.get("transcript_path") or ""
    who = mode(os.environ)

    if data.get("stop_hook_active"):
        previous = last_entry(data.get("session_id"))
        if previous and previous.get("action") == "returned" and previous.get("prompt") == data.get("prompt_id"):
            used = [name for name, _ in tool_calls(records(transcript, previous.get("offset", 0)))]
            log(data, rule="admission", action="followup", mode=who, tools=used,
                still_admits=bool(find_admission(message)))
            return

    quote = find_admission(message)
    if quote:
        waiting = bool(data.get("background_tasks"))
        send = who == "person" and not waiting and switch != "log" and not data.get("stop_hook_active")
        offset = os.path.getsize(transcript) if os.path.exists(transcript) else 0
        # Log first: if the log cannot be written there is no return, so no untracked ones.
        log(data, rule="admission", action="returned" if send else "logged", mode=who,
            waiting=waiting, quote=quote, offset=offset)
        if send:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "Stop", "additionalContext": FEEDBACK.format(quote=quote)}}))
        return

    match = DONE.search(prose(message))
    if match and os.path.exists(transcript):
        path = unchecked_edit(tool_calls(records(transcript)))
        if path:
            log(data, rule="done-unchecked", action="logged", mode=who, file=path, quote=excerpt(message, match))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
