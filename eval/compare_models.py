#!/usr/bin/env python3
"""Compare models on tasks that are not in your history: the model alone.

    compare_models.py [--questions FILE] [--model M]... [--hosted MODEL] [--out DIR]
    compare_models.py --tally DIR/verdicts.tsv

Runs the real `hint` (the one on PATH) over every question, once per model,
with an empty index, no history and no man pages, so what it prints is the
model's suggestion after hint's own prompt, cleaning and filtering. Each
model answers all questions in turn, so a local model is loaded once.

--model is an Ollama model and may be given more than once (default
qwen2.5-coder:3b). --hosted also runs a hosted Claude model through
anthropic_shim.py; it needs ANTHROPIC_API_KEY.

Writes to DIR (default ./compare-run):
  results.json      every model's printed lines, raw guesses and time per question
  side-by-side.txt  each question, its accepted answers and notes, each model's lines
  verdicts.tsv      question <TAB> model <TAB> verdict <TAB> reason, verdicts blank,
                    for a person to fill in (R right, P partly right, W wrong);
                    an existing verdicts.tsv is never overwritten

Nothing is scored automatically: a different command can do the same task.
--tally prints right / partly / wrong per model from a filled-in verdicts.tsv.
See eval/README.md.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from run_hint import candidate_lines, comment_lines, guesses_from   # noqa: E402

WARM_UP = "list files"


def load_questions(path):
    """[(question, [accepted answers], [notes])]; a '# note: ' line belongs to
    the question below it, and any '#' line right after it continues it."""
    rows, notes = [], []
    with open(path, encoding="utf-8") as f:
        for line in f.read().split("\n"):
            if line.startswith("# note: "):
                notes.append(line[len("# note: "):])
            elif line.startswith("# ") and notes:
                notes[-1] += " " + line[2:]
            elif line.strip() and not line.startswith("#"):
                parts = line.split("\t")
                rows.append((parts[0], [p.strip() for p in parts[1:] if p.strip()], notes))
                notes = []
            elif not line.startswith("#"):
                notes = []
    return rows


def hint_env(scratch, model, host, timeout):
    """hint with nothing of the user's: empty index, history and logs."""
    hist = os.path.join(scratch, "history")
    open(hist, "a").close()
    env = dict(os.environ,
               HINT_MODEL=model, HINT_DEBUG="1", HINT_TIMEOUT=str(timeout),
               HISTFILE=hist,
               HINTDB_DB=os.path.join(scratch, "hint.db"),
               HINTDB_MANDB=os.path.join(scratch, "man.db"),
               HINTDB_SOURCES=os.path.join(scratch, "sources"),
               HINTDB_LOG=os.devnull, HINTDB_ANSWERS=os.devnull, HINTDB_WRONG=os.devnull,
               HINTDB_NO_MAN="1")
    for k in ("HINT_OLLAMA_OPTIONS", "HINT_KEEP_ALIVE", "HINT_THINK", "HINTDB_IGNORE",
              "HINTDB_APROPOS", "HINTDB_MAN", "HINTDB_HELP"):
        env.pop(k, None)
    if host:
        env["OLLAMA_HOST"] = host
    return env


def ask(question, env, cwd, timeout):
    t0 = time.monotonic()
    try:
        p = subprocess.run(["hint"] + question.split(), env=env, cwd=cwd,
                           capture_output=True, text=True, timeout=timeout + 30)
        out, err, rc = p.stdout, p.stderr, p.returncode
    except subprocess.TimeoutExpired:
        out, err, rc = "", "timed out", -1
    secs = time.monotonic() - t0
    errors = [l for l in err.split("\n") if l.startswith("hint: ") and not l.startswith(
        ("hint: request:", "hint: model guesses:", "hint: model thinking:", "hint: not a command"))]
    return {"lines": candidate_lines(out), "comments": comment_lines(out),
            "raw": guesses_from(err), "seconds": round(secs, 2), "exit": rc,
            "errors": errors[:3]}


def start_shim(scratch):
    port_file = os.path.join(scratch, "shim-port")
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "anthropic_shim.py"), port_file])
    for _ in range(100):
        if os.path.exists(port_file):
            with open(port_file) as f:
                return proc, "127.0.0.1:" + f.read().strip()
        time.sleep(0.05)
    proc.kill()
    sys.exit("compare_models: anthropic_shim.py did not start")


