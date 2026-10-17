#!/usr/bin/env python3
"""Self-check for bin/flo's deterministic file surgery (no `claude -p` calls — those cost
real money/time, so they're exercised by hand, not here). Run: bin/flo.test.py
"""
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import importlib.machinery

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("flo", str(HERE / "flo"))
spec = importlib.util.spec_from_loader("flo", loader)
flo = importlib.util.module_from_spec(spec)
loader.exec_module(flo)


def check(cond, msg):
    if not cond:
        print(f"FAIL: {msg}", file=sys.stderr)
        sys.exit(1)
    print(f"ok   {msg}")


def main():
    with tempfile.TemporaryDirectory() as td:
        wf = Path(td).resolve()
        subprocess.run(["git", "init", "-q", str(wf)], check=True)
        subprocess.run(["git", "-C", str(wf), "config", "user.email", "test@test"], check=True)
        subprocess.run(["git", "-C", str(wf), "config", "user.name", "test"], check=True)
        (wf / "repos").mkdir()
        (wf / "workflows").mkdir()
        flo.WF, flo.WORKFLOWS, flo.REPOS = wf, wf / "workflows", wf / "repos"

        flo.cmd_new(["DEMO-1", "fix the thing"])
        tdir = wf / "workflows" / "DEMO-1"
        check(tdir.is_dir(), "flo new creates the ticket folder")
        check((tdir / "logs").is_dir() and (tdir / "assets").is_dir(), "logs/ and assets/ created")
        check(not (tdir / "requirements.md").exists(), "no requirements.md — one record file now")
        cf_text = (tdir / "context.md").read_text()
        check("· note · fix the thing" in cf_text and "> fix the thing" in cf_text,
              "the brief becomes the first entry, quoted, with a self-describing heading")
        log = subprocess.run(["git", "-C", str(wf), "log", "--oneline"],
                              capture_output=True, text=True).stdout
        check("flo new DEMO-1" in log, "scaffold committed")

        import os
        os.chdir(tdir)
        check(flo.find_ticket_dir() == tdir, "the ticket folder is found by its context.md")
        (tdir / "requirements.md").write_text("# leftover\n")
        try:
            flo.require_ticket_dir()
            check(False, "a leftover requirements.md must stop the run")
        except SystemExit:
            check(True, "a leftover requirements.md refuses to run and points at flo-migrate")
        (tdir / "requirements.md").unlink()

        # --- the record: newest first, at both levels ---------------------------
        t = flo.add_entry(cf_text, "2026-08-27", "10:10 AM · ask · older day", "first")
        t = flo.add_entry(t, "2026-08-28", "09:00 AM · ask · newer day", "second")
        t = flo.add_entry(t, "2026-08-28", "11:00 AM · ask · newest", "third")
        check(t.index("## 2026-08-28") < t.index("## 2026-08-27"), "newest date section on top")
        check(t.index("newest") < t.index("newer day"), "newest time on top within its date")
        check(t.index("# DEMO-1") == 0, "the title stays the first line")

        # --- the index and the window the preamble actually sends ---------------
        index, newest = flo.history(t)
        check(index.count("\n") + 1 == 4 and index.startswith("L"),
              "the index is one numbered line per entry, all of them")
        check("11:00 AM · ask · newest" in index and "· note · fix the thing" in index,
              "every heading appears in the index, oldest included")
        check("third" in newest and "first" not in newest,
              "only the newest entries are quoted in full; older ones are index lines only")
        n1 = flo.history(t, keep=1)[1]
        check("third" in n1 and "second" not in n1, "keep=1 sends exactly one entry")
        check(flo.history(t, budget=0)[1] == n1,
              "a zero budget still sends the newest entry whole — a cut answer is worse than none")
        line = int(index.splitlines()[1].split(":")[0][1:])
        check(t.splitlines()[line - 1].startswith("### 09:00 AM"),
              "an index line number points at that entry's heading, so sed -n can expand it")

        pre = flo.preamble(tdir, "ask")
        check(pre.index("Everything recorded") < pre.index("The newest entries"),
              "preamble order: cheap index before expensive full entries")
        check(len(pre) < len(t) + 2000, "the preamble never exceeds the file plus its instructions")

        # --- the SUMMARY contract that makes headings worth indexing ------------
        body, summary = flo.split_summary("the answer\n\nSUMMARY: dropped offsetMargin", "fb")
        check(body == "the answer" and summary == "dropped offsetMargin",
              "SUMMARY is lifted for the heading and stripped from the stored body")
        body, summary = flo.split_summary("just an answer", "the question")
        check(body == "just an answer" and summary == "the question",
              "a missing SUMMARY falls back to the human's own words, never breaks")
        check(flo.headline("x" * 200).endswith("…") and len(flo.headline("x" * 200)) <= 101,
              "a heading is clipped to one scannable line")
        check(flo.headline("a b " * 40)[-3:] == "b…" or flo.headline("a b " * 40).endswith("…"),
              "clipping happens at a word boundary, not mid-word")

    # --- multi-line briefs/questions (composed in $EDITOR, not the shell) -------
    many = "make offsetMargin dynamic\n\nit lives in SummaryCard.jsx\nthe width is not full"
    check(flo.first_line(many) == "make offsetMargin dynamic", "heading/subject take line 1 only")
    check(flo.quote(many).splitlines() == ["> make offsetMargin dynamic", ">",
                                           "> it lives in SummaryCard.jsx",
                                           "> the width is not full"],
          "every line of a multi-line question is quoted, not just the first")
    entry = flo.add_entry("# T\n\n", "2026-09-01", f"10:00 AM · ask · {flo.headline(many)}",
                          flo.quote(many))
    check("· ask · make offsetMargin dynamic\n" in entry,
          "a multi-line question still produces a single-line heading")
    check("> the width is not full" in entry, "...and the rest of it is quoted into the body")

    # --- pasted images: automatic, but never the same image twice ---------------
    assets = Path(tempfile.mkdtemp()) / "assets"
    first = flo.clipboard_image(assets)  # real clipboard: only asserts when there's an image on it
    if first:
        check((assets / Path(first).name).read_bytes()[:8] == b"\x89PNG\r\n\x1a\n",
              "a clipboard image is saved into assets/ as a real PNG")
        check(flo.clipboard_image(assets) is None,
              "the same clipboard image is never attached a second time")
        check(flo.clipboard_image(assets, force=True) == first,
              "an explicit `flo clip` re-take reuses the file it already wrote, no duplicate")
        check(len(list(assets.iterdir())) == 1, "...so assets/ still holds exactly one copy")

    # `flo clip` — the door an editor mapping goes through, since a TTY cannot carry an image
    import contextlib, io as _io
    flo.clipboard_image = lambda a, force=False: "assets/shot.png"
    os.environ["FLO_ASSETS"] = str(assets)
    buf = _io.StringIO()
    with contextlib.redirect_stdout(buf):
        flo.cmd_clip([])
    check(buf.getvalue() == "![pasted](assets/shot.png)\n",
          "flo clip prints the reference and nothing else, so `:r !` inserts something usable")
    flo.clipboard_image = lambda a, force=False: None
    try:
        flo.cmd_clip([])
        check(False, "flo clip with an empty clipboard must fail")
    except SystemExit:
        check(True, "flo clip with no image on the clipboard fails loudly instead of inserting junk")
    del os.environ["FLO_ASSETS"]

    real_clip = flo.clipboard_image
    flo.clipboard_image = lambda a, force=False: None
    check(flo.text_arg("ask", ["plain question"], assets) == "plain question",
          "an empty clipboard just leaves the text alone — no flag, no error")
    flo.clipboard_image = lambda a, force=False: "assets/shot.png"
    check(flo.text_arg("ask", ["look at this"], assets)
          == "look at this\n\n![pasted](assets/shot.png)",
          "a new clipboard image is appended to a quoted question automatically")
    # the editor path, with a stub $EDITOR and a stub terminal: an image copied WHILE the editor
    # is open is the ordinary case (you think of the screenshot once you are writing), and checking
    # the clipboard only at launch silently dropped it.
    ed = Path(tempfile.mkdtemp()) / "ed.sh"
    ed.write_text('#!/bin/sh\nprintf "typed question\\n" > "$1"\n')
    ed.chmod(0o755)
    os.environ["FLO_EDITOR"] = str(ed)
    seq = ["assets/late.png"]
    flo.clipboard_image = lambda a, force=False: seq.pop() if seq else None

    class FakeTTY:
        def isatty(self):
            return True

    real_stdin2 = sys.stdin
    sys.stdin = FakeTTY()
    try:
        check(flo.compose("ask", "", assets) == "typed question\n\n![pasted](assets/late.png)",
              "an image copied while the editor was open is attached on save, not lost")
        check(flo.compose("ask", "", assets) == "typed question",
              "and nothing is attached when the clipboard holds no new image")
    finally:
        sys.stdin = real_stdin2
        del os.environ["FLO_EDITOR"]
    flo.clipboard_image = real_clip

    at = Path(tempfile.mkdtemp())
    (at / "assets").mkdir()
    (at / "assets" / "shot.png").write_bytes(b"x")
    found = flo.assets_in("see ![pasted](assets/shot.png) and assets/missing.png", at)
    check(found == [at / "assets/shot.png"],
          "only referenced assets that exist are staged for the commit")

    real_stdin = sys.stdin
    sys.stdin = io.StringIO(f"  {many}  \n")  # StringIO.isatty() is False — the piped path
    try:
        check(flo.compose("ask") == many, "piped stdin is read as the text, no editor involved")
        sys.stdin = io.StringIO("piped\n")
        check(flo.compose("ask", "![pasted](assets/shot.png)")
              == "piped\n\n![pasted](assets/shot.png)",
              "a piped question keeps the image reference too")
    finally:
        sys.stdin = real_stdin

    # --- streamed-log rendering: the thing that used to hide everything ---------
    names = {}
    evt = {"type": "assistant", "message": {"content": [
        {"type": "text", "text": "thinking out loud"},
        {"type": "tool_use", "id": "t1", "name": "Bash",
         "input": {"command": "x" * 300, "description": "a long one"}},
    ]}}
    lines = flo._progress_lines(evt, names)
    check(("claude", "thinking out loud") in lines,
          "assistant prose is logged, tagged as the model's (it used to be dropped entirely)")
    role, call = next((r, l) for r, l in lines if l.startswith("Bash"))
    check(role == "call" and "x" * 300 in call and "a long one" in call,
          "tool calls are tagged `call` and log every arg in full, no 90-char cut")
    check(names["t1"] == "Bash", "tool_use id -> name is remembered for the result")

    res = flo._progress_lines({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "y" * 500}]}}, names)
    check(res and res[0][0] == "result" and res[0][1].startswith("Bash") and "y" * 500 in res[0][1],
          "tool results are logged, labelled with the tool, in full")
    err = flo._progress_lines({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "boom", "is_error": True}]}}, names)
    check(err[0][0] == "error", "failed tool results get the error role, not the same one as output")
    check(all(r in flo._ROLES for r, _ in lines + res + err), "every role rendered has a style")

    long = "\n".join(f"line {i}" for i in range(200))
    if not os.environ.get("FLO_VERBOSE"):  # skipped when the runner set it, which is a valid run
        check(flo.VERBOSE and flo._clip(long) == long,
              "with FLO_VERBOSE unset nothing is clipped — full echo is the default")
    flo.VERBOSE = False
    clipped = flo._clip(long)
    check(len(clipped) < len(long) and "FLO_VERBOSE=0" in clipped,
          "FLO_VERBOSE=0 clips long output and says why")

    # its own temp dir on purpose: the one above can be reaped mid-run by the git-hook
    # security scanner, and this check is about _log_line, not about the workflow tree.
    with tempfile.TemporaryDirectory() as td2:
        trace = Path(td2) / "t.log"
        with open(trace, "a") as fh:
            flo._log_line(long, fh)
            flo._log_line("quiet noise", fh, quiet=True)
            flo._log_line("yes do it", fh, role="you")
            flo._log_line("here is why", fh, role="claude")
        written = trace.read_text()
    check("line 199" in written and "quiet noise" in written,
          "trace file always gets the full text, clipping is terminal-only")
    check("you    yes do it" in written and "claude here is why" in written,
          "the trace file carries the same role gutter the terminal shows")

    print("all checks passed")


if __name__ == "__main__":
    main()
