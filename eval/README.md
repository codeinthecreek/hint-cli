# eval

Scripts used to measure `hint` on your own queries. They run the real `hint`
and `hintdb` against your real index, so their input (your query file) and
output (results JSON) contain your own commands and hosts. Keep both outside
the repo; only the scripts and the example query file belong here.

| File | What it does |
|---|---|
| `run_hint.py` | runs `hint` over every row of a query file, saves what it printed |
| `classify.py` | sorts a run into hits and misses (guess problems vs match problems) |
| `best_case.py` | checks each row without the model: could hint get it right at all? |
| `score_tiers.py` | scoring levels shared by the other scripts |
| `example-queries.tsv` | format example |
| `eval_find.py` | measures the search alone, the model alone and both, on a copy of your index with recorded guesses (see below) |
| `make_holdout.py` | writes a hold-out question file from the comments in your history |
| `compare_models.py` | compares models on tasks that are not in your history (see below) |
| `anthropic_shim.py` | lets `compare_models.py` run hint against a hosted Claude model |
| `unfamiliar-tasks.tsv` | 50 occasional Linux tasks (user and sysadmin) for `compare_models.py` |
| `unfamiliar-verdicts-2026-11-30.tsv` | the verdicts behind the numbers in the main README |

## Query file

One row per line: the query, a tab, the expected first printed line, and
optionally more accepted lines separated by tabs. Lines starting with `#` are
comments.

- Write the query as you would ask it; values in it may be anything.
- Write the expected line in your own form, with `<placeholders>` for values
  you would fill in (`ssh-keygen -f "$HOME/.ssh/known_hosts" -R <host>`).
- For a tool that is not installed here, use `not-installed: <command>`.

See `example-queries.tsv`.

## Running

Needs Ollama with the model pulled, and `hint`/`hintdb` on PATH. Run a
benchmark (writes `./last-run.json`):

```
python3 eval/run_hint.py --queries ~/path/to/my-queries.tsv
```

Sort the results:

```
python3 eval/classify.py last-run.json
```

Check which rows can be hits at all, without calling the model:

```
python3 eval/best_case.py --queries ~/path/to/my-queries.tsv
```

## Reading the results

`classify.py` puts each row in one bucket:

| Bucket | Meaning |
|---|---|
| hit | the first printed line is the expected line (exact, or the same flags in any order and other words in the same order, with each `<placeholder>` standing for a value, never a flag) |
| order | the expected line was printed, but not first |
| match-lost | a guess was closer to the expected line than anything printed |
| match-improved | the printed line is closer than the guess, still not a hit |
| guess-args | the right tool was guessed, the arguments differ |
| guess-no-tool | no guess used the expected tool |

`anywhere` is hit + order: the expected line appears somewhere in the output.

## Caveats

- Ollama's replies vary from run to run even at temperature 0, also after a
  cold start. Compare changes by bucket counts over at least 2 runs, and treat
  differences of 1-2 rows as noise. Changes that do not involve the model can
  be checked exactly with `best_case.py`.
- A placeholder stands for part or all of one token: the text around it must
  match (`user@<host>` does not match `root@example.org`), and it never stands
  for a flag.
- Flags, with or without a value, may be in any order (`unzip <FILE> -d <PATH>`
  matches `unzip -d <PATH> <ARCHIVE>`); other words must be in the same order
  (`cp a b` does not match `cp b a`). The scorer does not know which flags take
  a value, so it tries both readings; this can wrongly pair a word with a flag
  (`cp -r a b` matches `cp b -r a`). Flags whose meaning depends on where they
  stand are not told apart either: `git -C <dir> log` vs `git log -C <dir>`,
  `ffmpeg` options before `-i` vs before the output, `find` expressions with
  `-o`. If another form is the way you type it, add it as another accepted line.
- When both tokens have placeholders (hint prints `<PATH>`, you wrote
  `<USER@HOST>:<PATH>`), a placeholder never stands for text with a `:`, so
  rsync or scp push and pull are told apart. Two bare placeholders still match
  each other whatever their names, so swapped ones are not told apart:
  `cp <FILE> <PATH>` scores the same as `cp <PATH> <FILE>`.
