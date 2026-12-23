mod categories;
mod digest;
mod encoder;
mod files;
mod inpaint;
mod montage;
mod preview;

use serde_json::Value;
use std::ffi::{c_char, CStr, CString};

unsafe fn json_call(
    input: *const c_char,
    handle: impl FnOnce(Value) -> Option<Value>,
) -> *mut c_char {
    if input.is_null() {
        return std::ptr::null_mut();
    }
    serde_json::from_slice(CStr::from_ptr(input).to_bytes())
        .ok()
        .and_then(handle)
        .and_then(|v| CString::new(v.to_string()).ok())
        .map_or(std::ptr::null_mut(), CString::into_raw)
}

#[no_mangle]
pub unsafe extern "C" fn free_plan(plan: *mut c_char) {
    if !plan.is_null() {
        drop(CString::from_raw(plan));
    }
}

/// The caller owns two non-overlapping, tightly packed buffers for this call.
/// Only marked RGBA pixels are modified. Both lengths are checked before use.
#[no_mangle]
pub unsafe extern "C" fn erase_rgba(
    pixels: *mut u8,
    bytes: usize,
    mask: *const u8,
    mask_len: usize,
    width: usize,
    height: usize,
) -> i32 {
    erase_with_mode(pixels, bytes, mask, mask_len, width, height, 0)
}

#[no_mangle]
pub unsafe extern "C" fn erase_with_mode(
    pixels: *mut u8,
    bytes: usize,
    mask: *const u8,
    mask_len: usize,
    width: usize,
    height: usize,
    mode: u32,
) -> i32 {
    if mode > 2
        || pixels.is_null()
        || mask.is_null()
        || width.checked_mul(height) != Some(mask_len)
        || mask_len.checked_mul(4) != Some(bytes)
        || bytes > isize::MAX as usize
        || mask_len == 0
    {
        return -1;
    }
    let image = std::slice::from_raw_parts_mut(pixels, bytes);
    let selection = std::slice::from_raw_parts(mask, mask_len);
    let ok = if mode == 0 {
        inpaint::restore(image, selection, width, height)
    } else {
        inpaint::restore_mode(image, selection, width, height, mode)
    };
    match ok {
        true => 0,
        false => 1,
    }
}
