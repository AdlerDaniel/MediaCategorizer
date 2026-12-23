#![allow(non_snake_case)]

use std::ffi::{c_void, OsStr, OsString};
use std::io::{self, Read};
use std::mem::{size_of, zeroed};
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::path::{Path, PathBuf};
use std::ptr::{null, null_mut};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

pub type Handle = *mut c_void;
pub type Hwnd = Handle;
pub type Dc = Handle;
pub type Color = u32;
pub type Proc = unsafe extern "system" fn(Hwnd, u32, usize, isize) -> isize;

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Point { pub x: i32, pub y: i32 }

#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct Rect { pub left: i32, pub top: i32, pub right: i32, pub bottom: i32 }

#[repr(C)]
pub struct MinMaxInfo {
    reserved: Point,
    max_size: Point,
    max_position: Point,
    pub min_track: Point,
    max_track: Point,
}

#[repr(C)]
struct MonitorInfo { size: u32, monitor: Rect, work: Rect, flags: u32 }

impl Rect {
    pub fn new(x: i32, y: i32, w: i32, h: i32) -> Self {
        Self { left: x, top: y, right: x + w, bottom: y + h }
    }
    pub fn width(self) -> i32 { self.right - self.left }
    pub fn height(self) -> i32 { self.bottom - self.top }
    pub fn contains(self, p: Point) -> bool {
        p.x >= self.left && p.x < self.right && p.y >= self.top && p.y < self.bottom
    }
}

#[repr(C)]
pub struct Msg {
    pub hwnd: Hwnd, pub message: u32, pub wp: usize, pub lp: isize,
    pub time: u32, pub point: Point, pub private: u32,
}
#[repr(C)]
pub struct Paint {
    pub dc: Dc, erase: i32, area: Rect, restore: i32, update: i32, reserved: [u8; 32],
}
#[repr(C)]
struct WndClass {
    size: u32, style: u32, proc: Proc, cls_extra: i32, win_extra: i32,
    instance: Handle, icon: Handle, cursor: Handle, background: Handle,
    menu: *const u16, name: *const u16, icon_small: Handle,
}
#[repr(C)]
struct Bitmap {
    size: u32, width: i32, height: i32, planes: u16, bits: u16, compression: u32,
    bytes: u32, x: i32, y: i32, colors: u32, important: u32,
}
#[repr(C)]
struct OpenFile {
    size: u32, hwnd: Hwnd, instance: Handle, filter: *const u16, custom: *mut u16,
    max_custom: u32, index: u32, file: *mut u16, max_file: u32, file_title: *mut u16,
    max_file_title: u32, initial_dir: *const u16, title: *const u16, flags: u32,
    file_offset: u16, ext_offset: u16, default_ext: *const u16, custom_data: isize,
    hook: Handle, template: *const u16, reserved: Handle, reserved_value: u32, flags_ex: u32,
}
#[repr(C)]
struct Browse {
    owner: Hwnd, root: Handle, display: *mut u16, title: *const u16, flags: u32,
    callback: Option<unsafe extern "system" fn(Hwnd, u32, isize, isize) -> i32>,
    data: isize, image: i32,
}
#[repr(C)]
struct WaveFormat { tag: u16, channels: u16, hz: u32, bytes: u32, block: u16, bits: u16, extra: u16 }
#[repr(C)]
struct WaveHeader {
    data: *mut u8, length: u32, recorded: u32, user: usize, flags: u32, loops: u32,
    next: *mut WaveHeader, reserved: usize,
}

