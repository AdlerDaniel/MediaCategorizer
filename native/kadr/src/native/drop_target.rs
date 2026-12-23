use std::cell::Cell;
use std::mem::zeroed;
use std::ptr::null_mut;

use crate::win::{self, Handle, Hwnd, Point};

type HResult = i32;
const NO_INTERFACE: HResult = 0x8000_4002u32 as i32;
const NULL_POINTER: HResult = 0x8000_4003u32 as i32;
const COPY: u32 = 1;
const GLOBAL_MEMORY: u32 = 1;

#[repr(C)]
#[derive(PartialEq, Eq)]
struct Guid(u32, u16, u16, [u8; 8]);
const UNKNOWN: Guid = Guid(0, 0, 0, [0xc0, 0, 0, 0, 0, 0, 0, 0x46]);
const DROP_TARGET: Guid = Guid(0x122, 0, 0, [0xc0, 0, 0, 0, 0, 0, 0, 0x46]);

#[repr(C)]
struct Format {
    clipboard: u16,
    device: Handle,
    aspect: u32,
    index: i32,
    medium: u32,
}

impl Format {
    fn files() -> Self {
        // CF_HDROP, DVASPECT_CONTENT, TYMED_HGLOBAL.
        Self { clipboard: 15, device: null_mut(), aspect: 1, index: -1, medium: GLOBAL_MEMORY }
    }
}

#[repr(C)]
struct Medium { kind: u32, memory: Handle, releaser: Handle }

#[repr(C)]
struct DataObject { table: *const DataTable }
#[repr(C)]
struct DataTable {
    unknown: [usize; 3],
    get: unsafe extern "system" fn(*mut DataObject, *const Format, *mut Medium) -> HResult,
    get_here: usize,
    query: unsafe extern "system" fn(*mut DataObject, *const Format) -> HResult,
}

#[repr(C)]
struct Target {
    table: &'static TargetTable,
    refs: Cell<u32>,
    files: Cell<bool>,
}

#[repr(C)]
struct TargetTable {
    query: unsafe extern "system" fn(*mut Target, *const Guid, *mut Handle) -> HResult,
    add_ref: unsafe extern "system" fn(*mut Target) -> u32,
    release: unsafe extern "system" fn(*mut Target) -> u32,
    enter: unsafe extern "system" fn(*mut Target, *mut DataObject, u32, Point, *mut u32) -> HResult,
    over: unsafe extern "system" fn(*mut Target, u32, Point, *mut u32) -> HResult,
    leave: unsafe extern "system" fn(*mut Target) -> HResult,
    drop: unsafe extern "system" fn(*mut Target, *mut DataObject, u32, Point, *mut u32) -> HResult,
}

static TABLE: TargetTable = TargetTable {
    query, add_ref, release, enter, over, leave, drop: receive,
};

#[link(name = "ole32")]
extern "system" {
    fn OleInitialize(reserved: Handle) -> HResult;
    fn OleUninitialize();
    fn RegisterDragDrop(hwnd: Hwnd, target: *mut Target) -> HResult;
    fn RevokeDragDrop(hwnd: Hwnd) -> HResult;
    fn ReleaseStgMedium(medium: *mut Medium);
}

pub struct Ole;
impl Ole {
    pub fn initialize() -> Option<Self> {
        if unsafe { OleInitialize(null_mut()) } < 0 { None } else { Some(Self) }
    }
    pub unsafe fn register(&self, hwnd: Hwnd) -> bool {
        let target = Box::into_raw(Box::new(Target {
            table: &TABLE, refs: Cell::new(1), files: Cell::new(false),
        }));
        let registered = RegisterDragDrop(hwnd, target) >= 0;
        release(target);
        registered
    }
}
impl Drop for Ole {
    fn drop(&mut self) { unsafe { OleUninitialize(); } }
}

pub unsafe fn revoke(hwnd: Hwnd) { RevokeDragDrop(hwnd); }

unsafe extern "system" fn query(this: *mut Target, iid: *const Guid, object: *mut Handle) -> HResult {
    if iid.is_null() || object.is_null() { return NULL_POINTER; }
    *object = null_mut();
    if *iid != UNKNOWN && *iid != DROP_TARGET { return NO_INTERFACE; }
    add_ref(this);
    *object = this.cast();
    0
}

unsafe extern "system" fn add_ref(this: *mut Target) -> u32 {
    let count = (*this).refs.get() + 1;
    (*this).refs.set(count);
    count
}

unsafe extern "system" fn release(this: *mut Target) -> u32 {
    let count = (*this).refs.get() - 1;
    (*this).refs.set(count);
    if count == 0 { drop(Box::from_raw(this)); }
    count
}