- `score_tiers.py` has a small table of tools with subcommands (for the
  "cmd" level). It is used only for scoring here, not by hint.

## Search, model and both

`run_hint.py` asks the model afresh on every run, so its numbers move from
run to run. `eval_find.py` holds everything still: it runs this repo's
`hintdb find` on a temp copy of an index (the original is only read) with
model guesses recorded in a file, and answers each question three ways:

| Way | What is printed |
|---|---|
| words | the search with the question's words alone, no model |
| model | the model's guesses, as given |
| both | the search with the question and the guesses: what hint does |

Use the same index and guesses file to compare a change to the search, so
any difference is the change. Copy your index somewhere first, so later
updates don't move the numbers:

```
cp ~/.local/share/hintdb/hint.db ~/path/to/hint-snapshot.db
```

Run it on one or more query files. `--ask` asks the model, through the real
`hint`, for questions the guesses file doesn't have yet, and adds them:

```
python3 eval/eval_find.py --index ~/path/to/hint-snapshot.db --queries ~/path/to/my-queries.tsv --guesses ~/path/to/guesses.json --ask
```

It prints one line per set and way: exact first (the first line is an
expected line, up to quoting, `sudo`, spacing and flag order), useful first
(close enough: the same tool with similar flags, or just the same tool when
the question doesn't name it), pos, not shown, junk (lines above the first
useful one), noise (useless lines among the first 6) and lines per
question. `--json` saves each question's printed lines.

### A hold-out set

Questions you write for a test tend to use the words your commands already
have. A hold-out set avoids that: each question is a `# comment` you once
left on a command in your history, and while it is tested that comment is
hidden from the index, so the search has to find your command without it.
Make one from your history and the same index:

```
python3 eval/make_holdout.py --history ~/.bash_history --index ~/path/to/hint-snapshot.db > ~/path/to/holdout.tsv
```

Then add `--holdout ~/path/to/holdout.tsv` to the `eval_find.py` command.
Make it again for each new index, since the rows it names must be in that
index.

The index, query files, guesses file, hold-out file and `--json` output all
hold your own commands: keep them outside the repo.

## Comparing models on unfamiliar tasks

The scripts above measure how well hint finds your own commands. For a task
you have never run, hint has only the model's suggestion, so the model is
what matters. `compare_models.py` measures that: it runs the real `hint` over
each question in `unfamiliar-tasks.tsv` with an empty index, no history and
no man pages, once per model. What it records is what hint would print, after
its own prompt, cleaning and filtering. Nothing of yours is read or written,
so the results can be shared.

Compare the default model with a bigger one (each model answers every
question in turn, so it is loaded once):

```
python3 eval/compare_models.py --model qwen2.5-coder:3b --model qwen2.5-coder:7b --out compare-run
```

Add a hosted Claude model. hint only talks to Ollama, so `anthropic_shim.py`
stands in for Ollama on localhost and passes each request on to the
Anthropic API; hint itself runs unchanged. It needs an API key:

```
export ANTHROPIC_API_KEY=...
```

```
python3 eval/compare_models.py --model qwen2.5-coder:3b --hosted claude-haiku-5-5 --out compare-run
```

The question file uses the same format as a query file: the question, a tab,
and one or more accepted answers separated by tabs. A `# note:` line above a
question is shown with it, for whoever judges the answers.

Nothing is scored automatically, because a different command can do the
same task. Read `compare-run/side-by-side.txt` and fill in
`compare-run/verdicts.tsv`: `R` (right), `P` (partly right) or `W` (wrong)
for each model's first line, with a reason. An existing `verdicts.tsv` is
never overwritten. Then count:

```
python3 eval/compare_models.py --tally compare-run/verdicts.tsv
```

`unfamiliar-verdicts-2026-11-30.tsv` is the filled-in file behind the table
in the main README. The rules used there: only the first line counts; a
missing `sudo` and placeholder names are not held against a model; a wrong
first line with the right answer on line 2 or 3 is partly right; each reason
that depends on a flag was checked in the man page.
