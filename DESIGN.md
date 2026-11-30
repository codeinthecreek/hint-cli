# DESIGN.md

Design decisions for `hint` and `hintdb`. README.md covers usage and
docs/ARCHITECTURE.md how it works; this file records what the system must
do and why.

## Purpose

Answer "what was that command again?" from the user's own shell history and
notes, in the form the user actually uses. Nothing is ever executed.

## Components

- `hint` (bash script on PATH): makes one LLM call to guess 1-3 commands, then
  passes the query and the guesses to `hintdb find`.
- `hintdb` (Python, single file, stdlib only): builds the index from history,
  notes, justfiles and man NAME lines, and finds the user's rows for a query.
  `hintdb find --debug` shows the score parts. `hintdb query` stays for
  debugging: `find`'s ranking for the words alone (no model guesses), each
  row with its score, then matching man NAME lines. `hintdb match` (guesses only, by
  flag overlap) is dropped: `find` replaces it, and its flag overlap is one
  of `find`'s score parts.

## Lookup

1. **Guess.** One call to Ollama's chat API (`/api/chat`) at temperature 0.
   The rules go in the system message; the worked example goes in as a prior
   user/assistant exchange, never as inline text the model could continue.
   There is only one model call per lookup. Adding a compose or query-expansion
   call is a design change.
   The model's job is to interpret the question: its guesses translate the
   user's words into likely tools and words (e.g. `ss` for "list open
   ports"). Its commands are a fallback for things the user has not run.
   Asking it for tools and words instead of commands (tried 2026-11-16: 28
   hits vs 27 at tool weight 0.3, one suggestion instead of three, the rsync
   example lost at weight 0.6) did not justify a prompt change.

   **Different tools when unsure.** The system message ends with "If you
   are not sure which tool fits, use a different tool on each line." With
   the prompt before it the model nearly always gave one command (121 of
   163 eval questions), so a wrong tool guess hid the user's row; a wrong
   tool guess was behind 26 of 30 misses (2026-11-18, benchmark and
   hold-out). With the sentence: 2 commands in most replies, the right tool
   among the guesses in 61 of 89 questions instead of 58, and 4 questions
   that showed nothing useful now do (none lost). The cost: 5 useful
   answers move down from the first line (3 move up), noise more in 14
   questions and less in 9. The model is not fully repeatable at
   temperature 0 (re-asking changed the guesses of 17 of 163 questions),
   so differences of a few questions are within noise.

   Tried and rejected 2026-11-18, same questions: "Use a different tool on
   each line" always (same 4 fixed, slightly more useful answers moved
   down and more noise); a worked example with 3 commands of 3 tools, with
   and without the sentence, and with a second example showing 3 forms of a
   named tool. The examples made the model fill all 3 lines, mostly with
   the same tool (replies repeating a tool 23 -> 56 to 100), fixed the
   same few questions and added noise (more in up to 27 questions); the
   second example lost "how do I shut down kubernetes".

   **Model settings** are environment variables, like `HINT_MODEL` (the
   author's choice, 2026-11-27, over a config file): `HINT_KEEP_ALIVE`
   (sent as `keep_alive`; whole seconds as a number, anything else as a
   string; unset leaves the server's setting), `HINT_OLLAMA_OPTIONS` (one
   JSON object laid over hint's `temperature` 0 and `num_predict` 120, so
   any Ollama option works without hint knowing its meaning) and
   `HINT_TIMEOUT` (default 60 s), and `HINT_THINK` (top-level `think`,
   default `false`: a thinking model would spend `num_predict` on its
   reasoning and leave no answer; Ollama 0.40.16 accepts `think: false`
   from models that cannot think and refuses `true` with an error). Prompted by trying qwen2.5-coder:7b on a
   4 GB GPU: its first load took 84 s, over the old fixed 60 s, and loads
   after the server's 5 minute keep-alive took 1-27 s. A bad
   `HINT_OLLAMA_OPTIONS` or `HINT_TIMEOUT` stops hint before any request
   (exit 1); a bad keep_alive value is refused by Ollama, whose error
   hint prints. Unknown option names are only warned about in Ollama's log.

   **When the model fails**, the two cases are reported differently:
   - **No connection** (Ollama not running, wrong host, timeout, or an
     error from Ollama such as an unknown model): hint says which, names
     the host and model, and exits 1. It is a setup problem, not a question
     to rephrase.
   - **Nothing usable** (empty reply, or nothing left after cleaning;
     cleaning drops prose such as "I'm sorry, but I can't assist with
     that", markdown bold and `#` comment lines: a line starting with `#`
     or `**`, or whose first word starts with a capital letter and is not
     an installed command, so `VBoxManage` stays; the first 3 lines left
     are the guesses): the
     lookup still runs on the query words alone, since the user's history
     comments may answer it. If nothing at all is printed, hint says
     "Sorry, I didn't understand your question, can you rephrase it?".
2. **Find.** The guesses are not templates the user's rows must resemble: they
   supply likely tools and words. The user's own words (query, history
   comments) carry the most weight, so a wrong tool guess does not hide the
   user's command.
   1. **Words.** Query terms (stopwords dropped); the guesses' tools (command
      words, in guess order); the guesses' literal words (not flags, not
      filler such as `path`, `user`, `server`).
      A row's guess-word score is the idf-weighted share of the guess words
      it has. A guess word that is in no row where words count (2. below),
      such as a made-up name or `x1080` from `1920x1080`, is left out of
      the total: it can count for no row, and in the total it only lowered
      every row's share alike (the user's xrandr row had 0.45, now 1.00).
      Measured 2026-11-22 and again 2026-11-27 on the same snapshot: no
      useful answer moves; hold-out junk 123 -> 119, noise 232 -> 226. The
      author dropped the "wait for a real query" condition 2026-11-27.
   2. **Where words count.** In a row's command, arguments and note. Also in
      its paths and other values only when the query mentions a path: it
      contains `/` or `~`, or the word dir, directory, folder or path
      (singular or plural). Words match by stem (SQLite FTS5's porter
      stemmer): `tunnels` finds `tunnel`, `listing` finds `list`, but
      `dir` does not find `directory` and `post` does not find `postgres`.
      Matching by prefix (the first n-2 letters) was replaced 2026-11-17: it
      pulled in unrelated words (`post` -> `postgres`, `caps` -> `capture`).
      On the eval sets (see "What counts as a useful answer") porter vs
      prefix: benchmark useful first 54 vs 52, not shown 14 vs 16, junk 95
      vs 107; hold-out about the same; questions 8 vs 9 useful first.
   3. **Word weight.** Rarer words count more:
      `ln(1 + rows / (1 + rows containing the word))`. Used for the
      guesses' words and for "Who leads"; the query words are weighted by
      bm25 (below).
   4. **Candidates.** Every row that contains a query word OR is for a guessed
      tool. (Requiring both was tried 2026-11-16: it drops the rows where the
      model guessed the wrong tool, e.g. `setxkbmap` for "disable caps lock".)
      A guessed tool written `a-b` also counts as `a b` when the user's rows
      use that form: the model often writes `docker-compose up -d` where the
      user types `docker compose up -d`. The user's rows decide, not a list
      of tools (no `ssh keygen` rows, so `ssh-keygen` stays as it is). It
      changes scoring only; the guess is printed as written. Added
      2026-11-18: fixed "stop docker compose" (nothing useful -> exact first)
      with no other change; on the current index also "start docker compose".
   5. **Score**, starting values chosen on the eval set (65 queries), so
      fitted to it:

          1.0  x bm25 of the query words, divided by the best bm25 for this query
        + 0.3  x guessed tool (1.0 for the first guess's tool, 0.7 for later ones)
        + 0.3  x flag overlap with a guess for the same tool
        + 0.3  x weighted share of the guesses' words found
        + 0.02 x ln(use count)   (tie-breaker)

      bm25 is SQLite FTS5's standard ranking, over the columns command,
      arguments, history comment, notes text (and values and variants when
      a path is mentioned), any query word matching. The history comment
      column weighs 1.5, the others 1. It replaced our own "weighted share
      of query words found, + 0.5 x the share found in a history comment"
      2026-11-17: the results tied (benchmark useful first 55 vs 54,
      hold-out 48 vs 47, questions 7 vs 8), and bm25 is a standard rather
      than our own formula. Dividing by the best row keeps it in 0-1, so the
      other weights keep their meaning.

      Flag overlap: the share of option flags (`-x`, `--long`, `+opt`,
      values after `=` ignored) the row and the guess have in common. A
      `+` token is a flag only with a letter after it (`dig +short`, not
      `find -mtime +30`). Bundled short flags count as their letters
      (`grep -ri` as `-r -i`) when the user typed each letter alone with
      that tool: learned from the index, so `find -name` stays whole. Same
      for showing rows once. Added 2026-11-18: on the eval sets only two
      `usermod` rows changed places (11 of 7451 rows merge for display); a
      rule per tool (split all of a tool's tokens once one qualifies) split
      `find -name` inside `docker exec` rows, attached values (`-XPOST`)
      and typos, and was not taken. When
      the guess has no flags, the share of its plain words (subcommands such
      as `compose down`, `get pods`; not placeholders), and 0 when it has
      none. Until 2026-11-18 a guess without flags compared all tokens, so a
      guess `ssh user@remote_host` gave full credit to the user's most
      generic `ssh <USER@HOST>` row (x894, under "connect to postgres").
      Plain words only: benchmark exact first +4, useful first +3, none
      lost; hold-out one useful first answer lost ("generate random
      passwords": the user's `xkcdpass` row comes first and `pwgen` third,
      accepted); no flag credit at all for such guesses lost "stop docker
      compose" and "show pods".

      A history comment is written on purpose, about a command just run, in
      the user's own words: the same words they later type into hint. Text
      from notes files (headings, prose) counts as normal query words but gets
      no extra: notes vary in accuracy and staleness (extra for all note text
      tried 2026-11-16: 30 hits vs 29, within noise). The tool weight is low
      so a wrong tool guess does not outweigh the user's words (0.6 tried
      2026-11-16: 24 hits vs 27, and a model naming only `scp` pushed the
      user's rsync reminder down).

   Man NAME lines are not used for finding: as a tool bonus (tried
   2026-11-16) they changed nothing or made results worse; one-line
   summaries rarely use the user's words.
3. **Installed only.** A command is shown only if its tool is installed here
   (on PATH, or a just recipe). This applies to the user's rows and to model
   guesses alike, and is checked at lookup time, so installing a tool later
   brings its rows back without a rebuild. Asking about tools that are not
   installed is not hint's job; it says so and stops there.
4. **Output.** Per result: the command, then a `#` status line saying
   where it came from, then its doc notes (see Doc notes: the tool's NAME
   line and what its flags do), with a blank line between results.
   Nothing is executed. The groups below are
   placed as described under "Who leads" and "Model's guess second":
   1. **The user's rows** (case 1: "I've run this before"): the best-scoring
      rows, up to 5. Rows with the same tool, the same flags and the same
      literal words (not flags or placeholders) differ only in values and are
      shown once, the best-scoring one. So `ssh-keygen -f <PATH> -R <HOST>`,
      `-R oldhost` and `-R <HOST> -f <PATH>` show as one row, while
      `kubectl get pods`, `-A` and `--show-labels` show as separate rows.
      A path with a trailing `/` is not a value change (`du -sh dir/` and
      `du -sh dir` both show). Rows with equal scores are ordered by how
      many of their tokens they share with a guess for the same tool, so the
      row whose trailing `/` matches the guess comes first.
      This only hides rows for that lookup; the index keeps them all.

      **Tool-only rows once.** A row whose only link to the question is its
      tool (no question word other than the tool's name, no flag shared with
      a guess) is shown at most once per tool, the best-scoring one, and the
      places of the others are not refilled: when the evidence runs out the
      list gets shorter. Without this, a common tool fills the list with
      e.g. plain `ssh <host>` logins under "how do I create an ssh tunnel to
      postgres". Added 2026-11-18: noise (below) benchmark 291 -> 277,
      hold-out 231 -> 220, questions 52 -> 42 (lines per query 6.0 -> 5.7,
      5.8 -> 5.5, 6.0 -> 5.2), with exact first, useful first, position and
      not shown unchanged on every query. (Culling them while refilling the
      list, tried 2026-11-17, changed nothing: other rows took their place.)
      There is no minimum score: other weak rows can still fill the list.
   2. **Model suggestions** (case 2: "I don't know the command"): guesses
      whose shape is not one of the printed rows.
      When none of the user's rows are shown, the first is labelled "most
      likely" and the others "alternative"; below the user's rows they are
      labelled just "model suggestion". (Until 2026-11-29 the output
      ended with `see man <tool>(<section>): <summary>` once per suggested
      tool; doc notes replace it.)
   3. **Not installed**, as `#` comments only, never as commands:
      - rows from the user's sources that rank above the 5th printed row:
        `# found in <source>, but <tool> is not installed here:` then the rows
      - model guesses, when no installed command was printed at all:
        `# no installed command found; the model suggested the following:`
        then the guesses

   **Who leads.** The user's rows come first when the best row contains more
   than half of the query words (weighted by rarity as above, found where
   words count, without the history-comment extra). Otherwise nothing of the
   user's answers the question well, and the model's first installed guess
   is printed first, labelled "most likely (model suggestion)", then the
   user's rows, then the other guesses. The model's guess never leads
   because of its tool alone: the model guesses the wrong tool too often.

   **Model's guess second.** When the user's rows lead, the model's first
   installed guess comes right after the best row, then the other rows,
   then the other guesses:

       ssh -L 0.0.0.0:11434:localhost:11434 -i ~/.ssh/<PATH> ubuntu@<HOST>   (user's best row)
       ssh -L 5433:localhost:5432 user@postgres-server                       (model suggestion)
       ...the user's other rows, then the other guesses

   The user's form and the model's specific detail (here the postgres port
   for "ssh tunnel to postgres") sit together. It never changes the first
   line. Tried 2026-11-17: useful hint in the first 3 lines (see "What
   counts as a useful answer") +3 on the benchmark (59 -> 62), +2 on the
   hold-out (50 -> 52), +1 on the user's questions (10 -> 11), no losses.

   Tried and rejected 2026-11-17, for questions that name a tool:
   - Rows of the named tool first: no gain (they already lead: the query
     contains the tool word and the model usually guesses it). Counting any
     installed word as a named tool hurt (`last`, `dir`, `mount`, `find`
     are commands too): benchmark exact hits 32 -> 28.
   - Dropping the named tool's rows that match nothing but the tool word:
     drops the right row in follow-up questions, where the detail asked for
     is exactly what the user cannot name ("how do I use glow as a pager":
     `glow -p <PATH>` matches only "glow"), and junk from other tools takes
     its place.
   "More than half" is a meaning ("the row has most of what was asked"),
   not a value read off the eval set, and does not depend on the score
   weights.

   Tried 2026-11-17 on 77 queries (12 of them never run or added after the
   weights were chosen), hits with the right command first:
   user's rows always first 30; model always first 19; model leads unless
   the best row is for a guessed tool 27; half-words rule 34; best score
   < 0.7 36 and "not a guessed tool and score < 1.0" 36. The two score
   thresholds were rejected: both numbers were read off the eval set and
   change meaning whenever a weight changes. Model suggestions keep guess
   order.

   Hold-out check 2026-11-17: 79 of the user's own history comments (2+
   words) as queries, each hidden from the index while tested, expected =
   the rows carrying it. All are commands already run, so this measures what
   a rule costs, not what it gains. Hits: today's `hintdb match` 1; find
   with the user's rows always first 22; half-words rule 19 (4 lost, 1
   gained: wordy or label-like comments whose words are mostly not in the
   command); score < 0.7 22. The score threshold held up out of sample here;
   the half-words rule is kept for now because it has no fitted number,
   at a cost of about 3 hits in 79. Real use decides. Counted as useful
   answers (next section) the cost disappears: useful first 41 for both the
   half-words rule and the user's rows always first, 40 for score < 0.7.

## What counts as a useful answer

hint gives a hint, not always the exact command: `fc -ln -10` is a usable
answer to "show history without line numbers", and `glow` alone helps when
the user cannot remember `glow -p` (it gives them something to search for).
Results are judged on both:

- **exact:** the first line is the expected command (values may differ).
- **useful:** the first line (or one of the first 3) uses the right tool
  (with the subcommand for git, docker, kubectl). When the question names
  the tool ("how do I create an ssh tunnel to postgres"), the right tool is
  not enough: the line must also use mostly the same flags (`ssh -L`), since
  random examples of a tool the user already named do not help.

The user will scan about 6 lines when the first is not useful (as they
would scan `grep | sort | uniq` output), but unrelated lines above the one
they want make the tool annoying. So each change is also measured on all
printed lines, not only the first:

- **position:** `1 - i/6` for the first useful line at position i (0 = first
  line), 0 when no useful line is printed.
- **not shown:** no useful line printed at all.
- **junk:** lines that are not useful above the first useful one (all
  printed lines when none is useful).
- **noise:** lines that are not useful among the first 6 printed (added
  2026-11-18). Junk misses lines below the first useful one, which is where
  filler such as repeated rows of the same tool shows up.

Changes are compared query by query (which queries win, which lose), not
only by totals: on sets this small a difference of a few is noise.

Eval sets (outside the repo, real history): the benchmark (77 queries), the
hold-out (79 of the user's history comments, each hidden while tested) and
the user's questions phrased as they would really ask them (12). Tuning
stops where changes only trade a few hits between sets: real use decides
the rest.

Results with today's design (2026-11-18: a snapshot of the current index
and sources, with `psql` installed; guesses from the current prompt), exact
first / useful first / not shown / junk / noise: benchmark (77)
36 / 56 / 10 / 85 / 265, hold-out (82) 24 / 50 / 17 / 123 / 232, questions
(12) 7 / 9 / 0 / 6 / 38. These change with the index and with what is
installed: rows of a tool installed later show up. The hold-out is rebuilt
from the snapshot's history comments, and each comment is hidden from
history and notes text while tested (notes files may repeat it).

**The model and the search together** (2026-11-22, the same snapshot and
recorded guesses, today's find): useful first / exact first with the
question's words alone (no guesses), with the model's guesses alone (no
search), and with both. Benchmark (77) 32/24, 46/14, 57/37; hold-out (82)
45/24, 39/4, 50/24; questions (12) 6/4, 7/5, 9/7. Both is best on every set
and measure, except hold-out exact, where it ties the words alone. The model
alone names the right tool often but rarely the user's exact command; the
words alone find the user's commands but miss questions worded unlike them.
The guess mainly guides the search: of the 29 questions where it put the
useful line first, the user's row was also printed in all 29, and in 21 it
was not printed at all without the guess. The README's evidence line quotes
the benchmark figures.

Where the misses are (the 2026-11-18 run; no useful line printed): benchmark 10. The
expected command is not in the index 4 (`iptables`, never used; two Slurm
questions; the `psql` connect forms the eval accepts); it is not a
candidate 2 (the model guessed the wrong tool and the row lacks the
question's words); it is a candidate ranked too low 4 (`docker` and
`kubectl` subcommands among many rows of the tool; `tail` guessed for a
`just` recipe). Hold-out 17, all with the wrong tool guessed: mostly
label-like comments the model cannot interpret.

## Tried and rejected

All 2026-11-17, on the three eval sets, against the design above. Numbers
are useful first and not shown unless said otherwise (benchmark 77,
hold-out 79, questions 12).

- **Two model calls** (call 1 says whether the question names a tool and
  lists candidate tools, the local rows for them are looked up, call 2
  picks from those rows): no gain on the benchmark, worse on the hold-out
  (useful first 44 vs 48), call 2 almost never answers "none", and 1.5-1.7 s
  per lookup.
- **Embeddings** (nomic-embed-text, fused with find by reciprocal rank
  fusion): benchmark useful first 55 vs 52, hold-out and questions mixed;
  a second model, and 273 s to embed the index.
- **The model's command as a grep key** (its tool and flags): finds mostly
  the rows find already finds.
- **A stronger model** (Claude Haiku 5.5 through the Anthropic API instead
  of qwen2.5-coder:3b, 2026-11-20; same prompt, worked example and
  cleaning, same index snapshot; exact / useful first / not shown):
  benchmark 37 / 57 / 9 -> 35 / 57 / 8, hold-out 24 / 50 / 17 -> 24 / 49 /
  18, questions 7 / 9 / 0 -> 8 / 10 / 0. No gain at finding the user's own
  rows, though the guesses read better (fewer junk lines on the user's
  own questions, 6 -> 3). The misses
  are not a weak model's: in every hold-out miss (17 of 17, and 18 of 18
  with Haiku) the wrong tool was guessed because the question does not
  name the tool and the user used a less common one than the obvious
  guess. No model can know that; only the user's words in the index can
  (a `# comment` on the command, or naming the tool in the question). An
  API model would only help on a machine without Ollama, at about $0.00005
  and 0.9 s per lookup; not built.
  On tasks that are not in the index the model is the limit (2026-11-30:
  50 occasional tasks, asked with an empty index so only the model
  answers, reference answers checked against the man pages, first line
  judged right / partly right / wrong): qwen2.5-coder:3b 33 / 8 / 9, qwen2.5-coder:7b 39 / 6 / 5,
  Haiku 48 / 2 / 0; median 0.67 / 2.68 / 1.09 s per lookup
  (eval/compare_models.py, the real hint with an empty index). The 3b misses
  are mostly exact flag meaning (`comm -12` for lines only in the first
  file, `chmod u+r` for another user, `traceroute` for per-hop loss).
  Still not built: an API key and questions sent to a service go against
  hint being local (the author). qwen2.5-coder:7b is no better at finding
  the user's rows (2026-11-26, benchmark exact / useful first 34 / 56) and
  on a 4 GB GPU costs 2.7 s per lookup and 26-28 s to swap with 3b; it
  stays a `HINT_MODEL` choice. Its context size makes little difference
  there: 86% of it is on the GPU at `num_ctx` 4096, 88% at 1024, at the
  same speed.
- **Tool-only fallback** (rows of the guessed tool when no row has a query
  word): hold-out not shown 20 -> 18, otherwise unchanged; not taken up.
- **Culling rows** that match nothing but the tool: almost no change
  (hold-out not shown 20 -> 19), the list refills to 5 lines with the next
  rows.
- **Coordination** (score scaled by the share of query words matched):
  worse (benchmark not shown 14 -> 16, hold-out 20 -> 23).
- **Minimum should match** (keep only rows with more than half the query
  words, or matching a guess): fewer lines (4.6 per query) but hold-out not
  shown 20 -> 30.
- **Key words marked by the model** (a KEY line in the reply, used instead
  of the question's words): no gain; the model drops words that matter
  ("key" in "remove host key").
- **Extra for a history comment only when it holds more than half the
  query words:** worse (hold-out not shown 20 -> 23).
- **The model's guess leads only when no row was found:** benchmark useful
  first 54 -> 47 (hold-out exact first 19 -> 25); "no row found" almost
  never happens, so the guess leads too rarely.
- **Rarest query word required** (or the guessed tool): removes junk such as
  `pacman` rows from a comment mentioning its database, but not shown goes
  up (benchmark 14 -> 17, hold-out 20 -> 28).
- **Less weight for one-off comments:** no clear change (benchmark useful
  first 54, hold-out 47 -> 48, questions not shown 0 -> 1).
- **Frecency** (use count x recency; history recency from the line's
  position, notes from the file's date): worse (benchmark useful first
  54 -> 45, exact 32 -> 21).

2026-11-18, aimed at a common tool's rows scoring high just for being that
tool (the tool counts in bm25, as the guessed tool and as the guess's only
word):

- **The tool word left out of bm25:** benchmark useful first 55 -> 54,
  questions 7 -> 6 (losing "how do I use glow as a pager": the named tool
  is often the word that matters).
- **The tool's name not a guess word:** no change in useful first; hold-out
  junk 124 -> 129.
- **The tool counted once** (not in bm25 as the row's command, not a guess
  word): useful first a tie (benchmark -2, hold-out +1), noise slightly
  worse (benchmark 291 -> 300). Reordering cannot reduce noise while the
  list is always refilled; "Tool-only rows once" does.

2026-11-18, hosts without a dot (`ssh myserver` stays a literal word, so
each host is its own row): no source of host names separates hosts from
other words, so the limitation stays (README).

- **`~/.ssh/config` aliases (+ unhashed `known_hosts`):** precise, but much
  of the history is from older ssh configs whose aliases are gone.
- **Names typed as `user@NAME` in history, everywhere:** 277 rows -> 133,
  but the user's hosts include ordinary words (`ubuntu`, `gpu`, `github`),
  so `docker pull ubuntu` would become `docker pull <HOST>`.
- **Host positions learned from the user's `user@host` uses:** too broad
  (`user@1000.service` gives `systemctl` a "host" position) or, when a
  position must hold mostly hosts, circular (most `ssh` first arguments
  are dotless hosts, so `ssh` does not qualify: 4 rows).
- **Both together:** 136 rows -> 39, 84 of them `ssh`, but still `grep`,
  `ack`, `rm` rows and ordinary words.
- **A fixed rule (`ssh`'s first plain argument is the host):** exact, but a
  per-tool rule; not needed while "Tool-only rows once" already shows at
  most one plain `ssh <host>` per lookup.

## Index

- **Sources:** bash history, markdown and text notes, justfiles, Makefiles,
  git and bash aliases, and the built-in answers file (see Remember). Man NAME lines (sections 1 and 8, from `apropos .`)
  go into a separate `man.db`. Direction agreed 2026-11-18: notes only when
  targeted (such as a Kubernetes cheatsheet), not folders of old notes from
  another platform; add recipe files, git aliases and bash aliases (done).
  Shell scripts are parked (2026-11-20): a script's lines are mostly
  plumbing (variables, tests, loops, echo), repo scripts are written for
  their project, and scripts on PATH are already in history when run. If
  a real lookup misses something in a script, the cheap form is the one
  used for aliases: the row is the script name, the note its header
  comments, for registered scripts only. On the eval sets notes supply 5 benchmark answers;
  without them benchmark not shown goes 14 -> 16, the rest unchanged.
- **Recipe files** (justfiles, Makefiles; agreed 2026-11-20): a recipe line
  ending in `\` is joined with the lines it continues on; the recipe
  prefixes (`@ -`, and `+` in Makefiles) are stripped once, from the start
  of the joined command; in Makefiles `$$` becomes `$` and `$(VAR)` is
  left as written. Only single simple commands are kept: a joined line
  that starts with a shell keyword (if, for, while, ...) or has an
  unquoted `;`, `&&` or `||` is dropped whole, not split (a real Makefile
  tested 2026-11-18 gave 86 rows, ~60 of them shell fragments like `fi`).
  Splitting such lines into their commands was the other option; not
  needed so far (shell scripts, its main use, are parked). `echo` lines are dropped too: progress
  messages, and merged with history echoes they made a top row (`echo
  <STR> x11`, 2026-11-20). The note is `just|make <recipe>` plus the doc: a
  `## doc` on a Makefile target line, else the comment line directly above
  the recipe (a blank line in between ends it, so section dividers are not
  taken). Makefile pattern rules (`%.o:`) and special targets (`.PHONY:`)
  are skipped.
- **Git aliases** (agreed 2026-11-20): the `[alias]` section of a git
  config file (`.gitconfig`, `.git_aliases`, `git/config`; `[include]` is
  not followed, so an included file is registered itself). The row is what
  you type, `git <alias>`, not the body: in a real aliases file the most
  used and most useful aliases were `!` shell functions (`!f() { ...; };
  f`), which the recipe rule would drop and which are not commands to
  recall anyway. The note is the comment lines directly above the alias
  (joined; a blank line ends them), the `#---` section heading the alias is
  under, then the body, then the value's own trailing comment, so an alias
  is found by what it does. A heading is context for every alias under it
  (as markdown headings are for notes), until the next heading or
  `[section]`: taken as the first alias's doc it gave `default` the words
  of `#--- fork/upstream workflow`; applied to all, "sync my fork with
  upstream" moved `git sync` from 10th to 5th (2026-11-20; not taking it
  at all: 9th). Weighing alias bodies lower was tried for that query and
  dropped: without bodies `git sync` only went 10th -> 8th; the helpers
  rank above it on their own comments. Git's quoting,
  `\` escapes and `\` continuations are decoded. All aliases are indexed,
  not only those in this machine's history: the file is shared with other
  machines, and recalling commands used elsewhere is the point. An alias
  also in history merges with that row, so its uses still count.
- **Bash aliases** (agreed 2026-11-20): `alias name='body'` lines in
  `.bash_aliases` or `.bashrc`, also inside if-blocks or after `[ -x ... ]
  &&`. As for git aliases the row is the alias name, what you type. The
  note is the comment lines above the block the alias is in (a blank line
  ends a block, so "# safety aliases" covers rm, mv and cp; bash alias
  files group by blank lines rather than `#---` headings), then the body
  and the line's trailing comment. A comment with no space after the `#`
  (`#alias x=...`, `#if ...`) is commented-out code, not a comment. An
  alias whose body starts with its own name (`ls='ls --color=auto'`,
  `rm='rm -i'`) is skipped: it only adds options, nothing to recall. Alias
  names count as installed, like commands on PATH, both when building
  (a one-off history line `histgrep ssh` is kept) and at lookup (an alias
  also typed in history merges into a history row, which must still be
  shown). They are stored with the index.
- **Labels:** a row from a recipe file or aliases is labelled "your
  Makefile", "your justfile", "your git aliases" or "your aliases" instead
  of "your notes"; history comes first when a row is in both.
- **Cleaning:** drop trivial commands (unless annotated), lines that look like
  secrets, `hint`/`hintdb` lines plus `HINTDB_IGNORE`, and one-off history
  lines whose command is not on PATH.
- **Wrappers** (`sudo`, `env`, `nice`, `watch`, `xargs` and the rest of the
  list `hint flags` uses) are skipped to find a line's command, with their
  flags and the flags' values: for both the PATH check above and the row's
  tool. Whether a wrapper's flag takes a value is read from its man page,
  as `hint flags` reads it, so `sudo -u postgres psql` is a `psql` row
  (fixed 2026-11-29: the check took `-u` as the command, so one-off lines
  were dropped, and the tool was `postgres`; 7 of 44043 lines in the
  author's history start with a wrapper and a flag). A wrapper with no man
  page has only its `-` words skipped. A wrapper that wraps nothing (`sudo
  -l`) is the command. A quoted wrapped command's first word is the
  command (`watch -n 5 "grep -c x f"`: grep; before, the tool was `5`).
  The pages are read once per process, during a build and when a guess
  has a wrapper flag; no table of wrapper flags. On the author's index
  the build took 1.46 -> 1.65 s; 5 rows gained (2 `sudo -u ... psql` now
  `psql` rows), none lost, and 4 tools that kept a quote (`'echo`) fixed.
- **Shapes:** values become placeholders (`<HOST>`, `<USER@HOST>`, `<PATH>`,
  `<FILE>`, `<STR>`, `<URL>`, `<HEX>`, `<N>`). Flags stay exactly as written.
  Quotes around a single token are ignored. A path's trailing `/` is kept
  (`<PATH>/`): it changes meaning (rsync source, symlinked directories), so
  `du -sh dir/` and `du -sh dir` stay separate rows and a merged row shows it.
  Commands with the same shape merge
  into one row with a use count, a display template (tokens that vary become
  placeholders) and two real examples. Rows are not merged any further in the
  index: grouping by flags alone (tried 2026-11-16) merged commands whose
  positional words matter (`docker exec -it ollama ollama list` / `... ps`,
  `mount -t cifs` / `-t nfs`, `git rev-parse --short HEAD` / `origin/main`).
- **Source:** each row records the source files it came from, for the
  "found in <source>" message, `--show`'s `# from` lines and `hintdb
  stats`, which counts per file the entries and those from that file
  only (what removing the source would drop). A first view of whether a
  source earns its place; which sources' rows actually answer questions
  needs the query log or the per-source eval.
- **Notes:** a note belongs to the variant it came from. It appears on a merged
  row only when variants carrying it make up at least half the uses; otherwise
  it is shown only next to its own example. All notes stay searchable:
  history comments and text from notes files go in separate columns, so
  bm25 can weigh history comments more.
- **Rebuilds:** always full, into a temp file, then an atomic replace. A
  rebuild is triggered automatically when a source file, the man-db index, the
  schema version or `HINTDB_IGNORE` changes.

## Query log

- **Purpose:** a record of real lookups, for looking up past answers
  (`hint history`), per-source usage, and the question that
  `hint remember` answers (see Remember).
- **Written by `hintdb find`** from the command line, after the answer is
  printed, one JSON line per lookup: `time` (local, ISO), `query`,
  `guesses` (as passed), `printed` (the lines exactly as shown) and `rows`
  (each of the user's printed rows, then the "not installed" ones, as
  `{"line", "sources"}`). Lookups that printed nothing are logged too. The
  `find()` function itself does not log, so eval runs that call it do not
  fill the log.
- **On by default** at `~/.local/share/hintdb/queries.jsonl` (`HINTDB_LOG`;
  `/dev/null` turns it off). Mode 0600. One `O_APPEND` write per lookup, so
  several terminals do not interleave. A failed write only warns. No
  rotation for now: one line per lookup stays small.
- **Read by `hintdb log`**, the last N matching lookups (`--last`,
  default 10; `--all` for `hint grep`), oldest first like `history |
  tail`; `--count` prints the
  number of lookups instead. Matching: every word (a quoted phrase is its
  words), case-insensitive plain substrings. Exit 1 when nothing matches,
  like grep. No model call.
  - A lookup matches when its question or a command it printed contains
    the words. One line per lookup: number, time, question; then,
    indented, each printed command that matched (its text or its status
    comment; the labels "your history xN", "your notes", "your Makefile",
    "your justfile", "model suggestion" are not matched, or `history
    history` would match every row). A command printed twice by one lookup
    is shown once; commands are never truncated.
  - Merged 2026-11-26 from two forms: `hint history WORD` matched only the
    question, and `hint search WORD` (`--printed`) grepped the printed
    commands, one line per command with its newest lookup and a count of
    lookups. "Search" was the wrong word next to hint itself, which is the
    search, and the two forms plus `-H`/`-S` flags for several words were
    more to learn than the task needs: recall starts with the command, and
    finding a past lookup by anything in it covers both (the author:
    "simple is best"). The per-command count was given up. The same day
    the matching moved from `hint history WORD` to `hint grep WORD`, and
    `history` went back to only listing (see "`hint` forms").
  - `--show N`: the full entry N, as printed then, with `# from <files>`
    (home as `~`) after each of the user's rows, from the log's `rows`:
    bad rows are better fixed in their source than hidden, and this is
    how to find the source.
  - `--delete N[,N|N-M]...`: blanks the entries' lines, so other numbers do
    not change (deleting 41 then 42 deletes the 42 that was shown). Every
    single number must be an entry or nothing is deleted (a mistyped
    number deletes nothing); a range deletes the entries in it. The file
    is rewritten in place under an exclusive `flock`, and every append
    takes the same lock, so a lookup in another terminal waits instead of
    being lost. No backup copy: it prints what it deleted. Agreed 2026-11-20 for lookups that went to the
    model by mistake; bad index rows are better fixed in their source.
  An entry's number is its line in the file: stable while the log is only
  appended to; damaged and deleted lines are skipped but keep their
  numbers. Agreed
  2026-11-20: printing every answer in full made the list unusable within
  a day, so lists are one line per item and the full answer is asked for
  by number.
- **`hint` forms** (split 2026-11-26). `hint history [N]` lists, like
  bash `history`: the last 10 lookups, or the last N; `-s/--show NUM` and
  `-d/--delete NUMS` (alone). It takes no word: `hint history ssh` says to
  use `hint grep ssh`. `hint grep [-c] WORD` finds: every lookup whose
  question or printed commands contain WORD (a quoted phrase: all its
  words), with the matching commands; a number is a word (`hint grep
  5432`); `-c` prints the number of lookups. Each is a command when at
  most one plain word follows; two or more make the line a question, so
  "history without duplicates" and "grep recursively for a word" are
  asked as usual. An unknown option prints the usage; `hint search ...`
  and `hint -H ...` are questions, like any other first word. `help` is a
  command only alone.
  Why: one command that both listed and searched (`history [OPTIONS]
  [WORD|N]`, with `-n/--last N`) mixed two jobs. Its lone number meant
  "the last N", so a number could not be searched for, and `-n N` next to
  bash's own `history N` kept tripping the author up (`history -n 10` is
  not "the last 10" in bash). Listing and finding are now separate, each
  in its familiar form: `history N` as in bash, and `grep` as in `history
  | grep` (the author prefers orthogonal commands). `search` was not
  taken for the finding command: plain hint is the search. Before
  2026-11-26 there were also `hint search WORD` (printed commands only)
  and `-H`/`-S` flags for several words.
  Agreed 2026-11-20: a reserved word that swallowed questions would fail
  silently, giving the wrong kind of answer, so the word forms are kept
  to one plain word (a real question leads with words, "what does
  history -c do"); a miss there says how to ask it as a question instead.
  `hint history` alone first printed the usage; once lists were one line
  per lookup, the author wanted it to list like bash (2026-11-20). `hint
  help` is the way to the usage.
- **Private:** like shell history it holds the user's commands; it stays
  local and is never committed. Tests point it into their scratch directory.

## Remember

Agreed and built 2026-11-26. Named `hint answer` at first; renamed the
same day to `hint remember`, which pairs with `hint forget` and says what
it does (the author). The file and `HINTDB_ANSWERS` keep their name: they hold
answers to questions.

- **Purpose:** once the user has run the command that answers the
  question (one hint printed, one they changed, or one found some other
  way), `hint remember` saves the question as a comment on that command,
  so the next similar question finds it first. Not only for misses (the
  author, 2026-11-27): the usual case is a lookup that led to the answer
  without printing it first. A wrong tool guess was
  behind most misses (26 of 30, 2026-11-18); with the question's words on
  the user's row, the row is found even when the model guesses the same
  wrong tool again. It works like a `# comment` the user writes in
  history: the user's own words on the user's own command.
- **Not a change to the guess.** The model's prompt and reply are
  untouched, and there is no extra model call. Past (question, command)
  pairs as worked examples in the prompt were considered and not taken:
  worked examples were tried and rejected (see Lookup), and examples that
  change with every lookup would be hard to measure. This is a match
  change and is measured as one.
- **Explicit, never automatic.** Learning from whatever was run after a
  lookup was rejected: a mistyped flag would be remembered, and with
  several terminals writing to one history file the lines after a lookup
  may come from another terminal.
- **Form:** `hint remember [TOOL]`. Same rule as `history` and `grep`: a
  command when at most one plain word follows, a question with two or
  more (`hint remember my ssh key passphrase` is a question).
- **The exact command** (added 2026-11-29): `hint remember -- COMMAND...`
  saves the command given, not one picked from the history; the prompt
  and the editable line are as usual. It needs a last question, not a
  history line, so the history file is not read.
- **Did you mean** (added 2026-11-29): two or more words whose first is a
  command on PATH (`command -v`) may be a command line or a question.
  hint does neither: it prints both forms (`hint remember -- WORDS`,
  `hint "remember WORDS"`) and exits 2, with no model call and nothing
  logged. Why: the author typed `hint forget nvidia-smi --query-gpu`; it
  was asked as a question, became the last lookup, and the next `hint
  remember` offered to save its answer to "forget nvidia-smi --query-gpu".
  A reminder after the lookup would not undo that. Asking the user rather
  than guessing (the author: "a 'did you mean...' kind of thing"); a rule
  that took the line as a command when a word starts with `-` was
  considered and not taken. One word stays `[TOOL]` (`hint forget
  nvidia-smi` is not affected). Not done for `history` and `grep`: no
  problem seen there.
- **Usual sequence:** `hint QUESTION`, then the user tries commands until
  one works, then `hint remember`. The user is not expected to do other work
  in between, so the answer is taken to belong to the last lookup.
- **The question:** the last lookup in the query log, as hint received it.
  It is shown at the prompt, so a lookup made from another terminal in the
  meantime is seen and cancelled.
- **The history file read** is the one bash is writing now: `$HISTFILE` if
  it is exported, else `~/.bash_history` (the rule `hintdb` uses to
  register history on first use). It is never chosen from the registered
  sources: other history files there (old ones, other machines') are for
  reference, not the current session. A history file elsewhere needs
  `export HISTFILE` in `.bashrc`. Reading it does not require it to be a
  registered source.
- **Not written yet:** a script cannot read the shell's history in memory,
  only the file. If the file was last modified before the last lookup's
  time, the commands run since are not in it; hint says so, suggests
  `history -a; hint remember`, and exits 1 without a prompt. With `history
  -a` in `PROMPT_COMMAND` (the README's setup) the file is always current.
  Without it (servers), the documented form is `history -a; hint remember`,
  not an alias: an alias line would itself be taken as the last command.
  The check can miss: if another shell writes the file (e.g. on exit)
  between the lookup and the answer, the file is newer but this session's
  lines are not in it, and the prompt offers an older command, which the
  user sees and cancels.
- **Which line.** The file is read from the end. Timestamp lines
  (`#1700000000`) are skipped. Each line is split into its commands as the
  index does (`|`, `;`, `&&`, `||`; `sudo`, `env` and the like skipped; a
  command's path dropped, so `/usr/sbin/ss` is `ss`), except that an
  unquoted `;`, `|` or `&` also separates when it touches a word: the
  index's tokens keep `-a;` whole, so `history -a;hint remember` was not
  seen as running `hint` (found by the tests). The index is unchanged.
  - **After the question** (changed 2026-11-26, from real use): only the
    lines after the question's own `hint` line count. The question is the
    last line whose words, split as the shell does (`shlex`), are `hint`
    followed by the logged question (hint logs `"$*"`, so quotes and
    spacing do not matter). `hint remember` takes the **last** of those lines
    (what finally worked), `hint forget` the **first** (the suggestion run
    right after asking). Nothing run since the question: says so, exit 1;
    lines from before the question are never offered.
    Why: the first version took the newest line anywhere, skipping
    `history`/`fc` lines (so the `history -a` typed before `hint remember`
    was not taken). In real use, after `hint show me the last history
    items`, `history -n 10` (wrong), `man history`, `history --help`, plain
    `hint forget` skipped every history line and offered `docker stop ...`
    from before the question, and `hint forget history` offered `history
    --help`. Matching the question's line was first rejected as fragile;
    splitting it as the shell does makes it reliable.
  - Always skipped: lines that run `hint` (the `hint remember` line itself,
    in case `history -a` wrote it; not checked on a real terminal), and,
    without TOOL, trivial lines by the index's rule (`cd /etc`, `man
    history`). History and `fc` lines count: `history -n 10` and `fc -ln
    -10` are lines one forgets or answers with, and the `history -a` before
    `hint remember` is on the same line as hint or comes after the answer.
    When only trivial lines follow the question, the message lists them,
    each with the command that takes it (`history 10   hint remember
    history`): in real use the answer was `history 10`, followed by `vim
    ~/.bash_history`, and "no command since you asked" did not say why
    (2026-11-26). The rule stays: without it `vim ~/.bash_history` would
    have been offered.
  - With TOOL: the last (answer) or first (forget) line after the question
    in which any command is TOOL, with nothing else skipped: naming the
    tool means that tool is wanted, so `hint remember history` finds
    `history -d 1234` and `hint remember grep` finds `ps aux | grep nginx`.
  - **Question not in the file** (asked in another terminal, or quotes
    `shlex` cannot split): the newest line anywhere, skipping also lines
    made only of `history` and `fc` commands, as in the first version. The
    prompt says the question was not found and this is the newest command.
- **Prompt:** the question, then the command on an editable line (`read -e
  -i` from the terminal), so a typo or a one-off value can be fixed before
  saving. Enter saves, Ctrl-C or an empty line cancels. A line under the
  question says so, and how to reach another line: edit it, or (when no
  TOOL was given) `hint remember TOOL` (the author, 2026-11-26). `hint forget`
  says the same, with "Enter marks it WRONG". All three headers name the
  question the same way, as typed, with its number in the query log (the
  number `hint history` lists): `remember as the answer to "QUESTION"
  (lookup N):`, `which command? the first after "QUESTION" (lookup N):`,
  `which command? from "QUESTION" (lookup N):` (made consistent
  2026-11-26: only remember showed the number, and only forget put `hint`
  in front of the question).
- **Saved:** the whole line as edited, not only the TOOL part, so it has
  the shape of the user's existing row and merges with it. One line
  `COMMAND  # QUESTION` appended to the answers file: `HINTDB_ANSWERS`,
  default `~/.local/share/hintdb/answers` (`/dev/null` turns answers off).
  Mode 0600, one `O_APPEND` write under `flock`, as for the query log.
  Answers are per machine, like the index. To undo one, edit the file.
- **In the index:** built in, like the query log, not registered in the
  sources file: hint does not edit the user's sources, and a missing
  answers file means no answers yet rather than a "source missing"
  warning. `hintdb` includes the file whenever it exists, parsed as
  history: its comment is searched as a history comment (weight 1.5), it
  merges with the row of the same shape, and the row is labelled "your
  history xN"; the answer adds 1 to the use count (a tie-breaker only;
  accepted). `hintdb sources` lists it on a line of its own, marked as
  built in; `hintdb stats` and `hint history --show` name it like any
  source. It is part of the fingerprint, so the next lookup rebuilds. No
  cleaning, shape or note rule changes, so no schema bump.
- **Limits:** it helps only when a similar question is asked again; the
  first miss is still a miss. A command typed over several lines is one
  line in the history file with bash's defaults (`cmdhist` on: a loop is
  joined with `;`, a `\` continuation is joined too; checked with bash
  5.3). Only with `shopt -s lithist` is it written as several lines, so
  the last line may be a fragment (`done`); the prompt shows it, to be
  fixed there or cancelled. The index has the same limit.
- **Tests** point `HINTDB_ANSWERS`, `HINTDB_LOG`, `HISTFILE` and the index
  into the scratch directory, like the other checks.

## Forget

First built 2026-11-26 as read-only (it listed where the command is, for
the user to delete or mark it); changed the same day to save a WRONG mark
to hint's own file (agreed and built). Both are described below,
since the second rests on what the first found.

- **Purpose:** a wrong line that keeps coming up (`history -n 10`: `-n`
  takes no count) feeds itself. It looks right, so it gets run, so it is
  in history once more, with a higher use count and a more trusted
  `xN`. Bash history has the same loop for up-arrow and Ctrl-R. The typo
  rule cannot catch it: the command is installed, and wrong flags cannot
  be told without per-tool flag tables. `hint forget` marks the command
  WRONG (see "WRONG marker"), so hint stops showing it.
- **Saves the mark to hint's own file, never edits a source.** `hint
  forget` appends one line, `COMMAND  # WRONG!` or `COMMAND  # WRONG:
  REASON`, to the wrong file: `HINTDB_WRONG`, default
  `~/.local/share/hintdb/wrong` (`/dev/null` turns it off). Mode 0600, one
  `O_APPEND` write under `flock`, as for the answers file. It is built in
  like the answers file (included whenever it exists, read as history,
  listed by `hintdb sources`), so the existing marker rule applies with no
  new rule: the command is dropped from every source, and a model guess of
  it is labelled. Undo: delete its line.
  - **Why a file of its own**, not the answers file: each file holds what
    one command saved (`cat` shows what was marked), no "answers" file
    holding marks, and no remembered and marked copy of one command in
    the same file.
  - **How it got here:** first read-only, because the author chose safety
    over convenience; considered then and not taken: a stored forget
    list (a line wrong for one question may be right for another, and a
    mistaken forget would hide it with no sign), and printing a `sed -i`
    command to remove the line from history (it worked when tested, but a
    generated pattern must escape every special character). The
    read-only version listed the lines and printed the steps for editing
    bash history safely; real use then showed that deleting the first of
    several listed lines shifted the others, and the WRONG marker made
    marking possible. With the marker, the stored list's objection no
    longer holds: a mark says the command is wrong in itself, is listed
    by `hintdb stats`, labels a model guess of it, and is undone by
    deleting a line. Saving it to hint's own file needs no editing of
    bash history at all (the author, 2026-11-26: "save the mark to hint's own
    file").
- **Form:** `hint forget [TOOL]`, parsed like `hint remember`: a command
  when at most one plain word follows, a question with two or more, and
  the same did-you-mean (see Remember). `hint forget -- COMMAND...` offers
  the command given instead of a line from the history; no question is
  needed.
- **Picking the line:** as for `hint remember` (see "Which line"), but the
  **first** line after the last question, or the first TOOL line: the
  suggestion that looked right and was run right after asking. Also the
  check that the history file was written since the last lookup, when
  there is one. A question is not required: with none in the log, or none
  found in the file, the newest line is offered. The prompt says where it
  started: `which command? the first after "QUESTION" (lookup N):`. The line is
  editable, so `hint forget history` plus an edit reaches a line that was
  not run this time. Enter goes on; an empty line or Ctrl-C cancels.
- **From the last lookup's output** (added 2026-11-26; user: "I see
  something is wrong and mark it without adding it to my history"): when
  nothing was run after the question (no line, or only trivial ones), or
  the history file was not written since it (a server without `history
  -a`), `hint forget` lists the commands the last lookup printed,
  numbered, from the query log, and asks for a number; the chosen command
  then goes to the editable line as usual. Listed: the user's rows and the
  model's guesses (also "not installed" ones), in printed order, once
  each; not status lines, not rows shown as templates (`user@<HOST>`: a
  mark needs one exact command), not commands already marked. A number
  not in the list, or an empty answer, saves nothing. With a TOOL the
  list is not offered: a TOOL names a line in the history. A `hint forget
  N` form (the Nth printed command, without the list) was considered and
  not taken: the author found it confusing next to `hint forget TOOL`.
- **Reason:** a second prompt, `reason (optional, Enter for none):`. Enter
  saves `# WRONG!`; a reason saves `# WRONG: REASON`. Ctrl-C cancels, and
  nothing is saved.
- **Already marked:** if the command is marked in any history-kind file
  (the wrong file, bash history, another history, the answers file), hint
  says where (`history -n 10 is already marked WRONG: ~/.bash_history line
  43870`) and saves nothing.
- **Exact line only.** The index merges lines of the same shape into one
  row, and hint may show the row as a template (`ssh ... user@<HOST>`).
  `hint forget` marks one exact command (runs of spaces as one); other
  commands of the same shape stay.
- **Output after saving, short:**

      saved: history -n 10  # WRONG: -n takes no count
      hint now hides it. It is still in your history (up-arrow, Ctrl-R):
        ~/.bash_history  lines 2, 4
      Delete those lines to clean it up there too; see the README for
      editing history safely.

  One file per line, as in the `--where` listing: wrapped as running
  text, a long path broke the sentence (seen in testing, 2026-11-26).

  The "still in" lines list the copies in the live history and in the
  registered sources, found as the read-only version did: in history-kind
  files a line whose command (comment dropped, runs of spaces as one)
  equals the chosen one; in other files a line containing it (notes put
  commands in code blocks or after `$ `). The live history comes first,
  registered or not. With no copies anywhere, only the first two lines
  are printed. The full steps for editing bash history moved to the
  README: printed after every mark they were long for something optional.
- **Editing bash history safely** (now in the README; tested 2026-11-26,
  two interactive bash 5.3 shells under pseudo-terminals sharing one file,
  `histappend`, `PROMPT_COMMAND="history -a"`):
  1. `history -a` first, or the session's unwritten lines are lost by the
     reload;
  2. edit the file and save it soon: an editor open on the file overwrites
     lines other terminals append meanwhile (vim warns, other editors may
     not);
  3. in this terminal and every other open one, ` history -a; history -c;
     history -r` (leading space: not saved, with `ignorespace`). A shell
     keeps a removed line in memory until reloaded, but with `histappend`
     does not write it back. Bash counts the lines of the file it has
     read: after k lines were deleted, `history -n` in another terminal
     skipped the next k new lines (they stay in the file but never reach
     that terminal), while `history -c; history -r` loaded every line and
     none of the deleted ones. Delete from the last listed line up, so the
     other line numbers stay right.
  The steps name plain bash commands, not aliases a user may have.
- **Afterwards:** the wrong file has changed, so the next lookup rebuilds
  the index without the command. `hintdb forget --where` stays for the
  listing (debugging, and the "still in" line).
- **Limits:** a Makefile recipe joined from `\` lines is not found in the
  listing (the file holds it in pieces). Matching other files by
  substring can list a longer line that contains the command.
- **Tests** use fixture sources, a scratch history file, and
  `HINTDB_WRONG` in the scratch directory.

## WRONG marker

Agreed and built 2026-11-26.

- **Purpose:** a command that is wrong in itself (`history -n 10`: `-n`
  takes no count) is marked where it is, and hint stops showing it for
  every question. A command that is right but not for this question is a
  different case: `hint remember` puts the question's words on the right
  command instead, and nothing is hidden (the author, 2026-11-26).
- **The mark:** a trailing comment on a line in a history-kind file (bash
  history, other history files, the answers file, and the wrong file that
  `hint forget` writes) whose text starts with
  `WRONG` as a whole word, in capitals: followed by the end of the
  comment, punctuation or a space. So `history -n 10  # WRONG!`, `# WRONG`
  and `# WRONG: -n takes no count` mark the command, with room for a
  reason; `# fix wrong permissions` and `# Wrong!` do not. `# WRONG
  permissions fixed` does: capitals at the start of a comment are the
  signal, not the words after.
- **Not taken:**
  - free words such as "wrong", "broken", "doesn't work" anywhere in a
    comment: `chmod -R u+w dir  # fix wrong permissions` uses the word
    for the problem, not the command;
  - a comment line typed at the prompt (`# WRONG: history -n 10`; tested:
    bash saves it and runs nothing, not even `$(...)` or redirections in
    it): the author found it unnatural, and marks are added while editing
    the history file anyway, from `hint forget`'s line numbers;
  - marks in notes files: notes are the user's own files, and deleting
    the line there is simple;
  - pushing a marked command down instead of dropping it: a command wrong
    in itself has no good place in the list.
- **Effect** (a cleaning rule, so `SCHEMA_VERSION` is bumped): the build
  first collects the marked commands (the command part of each marked
  line, runs of spaces as one), then skips every line, from every source
  and of every kind, whose command is marked. Exact command only: other
  commands of the same shape stay (`history -n` when `history -n 10` is
  marked). Copies run later are dropped too, which breaks the loop of a
  wrong line coming back every time it is run.
- **Why mark rather than delete:** the mark stays next to the command,
  with its reason (Ctrl-R shows it); running it again does not bring it
  back; one marked copy is enough; and the line numbers `hint forget`
  printed stay right. Deleting a line shifts every later line up: the
  user deleted the first of several listed lines and the others were then
  wrong (2026-11-26).
- **A trace:** `hintdb stats` lists the marked commands, each with the
  file and line of its mark and the reason. Undo: remove the comment.
- **When the model suggests a marked command** (added 2026-11-26, from
  real use: the mark removed the user's row, and the model then printed
  `history -n 10` second, as a plain suggestion): the guess is printed
  after the other guesses, never first or second, labelled with the mark's
  comment first, so it reads as a verdict and a reason shows: `# WRONG!
  (model suggestion, marked by you)`, `# WRONG: -n takes no count (model
  suggestion, marked by you)`. Its tool, flags and words still guide the search: the tool is
  usually right, only the command is wrong. When no installed command was
  found, the model's list says `(WRONG!, marked by you)` after it.
  `--debug` names marked guesses. The marks are kept in the index's meta.
- **In `hint forget`:** it saves the mark to hint's own wrong file (see
  Forget). When the command is already marked anywhere, it says where, so
  the mark can be found to undo it, and saves nothing. (The read-only
  version suggested adding `# WRONG!` to a history line by hand, or
  deleting the lines from the last one up.) A mark added by hand to a
  history line works the same as one saved by `hint forget`.
- **Tests:** marks in fixture history lines (`# WRONG`, `# WRONG!`,
  `# WRONG: reason`, and the near misses above), a copy of the command in
  a notes file and another history file, `hintdb stats`, `hint forget`.

## Flags

Proposed 2026-11-26, built 2026-11-27 (`hintdb flags`, called by `hint
flags`). Checked against about 30 real pages (ss, nc, lsof, sudo, psql, tar,
git-commit, kubectl-get, curl, rsync, journalctl, dig, find, ...).

- **Purpose:** hint often finds the right tool in the wrong form. For "how
  do I connect to port 4567" the model gave `nc -l 4567`, and `-l`
  listens rather than connects. `hint flags` says what each flag in a
  command does, from the tool's own documentation, so a suggestion can be
  checked before it is run. A wrong command that gets run goes into
  history and comes back (see WRONG marker).
- **Form:** `hint flags COMMAND...`, with the command as words, or quoted
  when it has a pipe or `;`, so the shell doesn't act on them:
  `hint flags nc -l 4567`, `hint flags 'sudo lsof -i -P -n | grep LISTEN'`.
  Each command in a pipeline or list is explained in turn. Wrappers
  (`sudo`, `env`, `time`, and so on, the same list the index uses) without
  flags are skipped, so the tool after them is explained. A wrapper with
  flags (`sudo -u postgres psql`, `nice -n 19 ionice -c 3 rsync`) has its
  own flags explained too; the wrapped command starts at the first word
  after them that is not a flag's value (below).
- **Where the text comes from:** no model call. A 3b model explaining
  flags makes the same kind of mistake the command is checked for.
  - a bash builtin (`history`, `read`, `cd`): `help TOOL`. `hint flags
    history -n 10` shows `-n  read all history lines not already read from
    the history file`, which takes no count;
  - otherwise the man page, rendered as plain ASCII (`LC_ALL=C`,
    `MANWIDTH=80`, `man --nh --nj` so words are not hyphenated across
    lines nor spaced out, overstrikes removed). A subcommand's own page is
    tried first: `git commit -a` reads `git-commit(1)`, then `git(1)`, and
    the flags are shown as `git commit -a`;
  - never `TOOL --help`: it runs the program that is being checked.
- **Finding a flag:** an option line is one whose text before the first tab
  or double space is a comma-separated list of items that all start with
  `-` (`-u user, --user=user`); the flag must be one of its items, so a long
  flag finds `-l, --listening` too. Of the option lines naming the flag,
  the least indented is the entry: an option list is less indented than
  the text that mentions a flag at the start of a line. Option lines
  stacked with no text between them (psql's `-c command` over
  `--command=command`) are one entry. The description is the text after
  the gap on the flag's line (BSD: `-l` then a tab) and the lines below,
  up to a blank line, the next option line or a line indented less than
  the flag's line; GNU pages put it on deeper lines, generated pages
  (kubectl-get) at the same indent. A hyphen at a line end is kept as a
  real one (`go-` + `template`). Shown cut after 4 lines, with `...`.
  A spec that is one bracketed list, as unzip and zipinfo write their
  options (`[-d exdir]`), is read as that list (the author's choice,
  2026-11-27; no other page among 600 in man1 does this). Option lines
  longer than the column are printed whole on their own line (ffmpeg,
  ssh `-L`), as the page writes them (the author's choice).
  - `--name=value` is looked up as `--name`;
  - `-tuln` that is not in the page itself is read as getopt reads it:
    `-t -u -l -n`, and a letter that takes a value takes the rest of the
    group (`-n10`, `-xzf archive`);
  - a flag takes a value when its option line shows one (`-u user`,
    `--lines=NUM`); that value is the next word unless the flag has
    `=value` or the value was in its group, and it is not looked up
    (`head -n -5`). A value in brackets (`-i [i]`, `--color[=WHEN]`) is
    optional and never takes the next word;
  - a word starting with `+` is a flag only when the page has an option
    line for it (dig's `+short`, lsof's `+D`), so `find -mtime +30` lists
    nothing for `+30`;
  - other words that are not flags (`4567`, file names) are not listed.
- **Output:** one entry per flag, in the order typed, each with the flag
  line as the page writes it (so the long name shows too), and the
  descriptions lined up so a split group reads as one table. Text from the
  real ss(8) page:

  ```
  $ hint flags ss -tuln
  ss -t, --tcp        Display TCP sockets.
  ss -u, --udp        Display UDP sockets.
  ss -l, --listening  Display only listening sockets (these are omitted by
                      default).
  ss -n, --numeric    Do not try to resolve service names. Show exact
                      bandwidth values, instead of human-readable values.
  ```

  In a pipeline each command is a group; a command with no flags
  (`grep LISTEN`) is printed with nothing under it, so it is clear it was
  not skipped. A flag not found says so: `-x: not in nc(1)`. A tool with
  no page: `kubectl: no man page or builtin help here`. Nothing is
  guessed. Exit status as grep's (the author's choice, 2026-11-27): 1 when
  a flag or a page was not found, 0 when every flag was (a command with no
  flags is not a miss). A 1 can also be a page layout the reader does not
  know, so it does not prove a flag is made up.
- **Not part of a lookup:** it reads no index and writes no query log
  entry. A lookup shows a short form of the same text under each printed
  line (see Doc notes); `hint flags` stays the full view: every line of
  an entry, misses reported, the exit status.
- **Not taken:**
  - explaining every flag of every printed line in full in normal
    output: too noisy for a list of six suggestions (doc notes show each
    flag once, one line each);
  - `hint flags N` for line N of the last lookup's output: hint's output
    is not numbered, and a numbered form was found confusing for forget;
  - asking the model, or running `--help` (above).
- **Limits:** pages with an unusual layout; tools with no page or builtin
  help; operands that are not flags (dd's `if=`, old-style `tar xvf`); a
  wrapper's quoted command (`watch 'ss -t'`) is not explained.
- **Tests:** `HINTDB_MAN` and `HINTDB_HELP` replace the man and help
  commands with `tests/fake_doc.sh`, which prints synthetic pages from
  `tests/fixtures/man` and `tests/fixtures/help`: the three layouts,
  stacked option lines, a subcommand page, values, optional values, `+`
  options and a builtin, plus grouped flags, `--name=value`, a quoted
  pipeline, wrappers with and without flags, a missing flag and a missing
  page.

## Doc notes

Proposed and agreed 2026-11-29 (the author's request: `hint flags` should
be run on the answers rather than be another manual step, with a short
synopsis of each command).

- **Purpose:** hint often finds the right tool in the wrong form (`nc -l
  4567` to connect to a port, where `-l` listens). A note under each
  printed line saying what its tool is and what its flags do lets the
  user check a line before running it, without typing `hint flags`.
- **What is shown,** under a result's status line, in print order:
  - the tool's NAME line from `man.db`, under the first row of each tool
    only. man-db's `apropos` cuts lines to the terminal width, 80 when it
    has none (a pipe, cron), so the index is built with a wide `COLUMNS`
    to keep the line whole (xrandr's was cut at `(usin...`). In a
    pipeline only the row's main tool (the one it is ranked by) gets one,
    so a pipe does not add several;
  - each flag of each command in the line (a pipeline's too), read as
    `hint flags` reads them and with its code: `-zv` as `-z` and `-v`,
    `--name=value` as `--name`, wrappers skipped, values not explained.
    A flag is shown once per lookup, at its first line: the user's rows
    are explained as well as the model's suggestions (the author's choice,
    2026-11-29), and a later line using the same flag gets nothing.
  - the text is the entry's first sentence, cut at 80 columns with
    `...`. The flag is printed as typed (`-L`), not the page's option
    line (ssh's `-L` line is longer than a screen).
- **Layout:** one blank line between results (the author's choice,
  2026-11-29: the denser forms were hard to scan). The notes are `#`
  lines indented under the status line, names lined up in a column:

  ```
  nc -l 4567
    # most likely (model suggestion)
    #   nc  arbitrary TCP and UDP connections and listens
    #   -l  Listen for an incoming connection rather than initiating a ...

  nc -zv 192.0.2.10 <N>
    # your history x3; e.g. nc -zv 192.0.2.10 22
    #   -z  Only scan for listening daemons, without sending any data to them.
    #   -v  Produce more verbose output.

  nc localhost 4567
    # model suggestion
  ```

  (Flag and NAME text from the real nc(1); the rows are examples.)
  Because each flag is shown once, a model suggestion below a row with
  the same flags gets no notes: in "ssh tunnel to postgres", `-L` is
  explained under the user's row and not under the model's `ssh -L`.
- **Where it runs:** in `hintdb find`, after the printed lines are
  chosen; ranking is unchanged. Each man page is rendered once per lookup
  (0.15-0.35 s per tool measured here; most answers have 1-3 tools), a
  builtin's text comes from `help`. No model call, as for `hint flags`.

  ```
  $ hint how do I connect to port 4567
          |
    1. model guess: nc -l 4567, nc localhost 4567        (unchanged)
          |
    2. hintdb find: rank, choose the printed lines       (unchanged)
         nc -l 4567 | nc -zv 192.0.2.10 <N> | nc localhost 4567
          |
    3. for each printed line, top to bottom:
         split into commands and flags (hint flags' code)
           nc -l 4567        -> nc: -l
           nc -zv 192.0.2.10 -> nc: -z -v
           nc localhost 4567 -> nc: (none)
         tool not seen yet? -> its NAME line from man.db
         flag not seen yet? -> the man page (rendered once per tool)
                               or help for a builtin; first sentence
          |
    4. print, a blank line between results
  ```
- **Left out without a word:** a flag not found and a tool with no page
  (`hint flags` reports both); `#`-only lines (not installed rows, the
  "no installed command found" guesses); lines marked WRONG.
  `HINTDB_NO_MAN=1` turns the notes off, as it turns off man use
  elsewhere.
- **Not yet measured:** lines added per lookup on the eval sets, and the
  time added on real answers.
- **Not taken:** adding the guessed tool's best tldr and man examples to
  a lookup (what `hint man` does) as rows of their own: measured
  2026-11-29 and rejected, see Man.
- **Tests:** `tests/fake_doc.sh` pages: a grouped flag, a flag repeated
  across rows (shown once), a pipeline row, a builtin, a flag not in the
  page, a tool with no page, and `HINTDB_NO_MAN=1`.

## Man

Proposed 2026-11-26, built 2026-11-27 (`hintdb man`, called by `hint man`).
Checked against the real tldr cache and the example sections of nc, ss,
find, git-commit, rsync, ip, journalctl and xrandr.

- **Purpose:** hint usually finds the right tool, often in the wrong form
  (`nc -l 4567` to connect to a port). `hint man` is the follow-up the user
  asks for once the tool is known: search that tool's documentation for
  the task and show the forms it gives. It is never run by a lookup by
  itself (tried and rejected, below, "Not taken"). It is for three
  cases: the doc notes show the suggested form does something else
  (`-l` listens); the user knows the tool and wants its forms without
  asking the model; the model's tool is not installed or not the one the
  user wants. The form that worked is then saved with `hint remember`.
- **Form:** `hint man TOOL WORDS...`, no quotes needed:
  `hint man nc connect to port`. When the second word names a subcommand
  page, that page is read first: `hint man git commit amend` reads
  git-commit(1), then git(1).
- **Sources,** for that tool only, read the same way as `hint flags` (and
  with the same code):
  - its tldr page, when tldr pages are installed (see below): each example
    is a passage, its description plus its command;
  - its man page's example section, headed `EXAMPLES`, `EXAMPLE` or
    `USAGE EXAMPLES`: each description plus its command. Both layouts
    occur: description first with the indented `$ command` below (nc(1)),
    or the command first with the description indented below (ss(8));
  - its option entries in the man page, or `help TOOL` for a builtin, as
    `hint flags` finds them: each entry is a passage, shown as the form
    `TOOL -FLAG` with the entry's first line as its note.
- **Reading a man page's examples:** paragraphs are runs of lines between
  blank lines; a line starting with `$ ` or the tool's name (or `sudo`) is
  a command, and a command ending in `\` takes the next line. A command's
  description is the more indented lines right below it (ss), else the
  nearest paragraph above it that is less indented (nc, also with no
  blank line between, as xrandr writes it). Bullets (`*`) and a trailing
  `:` are dropped from the description. Of a block of several commands
  (git-commit's `$ git add`, `$ git commit`), those of the tool are kept.
- **Ranking:** no model call and no index. The passages go into an
  in-memory SQLite FTS5 table (porter stemming, as the index uses, so
  "connect" matches "connection"), and the words are searched with bm25,
  with hint's stop words dropped ("how do I"). Examples (tldr and man)
  rank before option entries: a matching example is a whole form, an
  option entry is a piece of one, and an entry that mentions the task's
  words may mean the opposite (nc's `-l` says "rather than initiating a
  connection"). Its note is what lets the user see that. Up to 3
  examples are shown, then up to 2 option entries (as the sketch below
  has them): with examples always first, 5 weak examples hid `history
  -n` for "read new lines from the history file". The tool's own name is
  not a search word (every passage has it), and a subcommand word that
  named a page is not either. A note is cut at about 110 characters.
- **Output,** one hit per form with where it came from, like a lookup.
  A sketch from the real nc(1) and tldr pages:

  ```
  $ hint man nc connect to port
  nc host port >received_filename
    # tldr: Connect to a target listener on the specified port and receive a file from it
  nc -u host.example.com 53
    # man nc(1) example: Open a UDP connection to port 53 of host.example.com
  nc -l
    # man nc(1) -l: Listen for an incoming connection rather than initiating a connection ...
  ```

  A form put together from several flags is not made up: `hint man ss
  list listening ports` gives `ss -lt src :8080` (tldr) and `ss -l`
  (option entry), not `ss -tuln`. That form came from the user's history,
  which is what plain `hint` is for, and `hint flags ss -tuln` checks it.
- **tldr placeholders:** a tldr command must not be runnable as printed.
  - `{{host}}` is printed as `host`;
  - `{{[-lt|--listening --tcp]}}` (the short and long spelling of the
    same option) as the short one, `-lt`;
  - a choice, `{{--tcp|--udp|--raw|--unix}}`, as
    `<--tcp|--udp|--raw|--unix>`: printed bare, `|` would make it a
    pipeline; with `<` it fails harmlessly as a redirect if pasted.
- **tldr is optional.** The pages are read from a client's local cache,
  never fetched: the directory in `HINTDB_TLDR` when it is set (also for
  tests, so they never read the real cache), else tealdeer's
  (`~/.cache/tealdeer/tldr-pages`, the one checked here). Other clients'
  cache paths were not checked, so they are not guessed: their users set
  `HINTDB_TLDR`. Either `pages.en` or `pages` under it is read. Pages in `common` and `linux`,
  English. Without them `hint man` searches the man page and help only.
  - **Suggesting it:** when no cache is found and no example matched, the
    output ends with one line: `# no tldr pages here: install tealdeer
    (or another tldr client) and run tldr --update for more forms
    (https://github.com/tldr-pages/tldr)`. The README explains tldr and
    links the project (the author's request, 2026-11-27). It is
    only shown when the result is thin, which is when tldr would help (the
    author agreed 2026-11-27);
    no state is kept about having said it before, and on a server
    without tldr where a man example matched, nothing is said.
- **Not taken:**
  - running it during a lookup, for the first installed guess's tool with
    the question's words, and printing its best 1-2 examples (tldr and
    man EXAMPLES, not option entries) as rows of their own (the author's
    idea, measured 2026-11-29 on the 2026-11-18 snapshot and recorded
    guesses). The eval sets: no change in exact or useful first (the
    model's line for that tool is already printed), 0.6-1.2 more lines
    per question, junk and noise up (benchmark noise 263 -> 270-271,
    hold-out junk 119 -> 124-131); placed right after the model's guess,
    noise was a little lower but junk higher. An example was found for 107
    of 171 questions; against the user's command its form was closer than
    the model's guess 14 times, further 26, the same 30. On 17 tasks
    never run (judged by eye): better 4 (`comm -23` where the model had
    `-12`; `gs` where the model's `pdftk` is not installed), worse 3
    (`split -n 5` for "100MB pieces", a `dd` iso write for "wipe partition
    signatures"), mixed 1, same 7, none 2. The examples are ranked by
    shared words, not meaning: for "lines only in the first file" the
    "second file" example came first, and `ss -K` (kills sockets) came up
    for "list open ports". A wrong example next to a right one can only
    be told apart by reading the notes, which the user does anyway with
    `hint man`. Kept as a manual step (the author agreed, 2026-11-29);
  - indexing tldr as a lookup source: about 12000 rows for the tools
    installed here (1593 tools with a page), far more than the user's
    history, with a risk of pushing good rows down. Parked until
    `hint man` shows that searching across tools is needed;
  - `hint tldr TOOL`: a tldr page has at most 8 examples, and `tldr TOOL`
    already shows them;
  - one command for both `man` and `flags`: `hint man nc -l` would be
    ambiguous between explaining `-l` and searching for it.
- **Limits:** a man page without an example section gives only option
  entries; layouts other than the two above; tools with neither a man
  page nor a tldr page.
- **Tests:** the `hint flags` man and help fixtures with example sections
  in both layouts (ss's under `USAGE EXAMPLES`, nc's with a `$` prompt, a
  description right above its command and a `\` continuation), and a fake
  tldr cache in `tests/fixtures/tldr` (`HINTDB_TLDR`): a common and a
  linux page, placeholders of each kind. Checked: the limits of 3 examples
  and 2 option entries, a builtin, a subcommand page, nothing found, and
  the install note with and without a tldr cache.

## Known limitations

Listed in README.md under "Limitations". Each is addressed only when a real
query is affected.
