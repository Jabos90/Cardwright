//! Jump In! packets from the client's event data (`cardwright-reader --jump-in`) and the cosmetics
//! the player owns (read with every collection scan), read-only.
//!
//! The route, found with the research tools during Jump In! runs (2026-12-16):
//!
//! ```text
//!   PAPA._instance
//!     .<EventManager>k__BackingField
//!     .<EventContexts>k__BackingField          List: one context per joined event
//!       ._items[i]
//!       .PlayerEvent._courseInfo._clientPlayerCourse      ClientPlayerCourseV3
//!       .JumpStart                                         ClientJumpStart (null outside Jump In!)
//!       .CurrentChoices / .PacketsChosen                   List<DTO_JumpStartSelection>
//! ```
//!
//! Every step resolves its field by name on the object's own runtime class and checks the class
//! it lands on, so a changed client fails loudly instead of printing wrong packets. Only the
//! selections' plain fields (packet name, colours, display card) and the event's internal name
//! leave; no account data is touched.

use super::class_lookup;
use super::domain;
use super::field;
use super::image_lookup;
use super::mono::{self, MonoOffsets, CLASS_DEF_BLOB_LEN, MONO_CLASS_FIELD_SIZE};
use super::run::read_mono_image;
use super::vtable;
use crate::MapEntry;
use std::collections::HashMap;

/// One cosmetic the player owns: kind (style, sleeve, avatar, pet, emote, title) and Arena's id
/// for it; art styles also carry their card art and variant.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Cosmetic {
    pub kind: &'static str,
    pub id: String,
    pub art_id: Option<i64>,
    pub variant: Option<String>,
}

/// More owned cosmetics of one kind than this is not believed (the 2026-12-17 account: 540 styles).
const MAX_COSMETICS: usize = 50_000;

/// One field of a selection, decoded by its Mono type.
#[derive(Clone, Debug, PartialEq)]
pub enum Value {
    Str(String),
    Int(i64),
    Bool(bool),
    Strs(Vec<String>),
    Ints(Vec<i64>),
}

/// A packet on offer or picked: its fields by name.
pub type Selection = Vec<(String, Value)>;

#[derive(Clone, Debug, Default)]
pub struct EventJumpIn {
    /// The event's internal name, when it can be read (`Jump_In`, ...).
    pub event: Option<String>,
    pub offered: Vec<Selection>,
    pub chosen: Vec<Selection>,
}

#[derive(Clone, Debug)]
pub struct JumpInWalk {
    /// Joined events (contexts) seen; only those with Jump In! data are in `events`.
    pub contexts: usize,
    pub events: Vec<EventJumpIn>,
    /// Class names met on the way, for the checks list.
    pub classes: Vec<String>,
    /// Event classes without course data (not Jump In!), skipped.
    pub skipped: Vec<String>,
}

/// Where the walk broke: the step and why.
#[derive(Clone, Debug, PartialEq)]
pub struct JumpInError(pub String);

// MonoTypeEnum values (bits 16-23 of MonoType.attrs)
const T_BOOLEAN: u8 = 0x02;
const T_I4: u8 = 0x08;
const T_U4: u8 = 0x09;
const T_I8: u8 = 0x0a;
const T_STRING: u8 = 0x0e;
const T_CLASS: u8 = 0x12;
const T_GENERICINST: u8 = 0x15;
const T_SZARRAY: u8 = 0x1d;
const T_VALUETYPE: u8 = 0x11; // enums: read as i32

const MAX_LIST: usize = 64;

struct Ctx<F> {
    off: MonoOffsets,
    read: F,
    /// `_items` and `_size` offsets of `List<T>`, from the open `List`1` class.
    list_items: u64,
    list_size: u64,
    classes: Vec<String>,
    /// Class blobs and names by class address, and field offsets by (class, field): both
    /// fixed while the client runs, so a watch re-reads only the objects themselves.
    class_cache: HashMap<u64, (Vec<u8>, String)>,
    field_cache: HashMap<(u64, String), Option<i32>>,
}