#[link(name = "user32")]
extern "system" {
    fn GetAncestor(hwnd: Hwnd, flags: u32) -> Hwnd;
    fn RegisterClassExW(c: *const WndClass) -> u16;
    pub fn CreateWindowExW(ex: u32, class: *const u16, text: *const u16, style: u32,
        x: i32, y: i32, w: i32, h: i32, parent: Hwnd, menu: Handle, instance: Handle, param: Handle) -> Hwnd;
    pub fn DefWindowProcW(hwnd: Hwnd, msg: u32, wp: usize, lp: isize) -> isize;
    pub fn ShowWindow(hwnd: Hwnd, how: i32) -> i32;
    pub fn UpdateWindow(hwnd: Hwnd) -> i32;
    pub fn DestroyWindow(hwnd: Hwnd) -> i32;
    pub fn GetMessageW(message: *mut Msg, hwnd: Hwnd, min: u32, max: u32) -> i32;
    pub fn TranslateMessage(message: *const Msg) -> i32;
    pub fn DispatchMessageW(message: *const Msg) -> isize;
    pub fn PostQuitMessage(code: i32);
    pub fn PostMessageW(hwnd: Hwnd, msg: u32, wp: usize, lp: isize) -> i32;
    pub fn GetClientRect(hwnd: Hwnd, rect: *mut Rect) -> i32;
    pub fn GetFocus() -> Hwnd;
    pub fn SetFocus(hwnd: Hwnd) -> Hwnd;
    pub fn GetKeyState(vk: i32) -> i16;
    pub fn SetCapture(hwnd: Hwnd) -> Hwnd;
    pub fn ReleaseCapture() -> i32;
    pub fn ScreenToClient(hwnd: Hwnd, point: *mut Point) -> i32;
    pub fn BeginPaint(hwnd: Hwnd, paint: *mut Paint) -> Dc;
    pub fn EndPaint(hwnd: Hwnd, paint: *const Paint) -> i32;
    pub fn InvalidateRect(hwnd: Hwnd, rect: *const Rect, erase: i32) -> i32;
    pub fn DrawTextW(dc: Dc, text: *const u16, count: i32, rect: *mut Rect, flags: u32) -> i32;
    pub fn FillRect(dc: Dc, rect: *const Rect, brush: Handle) -> i32;
    fn LoadIconW(instance: Handle, name: *const u16) -> Handle;
    fn LoadCursorW(instance: Handle, name: *const u16) -> Handle;
    pub fn MoveWindow(hwnd: Hwnd, x: i32, y: i32, w: i32, h: i32, repaint: i32) -> i32;
    pub fn SetWindowTextW(hwnd: Hwnd, text: *const u16) -> i32;
    fn GetWindowTextLengthW(hwnd: Hwnd) -> i32;
    fn GetWindowTextW(hwnd: Hwnd, text: *mut u16, length: i32) -> i32;
    pub fn SendMessageW(hwnd: Hwnd, msg: u32, wp: usize, lp: isize) -> isize;
    pub fn SetTimer(hwnd: Hwnd, id: usize, ms: u32, proc: Handle) -> usize;
    pub fn KillTimer(hwnd: Hwnd, id: usize) -> i32;
    fn MessageBoxW(hwnd: Hwnd, text: *const u16, title: *const u16, flags: u32) -> i32;
    pub fn SetProcessDpiAwarenessContext(value: isize) -> i32;
    pub fn GetDpiForWindow(hwnd: Hwnd) -> u32;
    fn GetDpiForSystem() -> u32;
    fn AdjustWindowRectExForDpi(rect: *mut Rect, style: u32, menu: i32, extended: u32, dpi: u32) -> i32;
    fn MonitorFromWindow(hwnd: Hwnd, flags: u32) -> Handle;
    fn GetMonitorInfoW(monitor: Handle, info: *mut MonitorInfo) -> i32;
}
#[link(name = "kernel32")]
extern "system" {
    pub fn GetModuleHandleW(name: *const u16) -> Handle;
    fn MoveFileExW(from: *const u16, to: *const u16, flags: u32) -> i32;
}
#[link(name = "gdi32")]
extern "system" {
    pub fn CreateSolidBrush(color: Color) -> Handle;
    pub fn CreatePen(style: i32, width: i32, color: Color) -> Handle;
    pub fn DeleteObject(object: Handle) -> i32;
    pub fn SelectObject(dc: Dc, object: Handle) -> Handle;
    pub fn GetStockObject(object: i32) -> Handle;
    pub fn SetBkMode(dc: Dc, mode: i32) -> i32;
    pub fn SetBkColor(dc: Dc, color: Color) -> Color;
    pub fn SetTextColor(dc: Dc, color: Color) -> Color;
    pub fn CreateCompatibleDC(dc: Dc) -> Dc;
    pub fn CreateCompatibleBitmap(dc: Dc, w: i32, h: i32) -> Handle;
    pub fn DeleteDC(dc: Dc) -> i32;
    pub fn BitBlt(dc: Dc, x: i32, y: i32, w: i32, h: i32, source: Dc, sx: i32, sy: i32, mode: u32) -> i32;
    pub fn RoundRect(dc: Dc, x: i32, y: i32, x2: i32, y2: i32, rx: i32, ry: i32) -> i32;
    pub fn Ellipse(dc: Dc, x: i32, y: i32, x2: i32, y2: i32) -> i32;
    pub fn Polygon(dc: Dc, points: *const Point, count: i32) -> i32;
    pub fn SetPixelV(dc: Dc, x: i32, y: i32, color: Color) -> i32;
    pub fn GetTextExtentPoint32W(dc: Dc, text: *const u16, count: i32, size: *mut Point) -> i32;
    pub fn MoveToEx(dc: Dc, x: i32, y: i32, previous: *mut Point) -> i32;
    pub fn LineTo(dc: Dc, x: i32, y: i32) -> i32;
    pub fn CreateFontW(height: i32, width: i32, escape: i32, orientation: i32, weight: i32,
        italic: u32, under: u32, strike: u32, charset: u32, output: u32, clip: u32,
        quality: u32, pitch: u32, face: *const u16) -> Handle;
    fn SetStretchBltMode(dc: Dc, mode: i32) -> i32;
    fn SetBrushOrgEx(dc: Dc, x: i32, y: i32, old: *mut Point) -> i32;
    fn StretchDIBits(dc: Dc, x: i32, y: i32, w: i32, h: i32, sx: i32, sy: i32, sw: i32, sh: i32,
        bits: *const c_void, info: *const Bitmap, use_color: u32, op: u32) -> i32;
}
#[link(name = "msimg32")]
extern "system" {
    fn AlphaBlend(dc: Dc, x: i32, y: i32, w: i32, h: i32, source: Dc, sx: i32, sy: i32,
        sw: i32, sh: i32, blend: u32) -> i32;
}
#[link(name = "comdlg32")]
extern "system" {
    fn GetOpenFileNameW(file: *mut OpenFile) -> i32;
}
#[link(name = "shell32")]
extern "system" {
    fn DragQueryFileW(drop: Handle, index: u32, path: *mut u16, size: u32) -> u32;
    fn DragFinish(drop: Handle);
    pub fn DragAcceptFiles(hwnd: Hwnd, accept: i32);
    fn SHBrowseForFolderW(input: *mut Browse) -> Handle;
    fn SHGetPathFromIDListW(id: Handle, path: *mut u16) -> i32;
    fn SHGetFolderPathW(hwnd: Hwnd, id: i32, token: Handle, flags: u32, path: *mut u16) -> i32;
    fn ShellExecuteW(hwnd: Hwnd, verb: *const u16, file: *const u16, parameters: *const u16, directory: *const u16, show: i32) -> Handle;
}
#[link(name = "ole32")]
extern "system" {
    fn CoTaskMemFree(memory: Handle);
}
#[link(name = "dwmapi")]
extern "system" {
    fn DwmSetWindowAttribute(hwnd: Hwnd, attribute: u32, value: *const c_void, count: u32) -> i32;
}
#[link(name = "winmm")]
extern "system" {
    fn waveOutOpen(device: *mut Handle, id: u32, format: *const WaveFormat, callback: usize, data: usize, flags: u32) -> u32;
    fn waveOutPrepareHeader(device: Handle, header: *mut WaveHeader, len: u32) -> u32;
    fn waveOutUnprepareHeader(device: Handle, header: *mut WaveHeader, len: u32) -> u32;
    fn waveOutWrite(device: Handle, header: *mut WaveHeader, len: u32) -> u32;
    fn waveOutReset(device: Handle) -> u32;
    fn waveOutClose(device: Handle) -> u32;
}

