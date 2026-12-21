# cardwright-reader

Prints one JSON snapshot of the running client's card collection, read-only.

- `src/walker/` and `src/read_budget.rs` are copied from [scry-2](https://github.com/ShawnMcCool/scry-2) `native/scry2_collection_reader` at commit 400b7dd, MIT licensed, Copyright (c) 2026 Shawn McCool. See `LICENSE-scry2`. Only the collection walk is kept; the match, account, mastery, event, cosmetics and environment walkers and the Elixir binding were left out.
- `src/windows.rs` is Cardwright's own: scry-2's Windows layer was a stub. The process is opened with `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION` only, so the reader cannot write to it.
- No client files are read (scry-2's `boot.config` build hint is skipped).

Build: `cargo build --release`.
