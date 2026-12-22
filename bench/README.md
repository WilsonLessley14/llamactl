# Benchmark

Compares `llamactl` profiles by running fixed tasks through the real server.

```bash
nix develop -c python -m bench run default ngram     # 3 rounds
nix develop -c python -m bench run default --rounds 1 --tasks edit
nix develop -c python -m bench summary               # the latest run
```

It takes over the server while it runs, then puts the active profile back.
Leave the Mac plugged in and otherwise idle.

| Task | Stands for | Passes when |
|---|---|---|
| `debug` | thinking, then a small fix | hidden tests pass |
| `write` | a new file from a spec | hidden tests pass |
| `rewrite` | repeating a file with a rename | the file matches exactly |
| `edit` | one `edit` tool call | it applies and tests pass |
| `long-12k`, `long-32k` | reading a lot of code first | the key names are right |

`debug` and `long-32k` take minutes, so they run in the first round only.
Passing shows a setup isn't broken. It does not rank model quality.

## results.csv

One row per task run, only ever appended to. Commit it with the change it measures.

- Compare rows only when `bench_version` matches.
- Speeds are timed by the client, the same way for every engine. `output_tok_s`
  leaves out prompt reading. `total_s` includes everything.
- `footprint_gb` leaves out memory-mapped weights, so llama.cpp shows about a
  model file less than MLX does.
- `output_sha` identifies the full reply. Answers are greedy, so flags that
  only affect speed should usually keep it the same.
- The server restarts before each round, and profiles take turns, so caches,
  heat and background work don't favour one of them.

## The process

`SKILL.md` is the whole evaluation process (runtime update, profiles, this bench,
the task 6 agent build, how to decide), written as a Claude Code skill. Install it
with `mkdir -p ~/.claude/skills/benchmark-local-models && ln -sf "$PWD/bench/SKILL.md"
~/.claude/skills/benchmark-local-models/SKILL.md`, so edits land in this repo.