impl<F> Ctx<F>
where
    F: Fn(u64, usize) -> Option<Vec<u8>> + Copy,
{
    fn u64at(&self, a: u64) -> Option<u64> {
        (self.read)(a, 8).and_then(|b| mono::read_u64(&b, 0, 0))
    }

    fn cstr(&self, a: u64) -> Option<String> {
        let b = (self.read)(a, 128)?;
        let end = b.iter().position(|&c| c == 0)?;
        std::str::from_utf8(&b[..end]).ok().map(str::to_string)
    }

    /// The runtime class of the object at `obj`: (class address, its blob, its name).
    fn class_of(&mut self, obj: u64) -> Option<(u64, Vec<u8>, String)> {
        if obj == 0 || obj % 8 != 0 {
            return None;
        }
        let vt = self.u64at(obj).filter(|&v| v != 0)?;
        let klass = self.u64at(vt).filter(|&k| k != 0)?;
        if let Some((bytes, name)) = self.class_cache.get(&klass) {
            return Some((klass, bytes.clone(), name.clone()));
        }
        let bytes = (self.read)(klass, CLASS_DEF_BLOB_LEN)?;
        let name = mono::class_name_ptr(&self.off, &bytes, 0).and_then(|p| self.cstr(p))?;
        self.class_cache.insert(klass, (bytes.clone(), name.clone()));
        Some((klass, bytes, name))
    }

    /// Follow `field` of `obj`, checking `obj`'s class name contains `expect`.
    fn hop(&mut self, obj: u64, expect: &str, field_name: &str) -> Result<u64, JumpInError> {
        let (klass, bytes, name) = self.class_of(obj)
            .ok_or_else(|| JumpInError(format!("{expect}: object not readable")))?;
        if !name.contains(expect) {
            return Err(JumpInError(format!("expected class {expect}, found {name}")));
        }
        if !self.classes.contains(&name) {
            self.classes.push(name.clone());
        }
        let key = (klass, field_name.to_string());
        let offset = match self.field_cache.get(&key) {
            Some(o) => *o,
            None => {
                let o = field::find_field_by_name_in_chain(&self.off, &bytes, field_name, self.read)
                    .filter(|f| !f.is_static && f.offset >= 0).map(|f| f.offset);
                self.field_cache.insert(key, o);
                o
            }
        };
        let offset = offset.ok_or_else(|| JumpInError(format!("{name}.{field_name}: field not found")))?;
        self.u64at(obj + offset as u64)
            .ok_or_else(|| JumpInError(format!("{name}.{field_name}: not readable")))
    }

    /// The elements of a `List<T>` of references (or its raw slots, for value elements).
    /// A plain array (`String[]`, `Int32[]`): its values and the array's class name.
    fn array(&mut self, arr: u64) -> Option<(Vec<u64>, String)> {
        let (_, _, name) = self.class_of(arr)?;
        if name != "String[]" && name != "Int32[]" {
            return None;
        }
        let len = self.u64at(arr + self.off.array_max_length as u64)? as usize;
        if len > MAX_LIST {
            return None;
        }
        let elem = if name == "Int32[]" { 4 } else { 8 };
        if len == 0 {
            return Some((Vec::new(), name));
        }
        let b = (self.read)(arr + self.off.array_vector as u64, len * elem)?;
        let vals = b.chunks_exact(elem).map(|c| if elem == 4 {
            i32::from_le_bytes(c.try_into().unwrap()) as i64 as u64
        } else {
            u64::from_le_bytes(c.try_into().unwrap())
        }).collect();
        Some((vals, name))
    }

    /// Every element of a `List<T>` of references; None when it holds more than `cap` (no cut).
    fn list_whole(&mut self, list: u64, cap: usize) -> Option<Vec<u64>> {
        let (_, _, name) = self.class_of(list)?;
        if !name.starts_with("List`1") {
            return None;
        }
        let items = self.u64at(list + self.list_items)?;
        let size = (self.read)(list + self.list_size, 4).and_then(|b| mono::read_u32(&b, 0, 0))? as usize;
        if size > cap {
            return None;
        }
        if size == 0 {
            return Some(Vec::new());
        }
        let b = (self.read)(items + self.off.array_vector as u64, size * 8)?;
        Some(b.chunks_exact(8).map(|c| u64::from_le_bytes(c.try_into().unwrap())).collect())
    }

    /// A 32-bit field of `obj` by name (class name must contain `expect`).
    fn int_field(&mut self, obj: u64, expect: &str, name: &str) -> Result<i64, JumpInError> {
        Ok(self.hop(obj, expect, name)? as u32 as i32 as i64)
    }

    /// A string field of `obj` by name; null gives None.
    fn str_field(&mut self, obj: u64, expect: &str, name: &str) -> Result<Option<String>, JumpInError> {
        let p = self.hop(obj, expect, name)?;
        if p == 0 {
            return Ok(None);
        }
        self.string(p).map(Some).ok_or_else(|| JumpInError(format!("{expect}.{name}: not a readable string")))
    }

    fn list(&mut self, list: u64) -> Option<(Vec<u64>, String)> {
        let (_, _, name) = self.class_of(list)?;
        if !name.starts_with("List`1") {
            return None;
        }
        let items = self.u64at(list + self.list_items)?;
        let size = (self.read)(list + self.list_size, 4).and_then(|b| mono::read_u32(&b, 0, 0))? as usize;
        if size == 0 || items == 0 {
            return Some((Vec::new(), String::new()));
        }
        let (_, _, arr) = self.class_of(items)?;
        let n = size.min(MAX_LIST);
        let elem = if arr == "Int32[]" { 4 } else { 8 };
        let b = (self.read)(items + self.off.array_vector as u64, n * elem)?;
        let vals = b.chunks_exact(elem).map(|c| if elem == 4 {
            i32::from_le_bytes(c.try_into().unwrap()) as i64 as u64
        } else {
            u64::from_le_bytes(c.try_into().unwrap())
        }).collect();
        Some((vals, arr))
    }

    fn string(&mut self, p: u64) -> Option<String> {
        if p == 0 {
            return None;
        }
        let (_, _, name) = self.class_of(p)?;
        (name == "String").then(|| mono::read_mono_string(p, 512, &self.read)).flatten()
    }

    /// Every plain instance field of a selection (parents included), decoded by type.
    fn selection(&mut self, obj: u64) -> Result<Selection, JumpInError> {
        let (mut klass, _, name) = self.class_of(obj)
            .ok_or_else(|| JumpInError("selection not readable".into()))?;
        if !name.contains("JumpStartSelection") {
            return Err(JumpInError(format!("expected class DTO_JumpStartSelection, found {name}")));
        }
        if !self.classes.contains(&name) {
            self.classes.push(name.clone());
        }
        let mut out = Vec::new();
        for _ in 0..field::MAX_PARENT_DEPTH {
            if klass == 0 {
                break;
            }
            let Some(cb) = (self.read)(klass, CLASS_DEF_BLOB_LEN) else { break };
            let fp = mono::class_fields_ptr(&self.off, &cb, 0).unwrap_or(0);
            let n = mono::class_def_field_count(&self.off, &cb, 0).unwrap_or(0).min(64) as usize;
            if fp != 0 && n > 0 {
                if let Some(fb) = (self.read)(fp, n * MONO_CLASS_FIELD_SIZE) {
                    for i in 0..n {
                        let base = i * MONO_CLASS_FIELD_SIZE;
                        let Some(t) = mono::field_type_ptr(&self.off, &fb, base) else { continue };
                        let Some(tb) = (self.read)(t, 16) else { continue };
                        let Some(word) = mono::read_u32(&tb, 0, self.off.type_attrs) else { continue };
                        if mono::attrs_is_static((word & 0xffff) as u16) {
                            continue;
                        }
                        let kind = ((word >> 16) & 0xff) as u8;
                        let (Some(o), Some(fname)) = (
                            mono::field_offset_value(&self.off, &fb, base),
                            mono::field_name_ptr(&self.off, &fb, base).and_then(|a| self.cstr(a)),
                        ) else { continue };
                        if o < 0 {
                            continue;
                        }
                        let at = obj + o as u64;
                        let fname = fname.strip_prefix('<').and_then(|s| s.split_once(">k__")).map_or(fname.clone(), |(n, _)| n.to_string());
                        let v = match kind {
                            T_STRING => self.u64at(at).and_then(|p| self.string(p)).map(Value::Str),
                            T_I4 | T_U4 | T_VALUETYPE => (self.read)(at, 4)
                                .and_then(|b| mono::read_u32(&b, 0, 0)).map(|v| Value::Int(v as i32 as i64)),
                            T_I8 => self.u64at(at).map(|v| Value::Int(v as i64)),
                            T_BOOLEAN => (self.read)(at, 1).map(|b| Value::Bool(b[0] != 0)),
                            T_CLASS | T_GENERICINST | T_SZARRAY => self.u64at(at).filter(|&p| p != 0).and_then(|p| {
                                if let Some(s) = self.string(p) {
                                    return Some(Value::Str(s));
                                }
                                let (vals, arr) = self.list(p).or_else(|| self.array(p))?;
                                if arr == "Int32[]" {
                                    Some(Value::Ints(vals.into_iter().map(|v| v as i64).collect()))
                                } else {
                                    let s: Vec<String> = vals.into_iter().filter_map(|v| self.string(v)).collect();
                                    Some(Value::Strs(s))
                                }
                            }),
                            _ => None,
                        };
                        if let Some(v) = v {
                            out.push((fname, v));
                        }
                    }
                }
            }
            klass = mono::class_parent_ptr(&self.off, &cb, 0).unwrap_or(0);
        }
        if !out.iter().any(|(k, v)| k.to_ascii_lowercase().contains("packetname") && matches!(v, Value::Str(_))) {
            return Err(JumpInError("a selection has no packet name".into()));
        }
        Ok(out)
    }

    fn selections(&mut self, list: u64) -> Result<Vec<Selection>, JumpInError> {
        if list == 0 {
            return Ok(Vec::new());
        }
        let (items, _) = self.list(list).ok_or_else(|| JumpInError("selection list not readable".into()))?;
        items.into_iter().filter(|&p| p != 0).map(|p| self.selection(p)).collect()
    }
}

