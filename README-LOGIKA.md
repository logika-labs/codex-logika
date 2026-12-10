# Codex, instrumented with Logika

A fork of [openai/codex](https://github.com/openai/codex) at `rust-v0.175.0`, instrumented with
[Logika](https://logika.host) to show what it catches in an agent that fails without throwing. It is a
demonstration, never synced with upstream, not a maintained distribution. It is not affiliated with or endorsed
by OpenAI; "Codex" names the upstream project it is a fork of, under its Apache-2.0 licence ([LICENSE](LICENSE),
[NOTICE](NOTICE)). The files changed from upstream are those `git diff rust-v0.175.0 HEAD` lists.

Logika: the repository declares a typed ledger of the events its code emits (`logika.json`), the code emits them
as plain OpenTelemetry spans, and Logika judges the stream against the ledger's rules and raises issues.

## What was changed

**Phone-homes off.** The fork sends nothing to OpenAI's telemetry endpoints, in any build:

- Statsig metrics (`codex-rs/otel/src/config.rs`): the built-in Statsig exporter, on by default in release
  builds, resolves to no exporter; its endpoint and key are gone.
- Statsig feature gates (`codex-rs/statsig/src/lib.rs`): the HTTP adapter refuses every request, so no gate is
  fetched and no exposure logged; gates take their defaults.
- Analytics (`codex-rs/analytics/src/client.rs`): the event queue is never built, whatever `analytics` says.
- Feedback upload (`codex-rs/feedback/src/upload.rs`, `report_upload.rs`): uploads to Sentry are refused.

**OpenTelemetry 0.31 → 0.33** (`codex-rs/Cargo.toml`): `opentelemetry`, `opentelemetry_sdk`,
`opentelemetry-otlp`, `opentelemetry-appender-tracing`, `opentelemetry-semantic-conventions`,
`opentelemetry-http` to 0.33 and `tracing-opentelemetry` to 0.34, the minor Logika's Rust enhancer is built on.
Codex's own OTLP code needed two adaptations (`codex-rs/otel/src/network_policy.rs`, `otlp.rs`).

**Logika's enhancer as the process's provider** (`codex-rs/otel/src/provider.rs`, `logika.rs`). When an SDK key
is set (`OTEL_EXPORTER_OTLP_HEADERS`, which `logika test` sets), `OtelProvider::try_new_for_process`, the one
place codex-exec, the TUI and the app server build their telemetry, initialises `logika_otel` instead of
Codex's own exporters: its tracer and logger providers back the tracing layers those entry points already
install, so Codex's existing `tracing` spans flow to Logika beside the new events. The ledger is built into the
binary (`include_str!` of `logika.json`) or read from `LOGIKA_LEDGER`. Without a key, Codex's own `[otel]`
configuration works as before.

**`logika init`** at the root: `logika.json`, the `AGENTS.md` section, Claude Code and Cursor hooks and skills.
The 717 `logika check` findings in code from before Logika (Codex's own spans and swallowed errors) are marked
`// logika: legacy[…]` where they are (`grep -rn 'logika: legacy'`), so `logika check` is clean and holds new
code to the ledger.

## What is instrumented, and the rules

Each event is a `tracing::info_span!` named with the event; a moment is a span created and dropped at once.

| Event | Where | Rule |
|---|---|---|
| `patch_safety` | `core/src/safety.rs` `assess_patch_safety` | A patch is auto-approved only when every target is writable (or the policy grants the whole disk); under `never` it never asks the user; an empty patch is rejected. The writability of each target is read again, apart from the decision's shortcut. |
| `exec_policy_decision` | `core/src/exec_policy.rs` | A command matching a forbidden prefix rule is never run; under `never` a command never waits for approval; the sandbox is bypassed only on an allow rule. |
| `patch_apply`, `.chunk`, `.applied` | `apply-patch/src/lib.rs`, `file_update.rs` | Every chunk matches without rewriting lines found only by ignoring indentation (`indent_mismatched_lines = 0`); each hunk changes one file; the patch closes as applied (`chunk* applied`), within 2 minutes. |
| `model_sample`, `.retry`, `.settled` | `core/src/session/turn.rs`, `core/src/responses_retry.rs` | A retry stays within the configured retries; a retried request settles, completed or with a terminal error, within 15 minutes (follow-up rule `retries_settle`); every sample closes through `settled`. |
| `compaction`, `.replaced` | `core/src/compact.rs` | The compacted history carries a non-empty summary, and keeps a user message when there was one. |
| `rollout_close` | `rollout/src/recorder.rs` | When a session's writer ends (shutdown, or its recorder dropped), every item queued was written. |

## Build and run

Rust as `codex-rs/rust-toolchain.toml` pins; `logika-otel` comes from crates.io. The Logika CLI installs with
`curl -fsSL https://logika.host/install.sh | sh`. `logika.json` names no Logika project: `logika login` (or
`logika init`) in this repository signs in, picks or creates one, and writes its id there.

```sh
cd codex-rs
CARGO_NET_GIT_FETCH_WITH_CLI=true cargo build -p codex-exec --bin codex-exec   # system git fetches rusty_v8's submodules
cd ..
logika test "logika-demo/run.sh basic"    # basic | retry | forbidden | fuzzy | compaction
logika replay '{"on":"capture","drop":["model_sample.settled"]}'
```

`logika-demo/run.sh` runs `codex-exec` against `logika-demo/fake_responses.py`, a canned OpenAI Responses API
on localhost (model `gpt-5.5`, so Codex offers its usual tools), in a fresh git repository with a small
`shop.py`, a `CODEX_HOME` of its own and an exec policy forbidding `rm`. No real model is called: Codex speaks
only the Responses API, which Anthropic's API is not, and no local model was installed.

## What was caught

Each run below is `logika test` over one real `codex-exec` process; Codex exited 0 and reported success in all.

- **basic** (a command, a file added, an answer): no issue; every declared event but the retry, chunk and
  compaction ones seen, about 790 spans in all (Codex's own beside the ledger's).
- **forbidden** (`rm -rf build` under a `rm` forbidden rule): no issue; the decision is `forbidden` with
  `forbidden_rule_matched = true`, as the rule requires.
- **retry** (two streams cut before `response.completed`): no issue; two `retry` children (attempts 1 and 2 of
  3), then `settled completed`. Replayed with `settled` dropped, the span's paths fail and `retries_settle`
  goes pending until its 15 minutes pass; replayed with `attempt = 4`, the retry bound fails.
- **fuzzy** (a patch whose lines are one indentation level too shallow): **issue**,
  `patch_apply.chunk: indent_mismatched_lines must be 0`. `seek_sequence`'s last-resort pass, which ignores
  leading whitespace, found the lines, and the shallow lines were written back: `for item in items:` moved
  out of `def total`, breaking `shop.py`, while Codex printed the diff and "Added shipping to the total".
- **compaction** (the model answers the auto-compaction request with no message, the shape of
  openai/codex#57608): **issue**, `compaction.replaced: summary_chars must be > 0`. For a mid-turn
  compaction `run_compact_task_inner_impl` takes the summary with `unwrap_or_default()`, so the empty summary
  replaced the history silently and the turn carried on.

The rename is left for later.
