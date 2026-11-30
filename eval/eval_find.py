#!/usr/bin/env python3
"""Measure what hint's search adds to the model, and the model to the search.

    eval_find.py --guesses FILE [--queries FILE]... [--holdout FILE]
                 [--index DB] [--ask [--model M]] [--json OUT]

Runs the repo's `hintdb find` (loaded from this repo, not PATH) on a temp copy
of an index, so the original is only read, and the model's guesses come from a
recorded file, so runs repeat exactly. Each question is answered three ways:

  words   find with the question's words alone, no guesses
  model   the recorded guesses themselves, as the model gave them
  both    find with the question and the guesses (what hint does)

Question sets are query files (eval/README.md): each --queries FILE is a set
named after the file. --holdout FILE is a query file whose questions are notes
on the index's own rows (make_holdout.py writes one from your history): while
each is tested, that text is removed from every row's notes, so the search
must find the row without it.

--guesses is a JSON object {question: [guess, ...]}. With --ask, questions it
lacks are asked by running the real hint with an empty index, and the guesses
hint passed to find are added to the file.

Per set and way (levels as in score_tiers.py):
  exact      the first line is an expected line, up to quoting, sudo,
             spacing and flag order (normalized or better)
  useful     the first line is close enough: same tool and similar flags
             (cmd+flags) when the question names the tool, same tool (cmd)
             when it does not
  pos        1 for a useful first line, down to 0 when the first useful one
             is 7th or later
  not shown  no useful line at all
  junk       lines above the first useful one
  noise      lines that are not useful among the first 6
  lines/q    lines printed per question

The index, query files, guesses and --json output hold your own commands:
keep them outside the repo.
"""
import argparse
import importlib.machinery
import importlib.util
import json
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import score_tiers as st                              # noqa: E402
from run_hint import load_section, candidate_lines   # noqa: E402

MODES = ("words", "model", "both")
KEYS = ("exact", "useful1", "pos", "notshown", "junk", "noise", "lines")


def live_index():
    data = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    return os.environ.get("HINTDB_DB", os.path.join(data, "hintdb", "hint.db"))


def load_hintdb(db, scratch):
    """The repo's hintdb as a module, reading only `db` (no man pages, no log)."""
    os.environ.update(HINTDB_DB=db, HINTDB_MANDB=os.path.join(scratch, "no-man.db"),
                      HINTDB_NO_MAN="1", HINTDB_LOG=os.devnull)
    ld = importlib.machinery.SourceFileLoader("hintdb_eval", os.path.join(REPO, "hintdb"))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("hintdb_eval", ld))
    ld.exec_module(m)
    return m


def ask_missing(questions, guesses, path, model):
    """Ask hint (empty index) for each question; keep the guesses it passed to find."""
    from compare_models import hint_env, ask, WARM_UP
    scratch = tempfile.mkdtemp(prefix="eval-find-ask-")
    try:
        env = hint_env(scratch, model, None, 300)
        log = os.path.join(scratch, "queries.jsonl")
        env["HINTDB_LOG"] = log
        w = ask(WARM_UP, env, scratch, 300)
        if w["exit"] != 0:
            sys.exit("eval_find: %s: %s" % (model, "; ".join(w["errors"]) or "hint failed"))
        for i, q in enumerate(questions, 1):
            open(log, "w").close()
            r = ask(q, env, scratch, 300)
            recs = [json.loads(l) for l in open(log) if l.strip()]
            if r["exit"] != 0 or not recs:
                sys.exit("eval_find: no guesses for %r: %s" % (q, "; ".join(r["errors"])))
            guesses[q] = recs[-1].get("guesses", [])
            print("asked %d/%d  %s" % (i, len(questions), q), flush=True)
            with open(path, "w") as f:
                json.dump(guesses, f, indent=1)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def hide(con, text):
    """Remove `text` from every row's notes; returns what to put back."""
    saved = con.execute("SELECT hnote, nnote, rowid FROM entries "
                        "WHERE instr(hnote, ?) > 0 OR instr(nnote, ?) > 0", (text, text)).fetchall()

    def strip(v):
        return "; ".join(n for n in (v or "").split("; ") if n.strip() != text)
    con.executemany("UPDATE entries SET hnote=?, nnote=? WHERE rowid=?",
                    [(strip(h), strip(n), r) for h, n, r in saved])
    con.commit()
    return saved