/// The route to the event data, looked up once; [`JumpInReader::read`] then follows it again
/// as often as needed (a few thousand reads, milliseconds).
pub struct JumpInReader<F> {
    cx: Ctx<F>,
    papa_slot: u64,
}

impl<F> JumpInReader<F>
where
    F: Fn(u64, usize) -> Option<Vec<u8>> + Copy,
{
    pub fn open(maps: &[MapEntry], read_mem: F) -> Result<Self, JumpInError> {
        let off = MonoOffsets::mtga_default();
        let (mono_base, mono_bytes) = read_mono_image(maps, &read_mem)
            .ok_or_else(|| JumpInError("Mono runtime DLL not readable".into()))?;
        let dom = domain::find_root_domain(&mono_bytes, mono_base, read_mem)
            .ok_or_else(|| JumpInError("Mono root domain not found".into()))?;
        let images = image_lookup::list_all_images(&off, dom, read_mem)
            .ok_or_else(|| JumpInError("assemblies not readable".into()))?;
        let find = |name: &str| images.iter().find_map(|&i| class_lookup::find_class_by_name(&off, i, name, read_mem));
        let papa = find("PAPA").ok_or_else(|| JumpInError("class PAPA not found".into()))?;
        let list_cls = find("List`1").ok_or_else(|| JumpInError("class List`1 not found".into()))?;
        let lb = read_mem(list_cls, CLASS_DEF_BLOB_LEN).ok_or_else(|| JumpInError("List`1 not readable".into()))?;
        let lf = |n: &str| field::find_field_by_name(&off, &lb, n, read_mem).filter(|f| f.offset >= 0).map(|f| f.offset as u64);
        let (list_items, list_size) = lf("_items").zip(lf("_size"))
            .ok_or_else(|| JumpInError("List`1 fields not found".into()))?;
        let pb = read_mem(papa, CLASS_DEF_BLOB_LEN).ok_or_else(|| JumpInError("PAPA not readable".into()))?;
        let inst = field::find_field_by_name(&off, &pb, "_instance", read_mem)
            .filter(|f| f.is_static && f.offset >= 0)
            .ok_or_else(|| JumpInError("PAPA._instance not found".into()))?;
        let storage = vtable::static_storage_base(&off, papa, dom, read_mem)
            .ok_or_else(|| JumpInError("PAPA statics not readable".into()))?;
        let cx = Ctx { off, read: read_mem, list_items, list_size, classes: Vec::new(),
                       class_cache: HashMap::new(), field_cache: HashMap::new() };
        Ok(JumpInReader { cx, papa_slot: storage + inst.offset as u64 })
    }

    /// Follow the route now: every joined event's Jump In! data as it is at this moment.
    /// The cosmetics the player owns:
    /// `PAPA._instance.<CosmeticsProvider>k__BackingField._playerOwnedCosmetics` (CosmeticsClient),
    /// one list per kind. Art styles are DTO_CosmeticArtStyleEntry {Id, ArtId, Variant}; the
    /// others protobuf entries with `id_`. Found 2026-12-17 (read-only field listing).
    pub fn cosmetics(&mut self) -> Result<Vec<Cosmetic>, JumpInError> {
        let cx = &mut self.cx;
        let papa_obj = cx.u64at(self.papa_slot).filter(|&p| p != 0)
            .ok_or_else(|| JumpInError("PAPA._instance is null (client still starting?)".into()))?;
        let provider = cx.hop(papa_obj, "PAPA", "CosmeticsProvider")?;
        let owned = cx.hop(provider, "CosmeticsProvider", "_playerOwnedCosmetics")?;
        if owned == 0 {
            return Err(JumpInError("owned cosmetics not loaded yet".into()));
        }
        let mut out = Vec::new();
        for (field_name, kind, entry) in [("ArtStyles", "style", "ArtStyleEntry"), ("Sleeves", "sleeve", "SleeveEntry"),
                                           ("Avatars", "avatar", "AvatarEntry"), ("Pets", "pet", "PetEntry"),
                                           ("Emotes", "emote", "EmoteEntry"), ("Titles", "title", "TitleEntry")] {
            let list = cx.hop(owned, "CosmeticsClient", field_name)?;
            if list == 0 {
                return Err(JumpInError(format!("CosmeticsClient.{field_name} is null")));
            }
            let items = cx.list_whole(list, MAX_COSMETICS)
                .ok_or_else(|| JumpInError(format!("CosmeticsClient.{field_name}: not a readable list")))?;
            for item in items {
                if item == 0 {
                    return Err(JumpInError(format!("CosmeticsClient.{field_name}: null entry")));
                }
                let c = if kind == "style" {
                    Cosmetic { kind, id: cx.str_field(item, entry, "Id")?.unwrap_or_default(),
                               art_id: Some(cx.int_field(item, entry, "ArtId")?), variant: cx.str_field(item, entry, "Variant")? }
                } else {
                    Cosmetic { kind, id: cx.str_field(item, entry, "id_")?.unwrap_or_default(), art_id: None, variant: None }
                };
                if c.id.is_empty() {
                    return Err(JumpInError(format!("CosmeticsClient.{field_name}: an entry without id")));
                }
                out.push(c);
            }
        }
        Ok(out)
    }

    pub fn read(&mut self) -> Result<JumpInWalk, JumpInError> {
        let cx = &mut self.cx;
        cx.classes.clear();
        let papa_obj = cx.u64at(self.papa_slot).filter(|&p| p != 0)
            .ok_or_else(|| JumpInError("PAPA._instance is null (client still starting?)".into()))?;
        let manager = cx.hop(papa_obj, "PAPA", "EventManager")?;
        let contexts_list = cx.hop(manager, "EventManager", "EventContexts")?;
        let (contexts, _) = cx.list(contexts_list)
            .ok_or_else(|| JumpInError("EventContexts is not a readable List".into()))?;
        let mut events = Vec::new();
        let mut skipped = Vec::new();
        for ctx in contexts.iter().copied().filter(|&c| c != 0) {
            let player_event = cx.hop(ctx, "EventContext", "PlayerEvent")?;
            if player_event == 0 {
                continue;
            }
            // event kinds without a course (Color Challenge, ...) cannot hold Jump In! data: noted, skipped
            let course_info = match cx.hop(player_event, "Event", "_courseInfo") {
                Ok(c) => c,
                Err(e) if e.0.ends_with("field not found") => {
                    let name = cx.class_of(player_event).map_or_else(|| "?".into(), |c| c.2);
                    if !skipped.contains(&name) {
                        skipped.push(name);
                    }
                    continue;
                }
                Err(e) => return Err(e),
            };
            if course_info == 0 {
                continue;
            }
            let course = cx.hop(course_info, "", "_clientPlayerCourse")?;
            if course == 0 {
                continue;
            }
            let jump = cx.hop(course, "ClientPlayerCourse", "JumpStart")?;
            if jump == 0 {
                continue; // not a Jump In! event
            }
            // the event's internal name, best effort (only used to label the result)
            let event = cx.hop(player_event, "Event", "EventInfo").ok().filter(|&p| p != 0)
                .and_then(|info| cx.hop(info, "", "InternalEventName").ok())
                .and_then(|p| cx.string(p));
            let offered = cx.hop(jump, "ClientJumpStart", "CurrentChoices")?;
            let chosen = cx.hop(jump, "ClientJumpStart", "PacketsChosen")?;
            events.push(EventJumpIn { event, offered: cx.selections(offered)?, chosen: cx.selections(chosen)? });
        }
        Ok(JumpInWalk { contexts: contexts.len(), events, classes: cx.classes.clone(), skipped })
    }
}

/// Walk to every joined event's Jump In! data once.
pub fn walk_jump_in<F>(maps: &[MapEntry], read_mem: F) -> Result<JumpInWalk, JumpInError>
where
    F: Fn(u64, usize) -> Option<Vec<u8>> + Copy,
{
    JumpInReader::open(maps, read_mem)?.read()
}