pub const SRCCOPY: u32 = 0x00cc0020;
pub const TEXT_LEFT: u32 = 0;
pub const TEXT_CENTER: u32 = 1;
pub const TEXT_RIGHT: u32 = 2;
pub const WM_PAINT: u32 = 0xf;
pub const WM_SIZE: u32 = 5;
pub const WM_GETMINMAXINFO: u32 = 0x24;
pub const WM_ERASEBKGND: u32 = 0x14;
pub const WM_DESTROY: u32 = 2;
pub const WM_CLOSE: u32 = 0x10;
pub const WM_COMMAND: u32 = 0x111;
pub const WM_TIMER: u32 = 0x113;
pub const WM_CTLCOLOREDIT: u32 = 0x133;
pub const WM_CTLCOLORSTATIC: u32 = 0x138;
pub const WM_KEYDOWN: u32 = 0x100;
pub const WM_MOUSEMOVE: u32 = 0x200;
pub const WM_LBUTTONDOWN: u32 = 0x201;
pub const WM_LBUTTONUP: u32 = 0x202;
pub const WM_MOUSEWHEEL: u32 = 0x20a;
pub const WM_CAPTURECHANGED: u32 = 0x215;
pub const WM_DROPFILES: u32 = 0x233;
pub const WM_DPICHANGED: u32 = 0x2e0;
pub const WM_APP_ACTION: u32 = 0x8001;
pub const WINDOW_STYLE: u32 = 0x02cf_0000; // WS_CLIPCHILDREN | WS_OVERLAPPEDWINDOW