unsafe extern "system" fn enter(this: *mut Target, data: *mut DataObject, _: u32, _: Point, effect: *mut u32) -> HResult {
    let files = !data.is_null() && ((*(*data).table).query)(data, &Format::files()) == 0;
    (*this).files.set(files);
    accept(this, effect)
}

unsafe extern "system" fn over(this: *mut Target, _: u32, _: Point, effect: *mut u32) -> HResult {
    accept(this, effect)
}

unsafe fn accept(this: *mut Target, effect: *mut u32) -> HResult {
    if effect.is_null() { return NULL_POINTER; }
    let offered = (*this).files.get() && *effect & COPY != 0;
    *effect = if crate::file_hover(offered) { COPY } else { 0 };
    0
}

unsafe extern "system" fn leave(this: *mut Target) -> HResult {
    (*this).files.set(false);
    crate::file_hover(false);
    0
}

unsafe extern "system" fn receive(this: *mut Target, data: *mut DataObject, _: u32, _: Point, effect: *mut u32) -> HResult {
    let result = accept(this, effect);
    leave(this);
    if result < 0 || *effect == 0 { return result; }
    *effect = 0;
    if data.is_null() { return NULL_POINTER; }
    let mut medium: Medium = zeroed();
    if ((*(*data).table).get)(data, &Format::files(), &mut medium) < 0 { return 0; }
    let paths = if medium.kind == GLOBAL_MEMORY && !medium.memory.is_null() {
        win::drop_paths(medium.memory)
    } else {
        Vec::new()
    };
    ReleaseStgMedium(&mut medium);
    if !paths.is_empty() && crate::receive_files(paths) { *effect = COPY; }
    0
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::{App, APP};

    unsafe extern "system" fn query_files(_: *mut DataObject, format: *const Format) -> HResult {
        if (*format).clipboard == 15 && (*format).medium == GLOBAL_MEMORY { 0 } else { NO_INTERFACE }
    }

    unsafe extern "system" fn no_medium(_: *mut DataObject, _: *const Format, _: *mut Medium) -> HResult {
        NO_INTERFACE
    }

    #[test]
    fn native_window_reflows_and_shows_file_drag_feedback() {
        unsafe {
            let ole = Ole::initialize().expect("OLE initialized on the window thread");
            let (instance, class) = win::setup_class(crate::window).unwrap();
            let hwnd = win::CreateWindowExW(0, class.as_ptr(), win::wide("Кадр — тест окна").as_ptr(),
                win::WINDOW_STYLE, 0, 0, 1230, 780, null_mut(), null_mut(), instance, null_mut());
            assert!(!hwnd.is_null());
            APP.with(|slot| *slot.borrow_mut() = Some(App::new(hwnd)));
            assert!(ole.register(hwnd));
            win::ShowWindow(hwnd, 4);
            win::UpdateWindow(hwnd);

            let queue_width = || APP.with(|slot| slot.borrow().as_ref().unwrap().layout.queue.width());
            let full = queue_width();
            let compact = win::window_size(hwnd, crate::ui::MIN_WIDTH, crate::ui::MIN_HEIGHT);
            assert_ne!(win::MoveWindow(hwnd, 0, 0, compact.x, compact.y, 0), 0);
            win::UpdateWindow(hwnd);
            let mut client = win::Rect::default();
            win::GetClientRect(hwnd, &mut client);
            assert!(queue_width() < full, "WM_SIZE must recalculate the queue geometry. Client {} × {}, queue {} versus {full}, DPI {}",
                client.width(), client.height(), queue_width(), win::GetDpiForWindow(hwnd));
            assert_ne!(win::MoveWindow(hwnd, 0, 0, 1230, 780, 0), 0);
            assert_eq!(queue_width(), full);

            let table = DataTable { unknown: [0; 3], get: no_medium, get_here: 0, query: query_files };
            let mut data = DataObject { table: &table };
            let mut target = Target { table: &TABLE, refs: Cell::new(1), files: Cell::new(false) };
            let hover = || APP.with(|slot| slot.borrow().as_ref().unwrap().file_hover);
            let mut effect = COPY;
            enter(&mut target, null_mut(), 0, Point::default(), &mut effect);
            assert_eq!(effect, 0);
            assert!(!hover());
            if APP.with(|slot| slot.borrow().as_ref().unwrap().can_import()) {
                effect = COPY;
                enter(&mut target, &mut data, 0, Point::default(), &mut effect);
                assert_eq!(effect, COPY);
                assert!(hover());
                win::UpdateWindow(hwnd);
                leave(&mut target);
                assert!(!hover());
                win::UpdateWindow(hwnd);
            }

            win::DestroyWindow(hwnd);
            APP.with(|slot| { slot.borrow_mut().take(); });
        }
    }
}
