---
name: benchmark-local-models
description: Evaluate a new local model, quant, runtime version or server flag (MTP, n-gram, MoE, MLX vs llama.cpp) on the local M1 Max with the llamactl bench, and decide whether it becomes the default. Use when a new model or llama.cpp/MLX release comes out, when asked to compare or try local models, flags or engines, or to re-run the benchmark.
---

# Benchmark local models

The process used on 2026-12-21 to move from Qwen3.6-27B to Qwen3.8-27B + MTP.
Speed is measured by the `llamactl` bench (tasks 1–5). Quality is judged by
task 6, an unattended `pi-implement` build. Quality matters more than speed.

## Fixed constraints (the user's decisions; don't relitigate)

- Hardware: M1 Max, 64 GB, ~400 GB/s. Decode ceiling ≈ 400 ÷ model GB tok/s.
- One coding model at a time. Two slots (orchestrator + builder) sharing a
  128K context: `parallel = 2`, `ctx-size = 128000`, `kv-unified = true`.
  Without `kv-unified`, each slot gets only half.
- Dense models have been preferred. MoE did badly before, but trying it again
  through this process is fine. Judge it on task 6, not on speed.
- Q8 for comparisons, so quant doesn't confound the model.
- Keep MLX usable (`engine = "mlx"`), even while llama.cpp is faster.
- Everything goes through `~/Projects/tools/llamactl`. Profiles live in
  `~/.config/llamactl/profiles/`, models in
  `~/Library/Application Support/llama-cpp/models/`.

## 1. Update the runtime first

