//! `cardwright-reader`: print one JSON collection snapshot of the running client, read-only.
//!
//! Usage: `cardwright-reader [--process MTGA.exe] [--budget-ms 5000] [--jump-in]`
//!
//! With `--jump-in`, prints the Jump In! packets on offer and picked in each joined event
//! instead of the collection: `{"ok":true,"mode":"jump_in","events":[{"event":...,
//! "offered":[{...}],"chosen":[{...}]}],...}`.
//!
//! With `--jump-in --watch`, looks the route up once, then follows it every second and prints a
//! line each time the packets change: the second offer appears without being logged. It ends
//! once it has printed the second offer (one packet picked: nothing new can come), when no
//! packet is on offer any more, after 10 s without one at the start, when
//! the client closes, or when its output is no longer read. After 10 minutes without a change it
//! checks that the app that started it (`--parent PID`) still runs, and ends if not.
//!
//! Output (stdout, one line):
//! - success: `{"ok":true,"source":"memory",...,"counts":{"<GrpId>":n,...}}`, exit code 0
//! - failure: `{"ok":false,"failed_check":"...","error":"...","checks":[...]}`, exit code 1
//!
//! A failure never carries card numbers: if any check fails, nothing is reported as the
//! collection (Cardwright ground rule 5).

#[cfg(not(windows))]
fn main() {
    println!(r#"{{"ok":false,"failed_check":"platform","error":"only Windows is implemented","checks":[]}}"#);
    std::process::exit(1);
}

#[cfg(windows)]
fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut process = "MTGA.exe".to_string();
    let mut budget_ms: u64 = 5000;
    let mut jump_in = false;
    let mut watch = false;
    let mut parent: Option<u32> = None;
    let mut it = args.iter();
    while let Some(a) = it.next() {
        match a.as_str() {
            "--process" => process = it.next().cloned().unwrap_or(process),
            "--budget-ms" => budget_ms = it.next().and_then(|v| v.parse().ok()).unwrap_or(budget_ms),
            "--jump-in" => jump_in = true,
            "--watch" => watch = true,
            "--parent" => parent = it.next().and_then(|v| v.parse().ok()),
            _ => {}
        }
    }
    if jump_in && watch {
        std::process::exit(scan::watch_jump_in(&process, parent));
    }
    let (out, code) = if jump_in { scan::run_jump_in(&process, budget_ms) } else { scan::run(&process, budget_ms) };
    println!("{out}");
    std::process::exit(code);
}

#[cfg(windows)]
mod scan {
    use std::collections::BTreeMap;
    use std::fmt::Write as _;
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

    use cardwright_reader::read_budget::{bounded_with_deadline, WALK_READ_BUDGET};
    use cardwright_reader::walker::jumpin::{walk_jump_in, JumpInReader, Value};
    use cardwright_reader::walker::run::{walk_collection, Snapshot, WalkError};
    use cardwright_reader::windows::{find_processes, Process};
    use cardwright_reader::MapEntry;

