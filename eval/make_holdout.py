#!/usr/bin/env python3
"""Write a hold-out query file from the comments in your history.

    make_holdout.py [--history FILE] [--index DB] > holdout.tsv

Each `# comment` in the history file that has 2 or more query words and is a
note on a row of the index becomes a question; the commands of the rows that
carry it are its expected lines. eval_find.py --holdout hides each question
from the index's notes while testing it, so it measures whether hint finds
your command when you ask in your own past words, without the note that
normally finds it.

Defaults: $HISTFILE (else ~/.bash_history) and your live index. The output
holds your own commands and comments: keep it outside the repo. Make it again
for each index you evaluate, since the rows it names must be in that index.
"""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from eval_find import live_index, load_hintdb   # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--history", default=os.environ.get("HISTFILE", os.path.expanduser("~/.bash_history")))
    ap.add_argument("--index", default=None, help="index to read (default: your live index)")
    args = ap.parse_args()
    src = args.index or live_index()
    for p in (args.history, src):
        if not os.path.exists(p):
            sys.exit("make_holdout: no such file: %s" % p)
    scratch = tempfile.mkdtemp(prefix="make-holdout-")
    try:
        db = os.path.join(scratch, "index.db")
        shutil.copy2(src, db)
        H = load_hintdb(db, scratch)
        comments = {n.strip() for _, n in H.extract_history(args.history) if n}
        con = sqlite3.connect(db)
        rows = {}
        for rid, hnote in con.execute("SELECT rowid, hnote FROM entries"):
            for n in (hnote or "").split("; "):
                n = n.strip()
                if n in comments and len(H.query_terms(n)) >= 2:
                    rows.setdefault(n, set()).add(rid)
        disp = dict(con.execute("SELECT rowid, display FROM entries"))
        con.close()
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    print("# holdout - made by make_holdout.py from %s" % os.path.basename(args.history))
    print("# question (a history comment) <TAB> the commands of the rows that carry it")
    for n in sorted(rows):
        print("\t".join([n] + [disp[r] for r in sorted(rows[n])]))


if __name__ == "__main__":
    main()
