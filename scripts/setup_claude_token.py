#!/usr/bin/env python3
"""Create a Claude sign-in token and store it as the repository secret, with nothing to copy or paste.

    python3 scripts/setup_claude_token.py [owner/repo]

What it does:
  1. runs `claude setup-token` (your browser opens; approve there)
  2. reads the token from that command's output
  3. checks the token really works with one tiny request
  4. stores it as CLAUDE_CODE_OAUTH_TOKEN with `gh secret set`

The token is held in memory only and never appears on screen: the sign-in command's own display of
it is replaced with a placeholder. If something goes wrong it shows the sign-in command's
output with any token replaced by <token>, so the problem can be diagnosed safely.
"""
import json
import os
import pty
import re
import select
import shutil
import subprocess
import sys
import tempfile
import termios
import tty

SECRET = "CLAUDE_CODE_OAUTH_TOKEN"
TOKEN = re.compile(r"sk-ant-oat[A-Za-z0-9_-]+")
TOKEN_CHARS = re.compile(r"^[A-Za-z0-9_-]+$")
ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-Z\\-_]")


def clean(raw):
    return ANSI.sub("", raw).replace("\r", "")


def candidates(text):
    """Possible tokens in the output, most complete first. A terminal UI may wrap a token over lines."""
    lines = text.split("\n")
    found = []
    for i, line in enumerate(lines):
        for m in TOKEN.finditer(line):
            single = m.group(0)
            joined = single
            if m.end() == len(line.rstrip()):                  # token runs to the end of the line: it may continue below
                j = i + 1
                while j < len(lines) and lines[j].strip() and TOKEN_CHARS.match(lines[j].strip()):
                    joined += lines[j].strip()
                    j += 1
            for cand in (joined, single):
                if len(cand) >= 60 and cand not in found:
                    found.append(cand)
    found.sort(key=len, reverse=True)
    return found


def redact(text):
    return re.sub(r"sk-ant-[A-Za-z0-9_-]+", "<token>", text)


def works(token):
    """One small request with this token and the same locked-down options the pipeline uses. Returns (ok, message)."""
    env = {k: os.environ[k] for k in ("HOME", "PATH", "USER", "LANG", "TMPDIR") if os.environ.get(k)}
    env[SECRET] = token
    cmd = ["claude", "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
           "--disable-slash-commands", "--no-session-persistence", "--model", "haiku"]
    with tempfile.TemporaryDirectory() as empty:
        try:
            proc = subprocess.run(cmd, input="Reply with the single word OK.", capture_output=True, text=True, cwd=empty, env=env, timeout=180)
        except subprocess.TimeoutExpired:
            return False, "the check timed out"
    out = proc.stdout
    try:
        result = json.loads(out[out.find("{"):out.rfind("}") + 1])
    except ValueError:
        return False, redact((proc.stderr or out).strip())[:300] or "no response"
    if result.get("is_error"):
        return False, redact(str(result.get("result") or result.get("terminal_reason")))[:300]
    return True, ""


class Hider:
    """Passes terminal output through, replacing any token with a placeholder so it is never shown on screen.

    Output arrives in arbitrary pieces, so anything that might be the start of a token is held back
    until the rest arrives.
    """
    START = b"sk-ant-"
    SHOWN = b"<token hidden: it is being stored for you>"
    PATTERN = re.compile(rb"sk-ant-[A-Za-z0-9_-]*")

    def __init__(self):
        self.held = b""

    def feed(self, data):
        buf, out = self.held + data, b""
        while True:
            i = buf.find(self.START)
            if i < 0:
                keep = 0                                   # hold back a possible partial "sk-ant-" at the very end
                for n in range(min(len(self.START) - 1, len(buf)), 0, -1):
                    if buf.endswith(self.START[:n]):
                        keep = n
                        break
                out += buf[:len(buf) - keep]
                self.held = buf[len(buf) - keep:]
                return out
            out += buf[:i]
            m = self.PATTERN.match(buf, i)
            if m.end() == len(buf) and len(buf) - i < 4096:  # the token may not have fully arrived yet
                self.held = buf[i:]
                return out
            out += self.SHOWN
            buf = buf[m.end():]

    def flush(self):
        out = self.PATTERN.sub(self.SHOWN, self.held)
        self.held = b""
        return out


def sign_in():
    """Run `claude setup-token` in a pseudo-terminal, showing it as usual while keeping a copy of its output in memory."""
    chunks = []
    pid, master = pty.fork()
    if pid == 0:
        # A wide terminal keeps the token on one line. The screen may look a little jumbled; that is harmless.
        os.execvp("sh", ["sh", "-c", "stty cols 200 2>/dev/null; exec claude setup-token"])
    stdin_fd, stdout_fd = sys.stdin.fileno(), sys.stdout.fileno()
    saved = None
    try:
        saved = termios.tcgetattr(stdin_fd)
        tty.setraw(stdin_fd)                      # pass keys straight through (Enter, c to copy the link, Ctrl+C)
    except (termios.error, OSError, ValueError):
        saved = None                              # not an interactive terminal (tests)
    watching = [master, stdin_fd]
    hider = Hider()
    try:
        while True:
            ready, _, _ = select.select(watching, [], [])
            if master in ready:
                try:
                    data = os.read(master, 4096)
                except OSError:
                    data = b""
                if not data:                       # the sign-in command has exited
                    break
                chunks.append(data)
                os.write(stdout_fd, hider.feed(data))
            if stdin_fd in ready:
                typed = os.read(stdin_fd, 1024)
                if typed:
                    os.write(master, typed)
                else:
                    watching.remove(stdin_fd)
    finally:
        os.write(stdout_fd, hider.flush())
        if saved is not None:
            termios.tcsetattr(stdin_fd, termios.TCSAFLUSH, saved)
        os.close(master)
        os.waitpid(pid, 0)
    return clean(b"".join(chunks).decode("utf-8", "replace"))


def main():
    repo = sys.argv[1] if len(sys.argv) > 1 else "drabid09/health-check"
    for tool in ("claude", "gh"):
        if not shutil.which(tool):
            print("This needs the `%s` command, which was not found." % tool)
            return 2
    print("Step 1 of 3: signing in. Your browser will open; approve there, then come back here.")
    print("            If it asks you to press Enter or paste a code, do that in this window.")
    print("            The screen may look a little jumbled while it runs; that is fine.\n")
    text = sign_in()

    found = candidates(text)
    if not found:
        print("\nNo token was found in the sign-in output. Here is what it printed, with any token hidden:\n")
        print("\n".join("    " + line for line in redact(text).strip().split("\n")[-25:]))
        print("\nNothing was stored. Send this output to whoever is helping you set this up.")
        return 1

    print("\nStep 2 of 3: checking that the token works...")
    token, last_error = None, ""
    for cand in found:
        ok, last_error = works(cand)
        if ok:
            token = cand
            break
    if token is None:
        print("The token did not work: %s" % (last_error or "unknown reason"))
        print("Nothing was stored. Token lengths seen: %s." % ", ".join(str(len(c)) for c in found))
        return 1

    print("Step 3 of 3: storing it on %s..." % repo)
    proc = subprocess.run(["gh", "secret", "set", SECRET, "--repo", repo], input=token, text=True, capture_output=True)
    if proc.returncode != 0:
        print("GitHub refused: %s" % (proc.stderr or proc.stdout).strip()[:300])
        return 1
    print("\nDone. A working %d-character token is stored as %s on %s." % (len(token), SECRET, repo))
    print("You can close this window. Nothing needs to be copied or kept.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