    struct Checks(Vec<(&'static str, bool, String)>);

    impl Checks {
        fn pass(&mut self, name: &'static str, detail: impl Into<String>) {
            self.0.push((name, true, detail.into()));
        }
        fn fail(&mut self, name: &'static str, detail: impl Into<String>) -> (String, i32) {
            let detail = detail.into();
            self.0.push((name, false, detail.clone()));
            let mut s = String::new();
            let _ = write!(s, r#"{{"ok":false,"failed_check":{},"error":{},"checks":{}}}"#,
                           js(name), js(&detail), self.json());
            (s, 1)
        }
        fn json(&self) -> String {
            let items: Vec<String> = self.0.iter()
                .map(|(n, ok, d)| format!(r#"{{"name":{},"ok":{},"detail":{}}}"#, js(n), ok, js(d)))
                .collect();
            format!("[{}]", items.join(","))
        }
    }

    fn js(s: &str) -> String {
        let mut o = String::with_capacity(s.len() + 2);
        o.push('"');
        for c in s.chars() {
            match c {
                '"' => o.push_str("\\\""),
                '\\' => o.push_str("\\\\"),
                c if (c as u32) < 0x20 => { let _ = write!(o, "\\u{:04x}", c as u32); }
                c => o.push(c),
            }
        }
        o.push('"');
        o
    }

    fn has_module(maps: &[MapEntry], name: &str) -> Option<u64> {
        let name = name.to_ascii_lowercase();
        maps.iter()
            .filter(|m| m.3.as_deref().is_some_and(|p| {
                p.rsplit(['\\', '/']).next().is_some_and(|b| b.to_ascii_lowercase() == name)
            }))
            .map(|m| m.0)
            .min()
    }

    /// The steps every mode shares: one running client, opened read-only, its modules mapped.
    fn open(process: &str, checks: &mut Checks) -> Result<(Process, Vec<MapEntry>), (String, i32)> {
        let pids = find_processes(process).map_err(|e| checks.fail("process_list", e.to_string()))?;
        let pid = match pids.as_slice() {
            [] => return Err(checks.fail("process_running", format!("{process} is not running"))),
            [one] => *one,
            many => return Err(checks.fail("process_running", format!("{} processes named {process}", many.len()))),
        };
        checks.pass("process_running", format!("pid {pid}"));
        let proc_ = Process::open_read_only(pid)
            .map_err(|e| checks.fail("open_read_only", format!("{e}; administrator rights may be needed")))?;
        checks.pass("open_read_only", "PROCESS_VM_READ | PROCESS_QUERY_INFORMATION");
        let maps = proc_.list_maps().map_err(|e| checks.fail("list_regions", e.to_string()))?;
        checks.pass("list_regions", format!("{} regions", maps.len()));
        for module in ["mono-2.0-bdwgc.dll", "UnityPlayer.dll"] {
            if has_module(&maps, module).is_none() {
                return Err(checks.fail("modules_loaded", format!("{module} not loaded")));
            }
        }
        checks.pass("modules_loaded", "mono-2.0-bdwgc.dll, UnityPlayer.dll");
        Ok((proc_, maps))
    }

    fn value_json(v: &Value) -> String {
        match v {
            Value::Str(s) => js(s),
            Value::Int(i) => i.to_string(),
            Value::Bool(b) => b.to_string(),
            Value::Strs(xs) => format!("[{}]", xs.iter().map(|s| js(s)).collect::<Vec<_>>().join(",")),
            Value::Ints(xs) => format!("[{}]", xs.iter().map(|i| i.to_string()).collect::<Vec<_>>().join(",")),
        }
    }

    fn selections_json(sel: &[cardwright_reader::walker::jumpin::Selection]) -> String {
        let items: Vec<String> = sel.iter().map(|fields| {
            let f: Vec<String> = fields.iter().map(|(k, v)| format!("{}:{}", js(k), value_json(v))).collect();
            format!("{{{}}}", f.join(","))
        }).collect();
        format!("[{}]", items.join(","))
    }

    /// `--jump-in`: the packets on offer and picked, in every joined event that has them.
    pub fn run_jump_in(process: &str, budget_ms: u64) -> (String, i32) {
        let started = Instant::now();
        let mut checks = Checks(Vec::new());
        let (proc_, maps) = match open(process, &mut checks) {
            Ok(x) => x,
            Err(out) => return out,
        };
        let counter = AtomicU64::new(0);
        let deadline = Instant::now() + Duration::from_millis(budget_ms);
        let read = |a: u64, l: usize| proc_.read(a, l);
        let bounded = bounded_with_deadline(&counter, WALK_READ_BUDGET, deadline, read);
        let walk = match walk_jump_in(&maps, bounded) {
            Ok(w) => w,
            Err(e) => return checks.fail("walk", format!("{}; {} reads", e.0, counter.load(Ordering::Relaxed))),
        };
        checks.pass("walk", format!("{} joined events, {} with Jump In! data; classes {}; skipped (no course) {}",
                                    walk.contexts, walk.events.len(), walk.classes.join(" > "), walk.skipped.join(", ")));
        let events: Vec<String> = walk.events.iter().map(|e| format!(
            r#"{{"event":{},"offered":{},"chosen":{}}}"#,
            e.event.as_deref().map_or("null".into(), js), selections_json(&e.offered), selections_json(&e.chosen),
        )).collect();
        let out = format!(
            r#"{{"ok":true,"mode":"jump_in","reader":"cardwright-reader {}","elapsed_ms":{},"reads":{},"events":[{}],"checks":{}}}"#,
            env!("CARGO_PKG_VERSION"), started.elapsed().as_millis(), counter.load(Ordering::Relaxed),
            events.join(","), checks.json(),
        );
        (out, 0)
    }

    fn events_json(events: &[cardwright_reader::walker::jumpin::EventJumpIn]) -> String {
        let items: Vec<String> = events.iter().map(|e| format!(
            r#"{{"event":{},"offered":{},"chosen":{}}}"#,
            e.event.as_deref().map_or("null".into(), js), selections_json(&e.offered), selections_json(&e.chosen),
        )).collect();
        format!("[{}]", items.join(","))
    }

    /// `--jump-in --watch`: one line per change of the packets, until none is on offer.
    pub fn watch_jump_in(process: &str, parent: Option<u32>) -> i32 {
        use std::io::Write;
        let mut checks = Checks(Vec::new());
        let (proc_, maps) = match open(process, &mut checks) {
            Ok(x) => x,
            Err((out, code)) => { println!("{out}"); return code; }
        };
        let counter = AtomicU64::new(0);
        let far = Instant::now() + Duration::from_secs(3600);
        let read = |a: u64, l: usize| proc_.read(a, l);
        let bounded = bounded_with_deadline(&counter, WALK_READ_BUDGET, far, read);
        let mut reader = match JumpInReader::open(&maps, bounded) {
            Ok(r) => r,
            Err(e) => { println!("{}", checks.fail("walk", e.0).0); return 1; }
        };
        let started = Instant::now();
        let mut last = String::new();
        let mut seen_offer = false;
        let mut changed = Instant::now();
        let mut out = std::io::stdout();
        loop {
            counter.store(0, Ordering::Relaxed);  // the read budget is per pass
            let walk = match reader.read() {
                Ok(w) => w,
                Err(e) => { let _ = writeln!(out, "{}", checks.fail("walk", e.0).0); return 1; }
            };
            let offer = walk.events.iter().any(|e| !e.offered.is_empty());
            // the second offer (one packet picked): the last thing to show, printed below, then done
            let second = walk.events.iter().any(|e| !e.offered.is_empty() && !e.chosen.is_empty());
            seen_offer |= offer;
            let events = events_json(&walk.events);
            if events != last {
                let line = format!(r#"{{"ok":true,"mode":"jump_in","watch":true,"elapsed_ms":{},"events":{}}}"#,
                                   started.elapsed().as_millis(), events);
                if writeln!(out, "{line}").and_then(|_| out.flush()).is_err() {
                    return 0;  // nobody reads the output any more
                }
                last = events;
                changed = Instant::now();
            }
            if second {
                return 0;
            }
            let waited = started.elapsed();
            if !offer && (seen_offer || waited > Duration::from_secs(10)) {
                return 0;
            }
            // 10 minutes without a change: go on only while the app that started it still runs
            if changed.elapsed() > Duration::from_secs(600) {
                if parent.map_or(true, |pid| Process::open_read_only(pid).is_err()) {
                    return 0;
                }
                changed = Instant::now();
            }
            std::thread::sleep(Duration::from_millis(1000));
        }
    }

    pub fn run(process: &str, budget_ms: u64) -> (String, i32) {
        let started = Instant::now();
        let mut checks = Checks(Vec::new());

        let pids = match find_processes(process) {
            Ok(p) => p,
            Err(e) => return checks.fail("process_list", e.to_string()),
        };
        let pid = match pids.as_slice() {
            [] => return checks.fail("process_running", format!("{process} is not running")),
            [one] => *one,
            many => return checks.fail("process_running", format!("{} processes named {process}", many.len())),
        };
        checks.pass("process_running", format!("pid {pid}"));

        let proc_ = match Process::open_read_only(pid) {
            Ok(p) => p,
            Err(e) => return checks.fail("open_read_only", format!("{e}; administrator rights may be needed")),
        };
        checks.pass("open_read_only", "PROCESS_VM_READ | PROCESS_QUERY_INFORMATION");

        let maps = match proc_.list_maps() {
            Ok(m) => m,
            Err(e) => return checks.fail("list_regions", e.to_string()),
        };
        checks.pass("list_regions", format!("{} regions", maps.len()));

        let exe_base = match has_module(&maps, process) {
            Some(b) => b,
            None => return checks.fail("exe_mapped", format!("{process} image not found in memory map")),
        };
        if proc_.read(exe_base, 2).as_deref() != Some(&b"MZ"[..]) {
            return checks.fail("exe_header", "executable PE header not readable");
        }
        checks.pass("exe_header", "MZ");
        for module in ["mono-2.0-bdwgc.dll", "UnityPlayer.dll"] {
            if has_module(&maps, module).is_none() {
                return checks.fail("modules_loaded", format!("{module} not loaded"));
            }
        }
        checks.pass("modules_loaded", "mono-2.0-bdwgc.dll, UnityPlayer.dll");

        let counter = AtomicU64::new(0);
        let deadline = Instant::now() + Duration::from_millis(budget_ms);
        let read = |a: u64, l: usize| proc_.read(a, l);
        let bounded = bounded_with_deadline(&counter, WALK_READ_BUDGET, deadline, read);
        // build_hint: None. scry-2 reads boot.config from the client's install folder; Cardwright
        // takes the build from the card database instead and touches no client files here.
        let snap: Snapshot = match walk_collection(&maps, bounded, || None, None) {
            Ok(s) => s,
            Err(e) => {
                let reads = counter.load(Ordering::Relaxed);
                let hint = if reads >= WALK_READ_BUDGET || Instant::now() >= deadline {
                    " (read budget or time limit reached)"
                } else {
                    ""
                };
                return checks.fail("walk", format!("{}{hint}; {reads} reads", describe(&e)));
            }
        };
        let reads = counter.load(Ordering::Relaxed);
        checks.pass("walk", format!("{} entries, {reads} reads", snap.entries.len()));

        // Plausibility (scry-2's walker checks, plus a count ceiling).
        if snap.cards_skipped || snap.entries.is_empty() {
            return checks.fail("plausible", "no card entries");
        }
        if let Some(e) = snap.entries.iter().find(|e| e.key <= 0 || e.value <= 0) {
            return checks.fail("plausible", format!("non-positive id or count ({}, {})", e.key, e.value));
        }
        let inv = &snap.inventory;
        if [inv.wc_common, inv.wc_uncommon, inv.wc_rare, inv.wc_mythic, inv.gold, inv.gems].iter().any(|v| *v < 0)
            || inv.vault_progress < 0.0
        {
            return checks.fail("plausible", "negative wildcard or currency value");
        }
        let mut hist: BTreeMap<i32, usize> = BTreeMap::new();
        for e in &snap.entries {
            *hist.entry(e.value).or_default() += 1;
        }
        let top = hist.values().copied().max().unwrap_or(0);
        if snap.entries.len() >= 100 && top as f64 / snap.entries.len() as f64 > 0.95 {
            return checks.fail("plausible", "implausibly uniform copy counts");
        }
        let mut seen = std::collections::HashSet::new();
        if !snap.entries.iter().all(|e| seen.insert(e.key)) {
            return checks.fail("plausible", "duplicate card ids");
        }
        checks.pass("plausible", format!("copy-count histogram {hist:?}"));

        // cosmetics (styles, sleeves, ...): bought in the store, they are not logged. A failure
        // here does not fail the collection: the output says so and nothing about them is used.
        let cosmetics = match JumpInReader::open(&maps, bounded).and_then(|mut r| r.cosmetics()) {
            Ok(list) => {
                let items: Vec<String> = list.iter().map(|c| format!(
                    r#"{{"kind":"{}","id":{},"art_id":{},"variant":{}}}"#, c.kind, js(&c.id),
                    c.art_id.map_or("null".into(), |v| v.to_string()), c.variant.as_deref().map_or("null".into(), js),
                )).collect();
                format!(r#""cosmetics":[{}]"#, items.join(","))
            }
            Err(e) => format!(r#""cosmetics":null,"cosmetics_error":{}"#, js(&e.0)),
        };

        let taken_at = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_secs()).unwrap_or(0);
        let mut counts = String::from("{");
        let mut sorted: Vec<_> = snap.entries.iter().map(|e| (e.key, e.value)).collect();
        sorted.sort_unstable();
        for (i, (k, v)) in sorted.iter().enumerate() {
            if i > 0 {
                counts.push(',');
            }
            let _ = write!(counts, r#""{k}":{v}"#);
        }
        counts.push('}');
        let boosters: Vec<String> = snap.boosters.iter()
            .map(|b| format!(r#"{{"collation_id":{},"count":{}}}"#, b.collation_id, b.count))
            .collect();
        let out = format!(
            concat!(r#"{{"ok":true,"source":"memory","reader":"cardwright-reader {}","taken_at":{},"#,
                    r#""elapsed_ms":{},"reads":{},"cards_version":{},"#,
                    r#""inventory":{{"wildcards":{{"common":{},"uncommon":{},"rare":{},"mythic":{}}},"gold":{},"gems":{},"vault_progress":{},"wc_track_position":{}}},"#,
                    r#""boosters":[{}],"checks":{},{},"counts":{}}}"#),
            env!("CARGO_PKG_VERSION"), taken_at, started.elapsed().as_millis(), reads,
            snap.cards_version.map_or("null".to_string(), |v| v.to_string()),
            inv.wc_common, inv.wc_uncommon, inv.wc_rare, inv.wc_mythic, inv.gold, inv.gems, inv.vault_progress,
            inv.wc_track_position.map_or("null".to_string(), |v| v.to_string()),
            boosters.join(","), checks.json(), cosmetics, counts,
        );
        (out, 0)
    }

    fn describe(e: &WalkError) -> String {
        match e {
            WalkError::MonoDllNotFound => "Mono runtime DLL not found".into(),
            WalkError::MonoDllReadFailed => "Mono runtime DLL not readable".into(),
            WalkError::RootDomainNotFound => "Mono root domain not found (runtime layout changed?)".into(),
            WalkError::AssemblyNotFound(a) => format!("assembly {a} not found"),
            WalkError::ClassNotFound(c) => format!("class {c} not found (client not fully started, or layout changed)"),
            WalkError::ClassReadFailed(c) => format!("class {c} not readable"),
            WalkError::ChainFailed => "pointer chain to the card dictionary broke (offsets may not match this client build)".into(),
        }
    }
}