pub unsafe fn window_size(hwnd: Hwnd, width: i32, height: i32) -> Point {
    let window_dpi = if hwnd.is_null() { 0 } else { GetDpiForWindow(hwnd) };
    let dpi = if window_dpi == 0 { GetDpiForSystem().max(96) } else { window_dpi };
    let scale = |length| (length * dpi as i32 + 48) / 96;
    let mut frame = Rect::new(0, 0, scale(width), scale(height));
    AdjustWindowRectExForDpi(&mut frame, WINDOW_STYLE, 0, 0, dpi);
    let mut size = Point { x: frame.width(), y: frame.height() };
    let monitor = MonitorFromWindow(hwnd, if hwnd.is_null() { 1 } else { 2 });
    let mut info: MonitorInfo = zeroed();
    info.size = size_of::<MonitorInfo>() as u32;
    if GetMonitorInfoW(monitor, &mut info) != 0 {
        size.x = size.x.min(info.work.width());
        size.y = size.y.min(info.work.height());
    }
    size
}

pub fn wide(text: impl AsRef<OsStr>) -> Vec<u16> {
    text.as_ref().encode_wide().chain([0]).collect()
}

pub fn normal_path(path: PathBuf) -> PathBuf {
    let units: Vec<_> = path.as_os_str().encode_wide().collect();
    let ordinary = |s: &[u16]| OsString::from_wide(s).into();
    if units.starts_with(&wide(r"\\?\UNC\")[..8]) {
        return ordinary(&[&[92, 92], &units[8..]].concat());
    }
    if units.starts_with(&[92, 92, 63, 92]) { return ordinary(&units[4..]); }
    path
}

pub fn color(r: u8, g: u8, b: u8) -> Color {
    r as u32 | (g as u32) << 8 | (b as u32) << 16
}

pub fn from_hex(hex: &str) -> Color {
    let rgb = u32::from_str_radix(hex.trim_start_matches('#'), 16).unwrap_or(0);
    color((rgb >> 16) as u8, (rgb >> 8) as u8, rgb as u8)
}

pub unsafe fn setup_class(proc: Proc) -> io::Result<(Handle, Vec<u16>)> {
    let instance = GetModuleHandleW(null());
    let name = wide("KadrNativeWindow");
    let mut icon = LoadIconW(instance, 1usize as *const u16);
    if icon.is_null() { icon = LoadIconW(null_mut(), 32512usize as *const u16); }
    let cls = WndClass {
        size: size_of::<WndClass>() as u32, style: 0, proc, cls_extra: 0, win_extra: 0,
        instance, icon, cursor: LoadCursorW(null_mut(), 32512usize as *const u16),
        background: null_mut(), menu: null(), name: name.as_ptr(), icon_small: icon,
    };
    if RegisterClassExW(&cls) == 0 { Err(io::Error::last_os_error()) } else { Ok((instance, name)) }
}

pub unsafe fn edit(parent: Hwnd, id: usize) -> Hwnd {
    let window = CreateWindowExW(0, wide("EDIT").as_ptr(), null(), 0x5001_0080,
        0, 0, 0, 0, parent, id as Handle, GetModuleHandleW(null()), null_mut());
    SendMessageW(window, 0xc5, if id == 3 { 184 } else { 24 }, 0);
    SendMessageW(window, 0xd3, 3, 0x0005_0005);
    window
}

pub unsafe fn get_text(hwnd: Hwnd) -> String {
    let mut text = vec![0u16; GetWindowTextLengthW(hwnd).max(0) as usize + 1];
    let length = GetWindowTextW(hwnd, text.as_mut_ptr(), text.len() as i32).max(0) as usize;
    String::from_utf16_lossy(&text[..length])
}
pub unsafe fn set_text(hwnd: Hwnd, text: &str) { SetWindowTextW(hwnd, wide(text).as_ptr()); }
pub unsafe fn invalid(hwnd: Hwnd) { InvalidateRect(hwnd, null(), 0); }

pub unsafe fn title_style(hwnd: Hwnd, dark: bool) {
    let value = i32::from(dark);
    let result = DwmSetWindowAttribute(hwnd, 20, &value as *const i32 as Handle, 4);
    if result < 0 { DwmSetWindowAttribute(hwnd, 19, &value as *const i32 as Handle, 4); }
}

pub unsafe fn message(hwnd: Hwnd, text: &str, flags: u32) -> i32 {
    MessageBoxW(dialog_owner(hwnd), wide(text).as_ptr(), wide("Кадр").as_ptr(), flags)
}

unsafe fn dialog_owner(window: Hwnd) -> Hwnd {
    let root = GetAncestor(window, 2); // GA_ROOT reaches the native host of a child window.
    if root.is_null() { window } else { root }
}

pub unsafe fn file_dialog(owner: Hwnd, folder: Option<&Path>, filter: &str) -> Vec<PathBuf> {
    let mut buffer = vec![0u16; 65_536];
    let filter = wide(filter);
    let title = wide("Добавить видео");
    let folder = folder.map(|p| wide(p.as_os_str()));
    let mut info: OpenFile = zeroed();
    info.size = size_of::<OpenFile>() as u32;
    info.hwnd = dialog_owner(owner);
    info.filter = filter.as_ptr();
    info.file = buffer.as_mut_ptr();
    info.max_file = buffer.len() as u32;
    info.initial_dir = folder.as_ref().map_or(null(), |s| s.as_ptr());
    info.title = title.as_ptr();
    info.index = 1;
    info.flags = 0x0008_0000 | 0x0000_1000 | 0x0000_0800 | 0x0000_0200 | 0x0000_0008;
    if GetOpenFileNameW(&mut info) == 0 { return Vec::new(); }
    let mut values = buffer.split(|&c| c == 0).take_while(|s| !s.is_empty()).map(OsString::from_wide);
    let Some(root) = values.next().map(PathBuf::from) else { return Vec::new(); };
    let paths: Vec<_> = values.map(|name| root.join(name)).collect();
    if paths.is_empty() { vec![root] } else { paths }
}

pub unsafe fn dropped(drop: Handle) -> Vec<PathBuf> {
    let paths = drop_paths(drop);
    DragFinish(drop);
    paths
}

pub unsafe fn drop_paths(drop: Handle) -> Vec<PathBuf> {
    let count = DragQueryFileW(drop, u32::MAX, null_mut(), 0);
    (0..count).filter_map(|i| {
        let size = DragQueryFileW(drop, i, null_mut(), 0);
        let mut buffer = vec![0; (size + 1) as usize];
        if DragQueryFileW(drop, i, buffer.as_mut_ptr(), size + 1) == 0 { return None; }
        Some(PathBuf::from(OsString::from_wide(&buffer[..size as usize])))
    }).collect()
}

pub unsafe fn folder_dialog(owner: Hwnd, initial: &Path) -> Option<PathBuf> {
    unsafe extern "system" fn select(hwnd: Hwnd, msg: u32, _: isize, data: isize) -> i32 {
        if msg == 1 { SendMessageW(hwnd, 0x467, 1, data); }
        0
    }
    let mut display = [0u16; 260];
    let title = wide("Куда сохранить готовые видео?");
    let folder = wide(initial.as_os_str());
    let mut info = Browse { owner: dialog_owner(owner), root: null_mut(), display: display.as_mut_ptr(),
        title: title.as_ptr(), flags: 1 | 0x40 | 0x10, callback: Some(select), data: folder.as_ptr() as isize, image: 0 };
    let id = SHBrowseForFolderW(&mut info);
    if id.is_null() { return None; }
    let mut path = [0u16; 260];
    let result = SHGetPathFromIDListW(id, path.as_mut_ptr());
    CoTaskMemFree(id);
    (result != 0).then(|| PathBuf::from(OsString::from_wide(&path[..path.iter().position(|&c| c == 0).unwrap_or(path.len())])))
}

pub unsafe fn videos_folder() -> Option<PathBuf> {
    let mut path = [0u16; 260];
    let result = SHGetFolderPathW(null_mut(), 0x400e, null_mut(), 0, path.as_mut_ptr());
    (result >= 0).then(|| PathBuf::from(OsString::from_wide(&path[..path.iter().position(|&c| c == 0).unwrap_or(path.len())])))
}

pub unsafe fn open_folder(hwnd: Hwnd, path: &Path) -> bool {
    ShellExecuteW(hwnd, wide("open").as_ptr(), wide(path.as_os_str()).as_ptr(), null(), null(), 1) as usize > 32
}

pub fn move_file(from: &Path, to: &Path, replace: bool) -> io::Result<()> {
    let result = unsafe {
        MoveFileExW(wide(from.as_os_str()).as_ptr(), wide(to.as_os_str()).as_ptr(), u32::from(replace))
    };
    if result == 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
}

pub unsafe fn bitmap(dc: Dc, target: Rect, image: &[u8], width: i32, height: i32) {
    bitmap_region(dc, target, image, width, height, Rect::new(0, 0, width, height));
}

pub unsafe fn bitmap_region(dc: Dc, target: Rect, image: &[u8], width: i32, height: i32, source: Rect) {
    if width <= 0 || height <= 0 || image.len() != width as usize * height as usize * 4 { return; }
    // HALFTONE avoids the default monochrome AND operation on shrinking frames.
    let old = SetStretchBltMode(dc, 4);
    let mut origin = Point::default();
    SetBrushOrgEx(dc, 0, 0, &mut origin);
    let header = Bitmap { size: size_of::<Bitmap>() as u32, width, height: -height,
        planes: 1, bits: 32, compression: 0, bytes: 0, x: 0, y: 0, colors: 0, important: 0 };
    StretchDIBits(dc, target.left, target.top, target.width(), target.height(), source.left, source.top,
        source.width(), source.height(), image.as_ptr().cast(), &header, 0, SRCCOPY);
    SetStretchBltMode(dc, old);
    SetBrushOrgEx(dc, origin.x, origin.y, null_mut());
}

pub unsafe fn tint_rect(dc: Dc, rect: Rect, color: Color, alpha: u8) {
    let source = CreateCompatibleDC(dc);
    if source.is_null() { return; }
    let pixel = CreateCompatibleBitmap(dc, 1, 1);
    if !pixel.is_null() {
        let old = SelectObject(source, pixel);
        SetPixelV(source, 0, 0, color);
        AlphaBlend(dc, rect.left, rect.top, rect.width(), rect.height(), source, 0, 0, 1, 1, u32::from(alpha) << 16);
        SelectObject(source, old);
        DeleteObject(pixel);
    }
    DeleteDC(source);
}

pub fn play_pcm(input: &mut impl Read, stop: &AtomicBool) {
    const HEADER_SIZE: u32 = size_of::<WaveHeader>() as u32;
    const BUFFER: usize = 4800 * 4;
    unsafe {
        let mut device = null_mut();
        let format = WaveFormat { tag: 1, channels: 2, hz: 48000, bytes: 192000, block: 4, bits: 16, extra: 0 };
        if waveOutOpen(&mut device, u32::MAX, &format, 0, 0, 0) != 0 { return; }
        let mut buffers = [[0u8; BUFFER]; 3];
        let mut headers: [WaveHeader; 3] = zeroed();
        let mut prepared = [false; 3];
        for i in 0usize.. {
            if stop.load(Ordering::Relaxed) { break; }
            let slot = i % 3;
            let header = std::ptr::addr_of_mut!(headers[slot]);
            if prepared[slot] {
                while waveOutUnprepareHeader(device, header, HEADER_SIZE) == 33 && !stop.load(Ordering::Relaxed) {
                    thread::sleep(Duration::from_millis(5));
                }
                if stop.load(Ordering::Relaxed) { break; }
                prepared[slot] = false;
            }
            let mut count = 0;
            while count < BUFFER {
                match input.read(&mut buffers[slot][count..]) {
                    Ok(0) | Err(_) => break,
                    Ok(n) => count += n,
                }
            }
            if count < 4 { break; }
            (*header).data = buffers[slot].as_mut_ptr();
            (*header).length = (count & !3) as u32;
            (*header).flags = 0;
            prepared[slot] = waveOutPrepareHeader(device, header, HEADER_SIZE) == 0;
            if !prepared[slot] || waveOutWrite(device, header, HEADER_SIZE) != 0 { break; }
        }
        if stop.load(Ordering::Relaxed) { waveOutReset(device); }
        for (i, header) in headers.iter_mut().enumerate() {
            if !prepared[i] { continue; }
            while waveOutUnprepareHeader(device, header, HEADER_SIZE) == 33 {
                if stop.load(Ordering::Relaxed) { waveOutReset(device); }
                thread::sleep(Duration::from_millis(5));
            }
        }
        waveOutClose(device);
    }
}
