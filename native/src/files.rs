use std::{
    ffi::{c_void, OsString},
    fs::{self, File},
    io::{self, Read, Write},
    mem::ManuallyDrop,
    os::windows::{
        ffi::{OsStrExt, OsStringExt},
        io::FromRawHandle,
    },
    path::{Path, PathBuf},
};
use windows_sys::Win32::Storage::FileSystem::MoveFileExW;

type Emit = extern "C" fn(*const u16, usize) -> i32;

fn scan(dir: &Path, extensions: &[u8], emit: Emit) -> io::Result<()> {
    let mut files = Vec::new();
    for (i, entry) in fs::read_dir(dir)?.enumerate() {
        if i % 128 == 0 && emit(std::ptr::null(), 0) == 0 {
            return Ok(());
        }
        let entry = entry?;
        let path = entry.path();
        let Some(ext) = path.extension().and_then(|s| s.to_str()) else {
            continue;
        };
        if !extensions
            .split(|b| *b == b';')
            .any(|e| e.eq_ignore_ascii_case(ext.as_bytes()))
        {
            continue;
        }
        let Ok(kind) = entry.file_type() else {
            continue;
        };
        if kind.is_file() || (kind.is_symlink() && path.is_file()) {
            let name = entry.file_name();
            files.push((name.to_string_lossy().to_lowercase(), name));
        }
    }
    files.sort_by(|a, b| a.0.cmp(&b.0));
    for group in files.chunks(128) {
        let mut buffer = Vec::new();
        for (_, name) in group {
            buffer.extend(name.encode_wide());
            buffer.push(0);
        }
        if emit(buffer.as_ptr(), buffer.len()) == 0 {
            break;
        }
    }
    Ok(())
}

/// UTF-16 path and ASCII extension bytes are borrowed for this synchronous call.
#[no_mangle]
pub unsafe extern "C" fn scan_media(
    dir: *const u16,
    len: usize,
    exts: *const u8,
    n: usize,
    emit: Emit,
) -> i32 {
    if dir.is_null() || exts.is_null() || len > 32767 || n > 65535 {
        return 87;
    }
    let folder = PathBuf::from(OsString::from_wide(std::slice::from_raw_parts(dir, len)));
    scan(&folder, std::slice::from_raw_parts(exts, n), emit)
        .err()
        .map_or(0, |e| e.raw_os_error().unwrap_or(1))
}

/// MoveFileEx with no replacement flag atomically refuses an existing destination.
#[no_mangle]
pub unsafe extern "C" fn publish_file(source: *const u16, destination: *const u16) -> i32 {
    if source.is_null() || destination.is_null() {
        return 87;
    }
    if MoveFileExW(source, destination, 0) != 0 {
        0
    } else {
        io::Error::last_os_error().raw_os_error().unwrap_or(1)
    }
}

/// Windows handles belong to the caller, which holds the source share lock
/// through publication and only then permits undo or source removal.
#[no_mangle]
pub unsafe extern "C" fn copy_locked(
    source: *mut c_void,
    target: *mut c_void,
    progress: extern "C" fn(u64) -> i32,
    total: *mut u64,
) -> i32 {
    if source.is_null() || target.is_null() || total.is_null() {
        return 87;
    }
    let mut reader = ManuallyDrop::new(File::from_raw_handle(source));
    let mut writer = ManuallyDrop::new(File::from_raw_handle(target));
    let mut copy = || -> io::Result<()> {
        let mut buffer = vec![0u8; 4 * 1024 * 1024];
        let mut done = 0;
        loop {
            let n = reader.read(&mut buffer)?;
            if n == 0 {
                break;
            }
            writer.write_all(&buffer[..n])?;
            done += n as u64;
            if progress(done) == 0 {
                return Err(io::Error::from_raw_os_error(995));
            }
        }
        writer.sync_all()?;
        *total = done;
        Ok(())
    };
    copy().err().map_or(0, |e| e.raw_os_error().unwrap_or(1))
}
