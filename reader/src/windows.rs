//! Windows platform layer: strictly read-only access to another process.
//!
//! The process handle is opened with exactly `PROCESS_VM_READ` (read memory) and
//! `PROCESS_QUERY_INFORMATION` (list regions and mapped file names). No write, operation,
//! thread or handle-duplication rights are requested, so this code *cannot* modify the target.
//! Only the four Win32 calls below touch the target: `VirtualQueryEx`, `K32GetMappedFileNameW`,
//! `ReadProcessMemory` and `QueryFullProcessImageNameW`.

use std::ffi::c_void;
use std::mem::{size_of, zeroed};

use windows_sys::Win32::Foundation::{CloseHandle, GetLastError, HANDLE, INVALID_HANDLE_VALUE};
use windows_sys::Win32::System::Diagnostics::Debug::ReadProcessMemory;
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS,
};
use windows_sys::Win32::System::Memory::{
    VirtualQueryEx, MEMORY_BASIC_INFORMATION, MEM_COMMIT, MEM_IMAGE, MEM_MAPPED, PAGE_EXECUTE,
    PAGE_EXECUTE_READ, PAGE_EXECUTE_READWRITE, PAGE_EXECUTE_WRITECOPY, PAGE_GUARD, PAGE_NOACCESS,
    PAGE_READONLY, PAGE_READWRITE, PAGE_WRITECOPY,
};
use windows_sys::Win32::System::ProcessStatus::K32GetMappedFileNameW;
use windows_sys::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_INFORMATION,
    PROCESS_VM_READ,
};

use crate::MapEntry;

/// Win32 error code from a failed call (5 = access denied).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OsError(pub u32);

impl std::fmt::Display for OsError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self.0 {
            5 => write!(f, "access denied (Windows error 5)"),
            87 => write!(f, "process not found or invalid parameter (Windows error 87)"),
            n => write!(f, "Windows error {n}"),
        }
    }
}

fn last_error() -> OsError {
    OsError(unsafe { GetLastError() })
}

/// Process ids whose executable name matches `exe_name` (case-insensitive).
pub fn find_processes(exe_name: &str) -> Result<Vec<u32>, OsError> {
    let snap = unsafe { CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) };
    if snap == INVALID_HANDLE_VALUE {
        return Err(last_error());
    }
    let mut found = Vec::new();
    let mut entry: PROCESSENTRY32W = unsafe { zeroed() };
    entry.dwSize = size_of::<PROCESSENTRY32W>() as u32;
    let mut ok = unsafe { Process32FirstW(snap, &mut entry) };
    while ok != 0 {
        let len = entry.szExeFile.iter().position(|&c| c == 0).unwrap_or(entry.szExeFile.len());
        let name = String::from_utf16_lossy(&entry.szExeFile[..len]);
        if name.eq_ignore_ascii_case(exe_name) {
            found.push(entry.th32ProcessID);
        }
        ok = unsafe { Process32NextW(snap, &mut entry) };
    }
    unsafe { CloseHandle(snap) };
    Ok(found)
}

/// A read-only handle to another process. Closed on drop.
pub struct Process {
    handle: HANDLE,
    pub pid: u32,
}

impl Drop for Process {
    fn drop(&mut self) {
        unsafe { CloseHandle(self.handle) };
    }
}