def measure(lines, expected, need):
    good = [(lv := st.level(l, expected)) is not None and lv <= need for l in lines]
    first = next((i for i, g in enumerate(good) if g), None)
    exact = bool(lines) and (lv := st.level(lines[0], expected)) is not None and lv <= 1
    return dict(exact=exact, useful1=first == 0,
                pos=max(0.0, 1 - first / 6) if first is not None else 0.0,
                notshown=first is None,
                junk=len(lines[:first] if first is not None else lines),
                noise=sum(not g for g in good[:6]), lines=len(lines))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--queries", action="append", default=[], help="a question set (repeatable)")
    ap.add_argument("--holdout", help="a query file of notes to hide while each is tested")
    ap.add_argument("--index", default=None, help="index to copy (default: your live index)")
    ap.add_argument("--guesses", required=True, help="recorded guesses, JSON")
    ap.add_argument("--ask", action="store_true", help="ask hint for missing guesses")
    ap.add_argument("--model", default="qwen2.5-coder:3b", help="model for --ask")
    ap.add_argument("--json", default="eval-find.json")
    args = ap.parse_args()

    sets = [(os.path.splitext(os.path.basename(p))[0], load_section(p, None), False)
            for p in args.queries]
    if args.holdout:
        sets.append(("holdout", load_section(args.holdout, None), True))
    if not any(items for _, items, _ in sets):
        sys.exit("eval_find: no questions: give --queries and/or --holdout")

    G = {}
    if os.path.exists(args.guesses):
        with open(args.guesses) as f:
            G = json.load(f)
    missing = list(dict.fromkeys(q for _, items, _ in sets for q, _ in items if q not in G))
    if missing and args.ask:
        ask_missing(missing, G, args.guesses, args.model)
    elif missing:
        sys.exit("eval_find: %d questions have no recorded guesses (first: %r); add --ask"
                 % (len(missing), missing[0]))

    src = args.index or live_index()
    if not os.path.exists(src):
        sys.exit("eval_find: no index at %s" % src)
    scratch = tempfile.mkdtemp(prefix="eval-find-")
    try:
        db = os.path.join(scratch, "eval.db")
        shutil.copy2(src, db)
        H = load_hintdb(db, scratch)
        con = sqlite3.connect(db)
        try:
            H.find("list files", [])
        except sqlite3.Error as e:
            sys.exit("eval_find: %s was built by an older hintdb (%s); use a newer index" % (src, e))

        def names_tool(q, e):
            tools = {st.key_and_flags(x)[0][0] for x in e if st.key_and_flags(x)[0]}
            return bool(tools & set(H.query_terms(q)))

        w = max([3] + [len(name) for name, _, _ in sets])
        print("index: %s" % src)
        print("%-*s  %-5s %4s  %5s  %6s  %4s  %9s  %4s  %5s  %7s"
              % (w, "set", "mode", "n", "exact", "useful", "pos", "not shown", "junk", "noise", "lines/q"))
        res = {}
        for name, items, holdout in sets:
            tot = {m: dict.fromkeys(KEYS, 0) for m in MODES}
            for q, e in items:
                guesses = G.get(q, [])
                need = 2 if names_tool(q, e) else 3
                saved = hide(con, q) if holdout else []
                out = {"words": candidate_lines("\n".join(H.find(q, []))),
                       "model": list(guesses),
                       "both": candidate_lines("\n".join(H.find(q, guesses)))}
                if saved:
                    con.executemany("UPDATE entries SET hnote=?, nnote=? WHERE rowid=?", saved)
                    con.commit()
                for m in MODES:
                    r = measure(out[m], e, need)
                    for k in KEYS:
                        tot[m][k] += r[k]
                    res.setdefault("%s|%s" % (name, q), {})[m] = dict(printed=out[m][:8], **r)
            n = len(items) or 1
            for m in MODES:
                t = tot[m]
                print("%-*s  %-5s %4d  %5d  %6d  %.2f  %9d  %4d  %5d  %7.1f"
                      % (w, name, m, len(items), t["exact"], t["useful1"], t["pos"] / n,
                         t["notshown"], t["junk"], t["noise"], t["lines"] / n), flush=True)
        con.close()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    with open(args.json, "w") as f:
        json.dump(res, f, indent=1)


if __name__ == "__main__":
    main()
