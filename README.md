# llamactl

Manages local GGUF models, `llama-server` settings and the server itself on
macOS. One server runs at a time, on `127.0.0.1:8080`.

## Models

Stored in `~/Library/Application Support/llama-cpp/models/`, named after the
file they were downloaded from.

```bash
llamactl models
llamactl pull https://huggingface.co/unsloth/Qwen3.6-27B-GGUF/resolve/main/Qwen3.6-27B-Q8_0.gguf
llamactl rm NAME
```

`pull` resumes an interrupted download when run again. It checks the size and
SHA-256 that Hugging Face publishes, and never overwrites an existing model.

## Profiles

A profile is a model plus `llama-server` flags, stored in
`~/.config/llamactl/profiles/NAME.toml`:

```toml
model = "Qwen3.6-27B-Q8_0"

[flags]                 # --name value
ctx-size = 128000
kv-unified = true       # true -> --kv-unified, false -> --no-kv-unified
```

```bash
llamactl new fast          # copy the active profile, then edit the file
llamactl show fast         # print the llama-server command it produces
llamactl use fast
llamactl restart           # changes need a restart, not a rebuild
```

The built-in [`default`](src/llamactl/profiles/default.toml) applies until you
choose another. To change it, create your own with that name:
`llamactl new default --from default`.

## Server

| Command | |
|---|---|
| `start` / `stop` / `restart` | wait until the server is ready / gone |
| `status` | active profile and server state; says if a restart is needed. Exits 1 unless ready |
| `logs` | follow `~/Library/Logs/llamactl/server.log` (previous run: `server.prev.log`) |
| `mem` | memory footprint (without memory-mapped weights) and system pressure |
| `monitor` | open the dashboard |
| `setup-harness` | add the server to pi's `models.json`; `start` then keeps its context size current |

## Install

Import `modules.darwin.llamactl` from this flake into a nix-darwin host. It
installs `llamactl`, llama.cpp from the host's nixpkgs, and a launchd agent that
runs `llamactl serve`. Models and flags are deliberately not Nix options.

## Development

`core.py` makes every decision and does no I/O. `shell.py` does the I/O.
`cli.py` parses and prints.

```bash
nix develop -c pytest
nix develop -c ruff check
```

Non-goals: running several models at once, speech-to-text (Handy manages its
own model), non-macOS hosts.