impl Process {
    pub fn open_read_only(pid: u32) -> Result<Self, OsError> {
        let handle = unsafe { OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, 0, pid) };
        if handle.is_null() {
            return Err(last_error());
        }
        Ok(Self { handle, pid })
    }

    /// Read exactly `len` bytes at `addr`; a short or failed read is `None`.
    pub fn read(&self, addr: u64, len: usize) -> Option<Vec<u8>> {
        if len == 0 {
            return Some(Vec::new());
        }
        let mut buf = vec![0u8; len];
        let mut got: usize = 0;
        let ok = unsafe {
            ReadProcessMemory(self.handle, addr as *const c_void, buf.as_mut_ptr() as *mut c_void, len, &mut got)
        };
        (ok != 0 && got == len).then_some(buf)
    }

    /// Committed, accessible memory regions in address order, in the walker's
    /// `(start, end, perms, path)` shape. `path` is set for image and file-mapped regions
    /// (as an NT device path, e.g. `\Device\HarddiskVolume3\...\mono-2.0-bdwgc.dll`).
    pub fn list_maps(&self) -> Result<Vec<MapEntry>, OsError> {
        let mut maps = Vec::new();
        let mut addr: usize = 0;
        let mut name_buf = vec![0u16; 1024];
        loop {
            let mut mbi: MEMORY_BASIC_INFORMATION = unsafe { zeroed() };
            let n = unsafe {
                VirtualQueryEx(self.handle, addr as *const c_void, &mut mbi, size_of::<MEMORY_BASIC_INFORMATION>())
            };
            if n == 0 {
                break; // past the top of the user address space
            }
            let base = mbi.BaseAddress as usize;
            let size = mbi.RegionSize;
            if mbi.State == MEM_COMMIT && mbi.Protect & (PAGE_NOACCESS | PAGE_GUARD) == 0 {
                let path = if mbi.Type == MEM_IMAGE || mbi.Type == MEM_MAPPED {
                    let len = unsafe {
                        K32GetMappedFileNameW(self.handle, base as *const c_void, name_buf.as_mut_ptr(), name_buf.len() as u32)
                    };
                    (len > 0).then(|| String::from_utf16_lossy(&name_buf[..len as usize]))
                } else {
                    None
                };
                maps.push((base as u64, (base + size) as u64, perms(mbi.Protect, mbi.Type), path));
            }
            match base.checked_add(size) {
                Some(next) if next > addr => addr = next,
                _ => break,
            }
        }
        if maps.is_empty() {
            return Err(last_error());
        }
        Ok(maps)
    }

    /// Full Win32 path of the process executable.
    pub fn image_path(&self) -> Option<String> {
        let mut buf = vec![0u16; 1024];
        let mut len = buf.len() as u32;
        let ok = unsafe { QueryFullProcessImageNameW(self.handle, PROCESS_NAME_WIN32, buf.as_mut_ptr(), &mut len) };
        (ok != 0).then(|| String::from_utf16_lossy(&buf[..len as usize]))
    }
}

/// `/proc/<pid>/maps`-style permission string, e.g. `r-xp`; `i` instead of `p` marks image memory.
fn perms(protect: u32, kind: u32) -> String {
    let base = protect & 0xff;
    let (r, w, x) = match base {
        PAGE_READONLY => (true, false, false),
        PAGE_READWRITE | PAGE_WRITECOPY => (true, true, false),
        PAGE_EXECUTE => (false, false, true),
        PAGE_EXECUTE_READ => (true, false, true),
        PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY => (true, true, true),
        _ => (false, false, false),
    };
    format!(
        "{}{}{}{}",
        if r { 'r' } else { '-' },
        if w { 'w' } else { '-' },
        if x { 'x' } else { '-' },
        if kind == MEM_IMAGE { 'i' } else { 'p' }
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn own() -> Process {
        let pid = std::process::id();
        Process::open_read_only(pid).unwrap_or_else(|e| panic!("open own process: {e}"))
    }

    #[test]
    fn reads_own_memory_exactly() {
        let data: Vec<u8> = (0..=255u8).collect();
        let got = own().read(data.as_ptr() as u64, data.len());
        assert_eq!(got.as_deref(), Some(&data[..]));
    }

    #[test]
    fn unmapped_read_is_none() {
        assert_eq!(own().read(0x10, 8), None);
    }

    #[test]
    fn maps_are_sorted_and_name_loaded_dlls() {
        let maps = own().list_maps().unwrap_or_else(|e| panic!("list_maps: {e}"));
        assert!(maps.windows(2).all(|w| w[0].1 <= w[1].0));
        let k32 = maps
            .iter()
            .find(|m| m.3.as_deref().is_some_and(|p| p.to_ascii_lowercase().ends_with("\\kernel32.dll")))
            .unwrap_or_else(|| panic!("kernel32.dll not in maps"));
        // The first region of a loaded DLL is its PE header.
        let image_start = maps
            .iter()
            .filter(|m| m.3 == k32.3)
            .map(|m| m.0)
            .min()
            .unwrap_or(k32.0);
        assert_eq!(own().read(image_start, 2).as_deref(), Some(&b"MZ"[..]));
    }

    #[test]
    fn finds_own_process_by_name() {
        let me = own();
        let path = me.image_path().unwrap_or_else(|| panic!("image path"));
        let exe = path.rsplit('\\').next().unwrap_or(&path).to_string();
        let pids = find_processes(&exe).unwrap_or_else(|e| panic!("snapshot: {e}"));
        assert!(pids.contains(&me.pid));
    }

    #[test]
    fn perms_strings() {
        assert_eq!(perms(PAGE_EXECUTE_READ, MEM_IMAGE), "r-xi");
        assert_eq!(perms(PAGE_READWRITE, 0), "rw-p");
    }
}