`update-llm` (it's in myNixOs and needs a clean `flake.lock`) moves llama.cpp,
llamactl and MLX to their newest versions, then restarts and checks. Run it
before a comparison, never during one. Every setup in a run must use the same
engine version: the CSV's `engine_version` column shows it.

## 2. Get the model and make profiles

```bash
llamactl pull <URL of .gguf>      # or OWNER/REPO for MLX; resumes
shasum -a 256 <file>              # compare to the hub's listed SHA-256
llamactl new <name> --from q38-mtp
$EDITOR ~/.config/llamactl/profiles/<name>.toml   # model =, flags
llamactl use <name> && llamactl restart && llamactl check
```

- Make one profile per setup. Speed-only variants share the model and differ
  only in flags (e.g. `x`, `x-mtp`, `x-ngram`).
- MTP: `spec-type = "draft-mtp"`, with `spec-draft-model` set to the
  **absolute** path of the separate MTP file.
- n-gram: `spec-type = "ngram-mod"`, `spec-ngram-mod-n-match = 12`,
  `spec-ngram-mod-n-min = 8`, `spec-ngram-mod-n-max = 48`. To combine:
  `"draft-mtp,ngram-mod"`.
- Copy the flag names exactly from an existing profile, and check that
  `llamactl show <name>` prints the server command you expect.
- Always include the current default as the baseline, so a regression shows up.
- Check that it fits: model + draft + KV at 128K, with ~10 GB left for the OS
  and tools. A 27B Q8 + MTP fits. Larger models need a lower quant, compared
  against the baseline at that same quant.

## 3. Speed: bench tasks 1–5 (~1.5–2 h for 5 setups)

```bash
cd ~/Projects/tools/llamactl
caffeinate -i nix develop -c python -m bench run base x x-mtp ...   # 3 rounds
nix develop -c python -m bench summary
```

- Run it in the background. It takes over the server and puts the active
  profile back afterwards. Ask the user before starting: pi can't be used
  while it runs. Keep the Mac plugged in, the lid open, and nothing heavy
  running.
- Smoke-test first with `--rounds 1 --tasks edit`, then delete those rows
  before the real run, so the CSV only holds full runs.
- When it finishes:
  - Every run should pass.
  - Speed-only variants must give an identical `output_sha` per task. If one
    differs, the flag changes output: report it, don't count it as free speed.
  - Look at `draft_accepted / draft_tokens` per task.
  - Check `prompt_tok_s` as well as `output_tok_s`.
- Commit `bench/results.csv` with a message naming the run, then push (ask).
- If you change the tasks, bump `VERSION` in `bench/tasks.py`. Rows only
  compare within one `bench_version`.

**How to read it.** What agents write: ~50% thinking, ~20% new files,
~14% edits, ~6% text. Sessions peak around 12K context (max ~71K). So weight
`debug`, `write` and `edit` most; `rewrite` matters little. Long prompts are
dominated by prompt reading, so compare `total_s` there, not tok/s.

**Baseline, run 20261221-142914 (llama.cpp b12977), output tok/s:**

| setup | debug | write | rewrite | edit | long-12k | long-32k |
|---|---|---|---|---|---|---|
| q36 | 11.8 | 11.8 | 11.8 | 12.2 | 11.0 | 10.0 |
| q36-ngram | 13.2 | 12.0 | 43.9 | 14.8 | 11.0 | 9.9 |
| q38 | 11.9 | 11.9 | 11.9 | 12.4 | 11.0 | 10.0 |
| **q38-mtp** | 24.3 | 30.3 | 32.7 | 34.8 | 18.9 | 15.7 |
| q38-mtp-ngram | 25.6 | 26.8 | 53.2 | 34.8 | 18.9 | 15.5 |

Run 20261222-094718 (same build) added: `q36-ub2048` (`ubatch-size = 2048`)
read long prompts ~14% slower (119 vs 140 tok/s at 12K), same output: rejected.
`q36-kvq8` (`cache-type-k/v = "q8_0"`) saved ~3.5 GB but no speed, and changed output:
debug ran into the 8,192-token limit and failed. Rejected. `q38-mtp-medium` and
`q38-mtp-low` (`reasoning-effort`) matched `q38-mtp` exactly on every task except
debug, because only debug thinks; all passed. Their effect only shows in task 6.

What that run found:
- MTP gave ~2.5× on everything that matters.
- n-gram on top helped rewrites but cost ~11% on new code.
- MTP slows prompt reading by ~7%, so turns with long prompts gained nothing
  end to end.
- llama.cpp beat MLX (11.4 vs 9.8 tok/s decode, 141 vs 109 prompt).

## 4. Quality: task 6 (pi-implement rebuild of personal-kanban)

Run it for the baseline and the standouts only, one at a time. Supervise
with the **watch-agent-build** skill.

```bash
B=~/Projects/bench/task6-<date>; mkdir -p $B/watch/{reports,logs}
git clone -q ~/Projects/tools/personal-kanban $B/kanban-<profile>
cd $B/kanban-<profile> && git checkout -q -B main e263751 && git remote remove origin
# core only: Context + "## Checkpoint: core" (lines 1-350 of SPEC.md at e263751)
git show e263751:SPEC.md | sed -n '1,350p' > SPEC.md && git commit -qam "bench: spec cut to core"
llamactl use <profile> && llamactl restart
nohup caffeinate -i pi-implement SPEC.md > $B/watch/logs/<profile>.out 2>&1 &
```

- Never work in the real repo. Each copy has no remote. Reset point: the
  "spec cut" commit (core) or e263751 (full build).
- The spec is pinned at e263751 (local branch `bench-task6`: 9b9b617 plus a
  validation fix). Record it in the `spec` column. Rows with `9b9b617` used the
  pre-fix spec: its cli and packaging validation blocks span lines, but
  pi-orchestrator runs each validation line in its own `sh -c`, so the pre-check
  on those checkpoints could never pass. Core is unaffected. Full builds on
  9b9b617 that reached cli are not comparable on cli time with later ones.
- Start with `core`. The full build (the whole SPEC.md, gate `just validate`;
  the original took ~11 h) is only for the winner, overnight.
- The real log is the pi session JSONL:
  `~/.pi/agent/sessions/--Users-<you>-Projects-bench-...--/`. The nohup
  output stays empty. Liveness = `next_token.n_decoded` rising on
  `localhost:8080/slots`. `llamacpp:tokens_predicted_total` on `/metrics`
  only updates when a request ends, so it sits flat through a long generation.
- Verify it yourself:
  `nix develop -c cargo test core::` and
  `nix develop -c cargo clippy -- -D warnings`.
- Record:
  - wall time
  - restarts
  - builder/reviewer rounds
  - commits
  - test count
  - anything odd: loops, broken tool calls, spec violations

  Append one row per run to `~/Projects/tools/llamactl/bench/task6.csv`
  (the column list is in the task 6 watch directive), and write the story in
  `$B/watch/SUMMARY.md`. Wall time runs from the first launch, so restarts
  count against it; retries are a result, not noise.
- Before starting, check for leftover `pi` processes from old builds
  (`pgrep -fl libexec/pi/pi`), since they can share the server. Ask before
  killing them.

**Baseline task 6 `core` (2026-12-21):** q38-mtp 59 min, 0 retries, 75 tests,
52.7K tokens generated; q36 31 min, 0 retries, 66 tests, 16.5K tokens. Faster
decode didn't mean a faster build: 3.8 generated about 3x the tokens. Compare
tokens generated as well as wall time.

**Baseline task 6 full build (overnight 2026-12-21/22, 8 h cap):** q36 passed core,
shell, cli and tui (34 m, 2 h 05 m, 1 h 33 m, 2 h 12 m) and built packaging but timed
out before review; 151 tests. q38-mtp passed core and shell (47 m, 3 h 18 m), then
looped on cli (four builders, zero writes) and was stopped. 3.6 won despite slower
decoding. Watch per-builder write counts: zero writes across fresh builders is the
loop signature.

**Per-role thinking, full builds (2026-12-22/23, spec 9b9b617, n=1):** low/low/low
crashed in shell (buggy code, context overflow). medium/medium/medium was fastest to cli
(4 h 17) but stalled on tui: builders hit pi's 16,384-token output cap while thinking
through the whole TUI. xhigh/medium/xhigh passed core, shell, cli and tui (6 h 55), and
its packaging validation passed unreviewed; 106 tests. q36 is still the default. Next:
repeat medium and mixed on e263751.

## 5. Decide and report

- **Make it the default** (`llamactl use <profile> && llamactl restart`) only
  if task 6 quality is at least as good as the current default. The user may
  switch early on speed, as they did with q38-mtp.
- Report to the user:
  - one table per stage
  - the `output_sha` check
  - a recommendation
- Update the memory file `llamactl-project.md` with the run id and the
  headline numbers.
- Update this skill's baseline table when the default changes.

## Pitfalls seen before

- `llamactl mem` leaves out mmapped weights.
- `llamactl check` reports the running server's version.
- zsh: quote URLs with `?`; write `"${R}:src"`, not `$R:src`.
- Thinking tasks need a large `max_tokens`: debug used 3.8K of 4K before it
  was raised to 8K.
- A lower token count on `debug` (3.8 needed 999 tokens vs 3.6's 3,819) is a
  quality signal as well as a speed one.
- Check a new model's chat template for thinking controls. Qwen3.8's defaults to
  `reasoning_effort = xhigh` (also accepts `medium` and `low`), set with the server flag
  `--reasoning-effort` (profile key `reasoning-effort`). Qwen3.6 has only
  `enable_thinking`. `--reasoning-budget N` is a hard cap for any model.
- Thinking is set per role, per request, so test levels without new profiles:
  `PI_THINKING_ORCHESTRATOR` (default `xhigh`), `PI_THINKING_BUILDER` and
  `PI_THINKING_REVIEWER` (default: the orchestrator's level) on the `pi-implement`
  command line. pi sends the level as `chat_template_kwargs`, which beats the
  server's `--reasoning-effort`. Record it in task6.csv's `thinking` column as
  orchestrator/builder/reviewer, e.g. `xhigh/medium/xhigh`. The task 6 runs from
  before 20261223 used one level for all three roles.
- Judge task 6 code by reading it, not by test count: models differ in how many
  checks they put in one test, and `assert!(sql.contains(…))` checks count but prove
  little.
- KV-cache quantization (`cache-type-k/v = "q8_0"`) changes output: review any task 6
  build made with it more thoroughly before trusting it.