def run(args):
    qs = load_questions(args.questions)
    if not qs:
        sys.exit("compare_models: no questions in %s" % args.questions)
    if shutil.which("hint") is None:
        sys.exit("compare_models: hint is not on PATH")
    if args.hosted and not os.environ.get("ANTHROPIC_API_KEY", "").strip():
        sys.exit("compare_models: --hosted needs ANTHROPIC_API_KEY")
    models = [(m, None) for m in (args.model or ["qwen2.5-coder:3b"])]
    if args.hosted:
        models.append((args.hosted, "hosted"))
    os.makedirs(args.out, exist_ok=True)
    results = {q: {"accepted": acc, "notes": notes, "models": {}} for q, acc, notes in qs}
    times = {}
    scratch = tempfile.mkdtemp(prefix="compare-models-")
    shim = None
    try:
        for model, kind in models:
            host = None
            if kind == "hosted":
                shim, host = start_shim(scratch)
            env = hint_env(scratch, model, host, args.timeout)
            w = ask(WARM_UP, env, scratch, args.timeout)   # loads the model; not timed
            if w["exit"] != 0:
                sys.exit("compare_models: %s: %s" % (model, "; ".join(w["errors"]) or "hint failed"))
            print("%s: loaded in %.1f s" % (model, w["seconds"]), flush=True)
            secs = []
            for i, (q, _, _) in enumerate(qs, 1):
                r = ask(q, env, scratch, args.timeout)
                results[q]["models"][model] = r
                secs.append(r["seconds"])
                print("%s %d/%d %.1f s  %s" % (model, i, len(qs), r["seconds"], q), flush=True)
            secs.sort()
            times[model] = {"median": secs[len(secs) // 2], "max": secs[-1]}
            if shim:
                shim.kill()
                shim.wait()
                shim = None
    finally:
        if shim:
            shim.kill()
        shutil.rmtree(scratch, ignore_errors=True)

    names = [m for m, _ in models]
    with open(os.path.join(args.out, "results.json"), "w") as f:
        json.dump({"questions": args.questions, "models": names, "times": times,
                   "results": results}, f, indent=1)
    with open(os.path.join(args.out, "side-by-side.txt"), "w") as f:
        for n, (q, acc, notes) in enumerate(qs, 1):
            f.write("%2d. %s\n" % (n, q))
            for a in acc:
                f.write("    accepted: %s\n" % a)
            for note in notes:
                f.write("    note    : %s\n" % note)
            for m in names:
                r = results[q]["models"][m]
                shown = r["lines"] or r["errors"] or ["(nothing printed)"]
                f.write("    %s:\n" % m)
                for line in shown:
                    f.write("        %s\n" % line)
            f.write("\n")
        for m in names:
            f.write("%s: median %.2f s, max %.2f s per question\n"
                    % (m, times[m]["median"], times[m]["max"]))
    verdicts = os.path.join(args.out, "verdicts.tsv")
    if os.path.exists(verdicts):
        print("kept the existing", verdicts)
    else:
        with open(verdicts, "w") as f:
            f.write("# question\tmodel\tverdict (R, P or W)\treason\n")
            for q, _, _ in qs:
                for m in names:
                    f.write("%s\t%s\t\t\n" % (q, m))
    print("wrote", args.out)


def tally(path):
    counts, order = {}, []
    with open(path, encoding="utf-8") as f:
        for line in f.read().split("\n"):
            if not line.strip() or line.startswith("#"):
                continue
            parts = (line.split("\t") + ["", "", ""])[:4]
            model, verdict = parts[1].strip(), parts[2].strip().upper()
            if model not in counts:
                counts[model] = {"R": 0, "P": 0, "W": 0, "": 0}
                order.append(model)
            counts[model][verdict if verdict in ("R", "P", "W") else ""] += 1
    width = max([len(m) for m in order] or [0])
    for m in order:
        c = counts[m]
        line = "%-*s  right %2d  partly %2d  wrong %2d" % (width, m, c["R"], c["P"], c["W"])
        if c[""]:
            line += "  not judged %d" % c[""]
        print(line)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--questions", default=os.path.join(HERE, "unfamiliar-tasks.tsv"))
    ap.add_argument("--model", action="append", help="Ollama model (repeatable)")
    ap.add_argument("--hosted", help="hosted Claude model, e.g. claude-haiku-5-5")
    ap.add_argument("--out", default="compare-run")
    ap.add_argument("--timeout", type=int, default=300, help="seconds per question (HINT_TIMEOUT)")
    ap.add_argument("--tally", metavar="VERDICTS", help="print totals from a filled-in verdicts.tsv")
    args = ap.parse_args()
    if args.tally:
        tally(args.tally)
    else:
        run(args)


if __name__ == "__main__":
    main()
