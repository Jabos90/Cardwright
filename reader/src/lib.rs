//! cardwright-reader: strictly read-only collection reader.
//!
//! The `walker` and `read_budget` modules are copied from scry-2's
//! `native/scry2_collection_reader` (MIT, Copyright (c) 2026 Shawn McCool,
//! see LICENSE-scry2), commit 400b7dd. Only the collection path is kept;
//! the Elixir binding and the match / account / mastery / event /
//! cosmetics / environment walkers were left out on purpose.

#![deny(clippy::panic, clippy::unwrap_used, clippy::expect_used)]

pub mod read_budget;
pub mod walker;

/// One memory region: `(start, end, perms, mapped file path)`.
pub type MapEntry = (u64, u64, String, Option<String>);

#[cfg(windows)]
pub mod windows;
