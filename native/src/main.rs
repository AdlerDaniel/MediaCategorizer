#![cfg_attr(not(test), windows_subsystem = "windows")]

mod loading;
#[path = "../workspace_theme.rs"]
mod workspace_theme;

use std::{
    cell::RefCell,
    env,
    ffi::OsStr,
    fs, io,
    os::windows::ffi::OsStrExt,
    path::{Path, PathBuf},
    process::{Child, Command},
    ptr::{null, null_mut},
    time::Instant,
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, HWND, LPARAM, LRESULT, POINT, RECT, SIZE, WPARAM},
    Graphics::{Dwm::DwmSetWindowAttribute, Gdi::*},
    System::{LibraryLoader::GetModuleHandleW, Threading::CreateMutexW},
    UI::{
        Controls::{DRAWITEMSTRUCT, ODS_FOCUS, ODS_NOFOCUSRECT, ODS_SELECTED},
        HiDpi::*,
        Input::KeyboardAndMouse::{IsWindowEnabled, SetFocus},
        WindowsAndMessaging::*,
    },
};

const TITLE: &str = "Контент менеджер";
const TABS: [&str; 3] = ["Сортировка", "Кадр", "Гифки"];
const TAB_WIDTHS: [i32; 3] = [142, 94, 104];
const HEADER_HEIGHT: i32 = 44;
const TAB_GAP: i32 = 9;
const READY: u32 = WM_APP + 21;
const FULLSCREEN: u32 = WM_APP + 23;
const VETO: u32 = WM_APP + 24;
const CLOSING: u32 = WM_APP + 25;
const FOCUS_DIALOG: u32 = WM_APP + 26;
const LOADING_TIMER: usize = 2;
thread_local! { static APP: RefCell<Option<Manager>> = const { RefCell::new(None) }; }

fn wide(value: impl AsRef<OsStr>) -> Vec<u16> {
    value.as_ref().encode_wide().chain(Some(0)).collect()
}

#[derive(Default)]
struct Page {
    process: Option<Child>,
    window: HWND,
    error: String,
}

struct Manager {
    window: HWND,
    root: PathBuf,
    home: PathBuf,
    pages: [Page; 3],
    buttons: [HWND; 6],
    active: usize,
    closing: bool,
    awaiting: Option<usize>,
    fullscreen: Option<WINDOWPLACEMENT>,
    font: HFONT,
    icons: [HICON; 3],
    hovered: Option<usize>,
    theme: &'static str,
    dark: bool,
    colors: [u32; 5],
    loading_since: Instant,
    animate_loading: bool,
}

impl Manager {
    unsafe fn new(window: HWND, root: PathBuf, home: PathBuf) -> Self {
        let config = saved(&home, "settings_v4.json");
        let saved_id = config["theme"].as_str().unwrap_or("blue_dark");
        let fallback = match saved_id {
            "light" => "blue_light".into(),
            "green" | "brown" | "yellow" => format!("{saved_id}_dark"),
            "purple" => "violet_dark".into(),
            "cream_dark" | "cream_light" => saved_id.replace("cream", "brown"),
            _ => saved_id.replace('-', "_"),
        };
        let shared = workspace_theme::read(&home.join("data/workspace-theme.txt"));
        let theme = shared.as_deref().unwrap_or(&fallback);
        let (theme, dark, colors) = header_palette(theme);
        let mut manager = Self {
            window,
            root,
            home,
            pages: Default::default(),
            buttons: [null_mut(); 6],
            active: 0,
            closing: false,
            awaiting: None,
            fullscreen: None,
            font: null_mut(),
            icons: [null_mut(); 3],
            hovered: None,
            theme,
            dark,
            colors,
            loading_since: Instant::now(),
            animate_loading: loading::motion_enabled(),
        };
        for (i, title) in TABS
            .into_iter()
            .chain(["Свернуть", "Развернуть", "Закрыть"])
            .enumerate()
        {
            manager.buttons[i] = CreateWindowExW(
                0,
                wide("BUTTON").as_ptr(),
                wide(title).as_ptr(),
                WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_OWNERDRAW as u32,
                0,
                0,
                0,
                0,
                window,
                (100 + i) as _,
                GetModuleHandleW(null()),
                null(),
            );
        }
        manager.set_header_scale();
        manager.update_title();
        manager
    }

    unsafe fn pixels(&self, logical: i32) -> i32 {
        (logical * GetDpiForWindow(self.window).max(96) as i32 + 48) / 96
    }

    unsafe fn set_header_scale(&mut self) {
        if !self.font.is_null() {
            DeleteObject(self.font);
        }
        self.font = CreateFontW(
            -self.pixels(15),
            0,
            0,
            0,
            FW_MEDIUM as i32,
            0,
            0,
            0,
            DEFAULT_CHARSET as u32,
            0,
            0,
            CLEARTYPE_QUALITY as u32,
            0,
            wide("Segoe UI").as_ptr(),
        );
        self.reload_icons();
    }

    unsafe fn reload_icons(&mut self) {
        let size = self.pixels(24);
        let first_id = if self.dark { 2 } else { 5 };
        for (index, current) in self.icons.iter_mut().enumerate() {
            if !current.is_null() {
                DestroyIcon(*current);
            }
            *current = LoadImageW(
                GetModuleHandleW(null()),
                (index + first_id) as _,
                IMAGE_ICON,
                size,
                size,
                0,
            );
        }
    }

    unsafe fn update_title(&self) {
        let dark = i32::from(self.dark);
        DwmSetWindowAttribute(self.window, 20, (&dark as *const i32).cast(), 4);
    }

    unsafe fn refresh_theme(&mut self) {
        let Some(id) = workspace_theme::read(&self.home.join("data/workspace-theme.txt")) else {
            return;
        };
        if id == self.theme {
            return;
        }
        let (theme, dark, colors) = header_palette(&id);
        self.theme = theme;
        self.colors = colors;
        if dark != self.dark {
            self.dark = dark;
            self.reload_icons();
            self.update_title();
        }
        InvalidateRect(self.window, null(), 0);
        for button in self.buttons {
            InvalidateRect(button, null(), 0);
        }
    }

    fn header_height(&self) -> i32 {
        if self.fullscreen.is_some() {
            0
        } else {
            unsafe { self.pixels(HEADER_HEIGHT) }
        }
    }

    unsafe fn tab_group(&self, width: i32) -> RECT {
        let total =
            TAB_WIDTHS.iter().map(|w| self.pixels(*w)).sum::<i32>() + self.pixels(TAB_GAP) * 2;
        let left = (width - total) / 2;
        RECT {
            left,
            right: left + total,
            top: self.pixels(4),
            bottom: self.pixels(40),
        }
    }

    unsafe fn layout(&self) {
        let mut rect = RECT::default();
        GetClientRect(self.window, &mut rect);
        let header = self.header_height();
        let group = self.tab_group(rect.right);
        let mut left = group.left;
        let top = group.top;
        let height = group.bottom - top;
        for (i, button) in self.buttons.iter().enumerate() {
            if i >= 3 {
                let w = self.pixels(46);
                let inset = if IsZoomed(self.window) != 0 {
                    0
                } else {
                    self.pixels(4)
                };
                MoveWindow(
                    *button,
                    rect.right - (6 - i) as i32 * w,
                    inset,
                    w,
                    (header - inset).max(1),
                    1,
                );
                ShowWindow(*button, if header > 0 { SW_SHOWNA } else { SW_HIDE });
                if i == 4 {
                    let title = if IsZoomed(self.window) != 0 {
                        "Восстановить"
                    } else {
                        "Развернуть"
                    };
                    SetWindowTextW(*button, wide(title).as_ptr());
                }
                InvalidateRect(*button, null(), 0);
                continue;
            }
            let width = self.pixels(TAB_WIDTHS[i]);
            MoveWindow(*button, left, top, width, height, 1);
            ShowWindow(*button, if header > 0 { SW_SHOWNA } else { SW_HIDE });
            left += width + self.pixels(TAB_GAP);
        }
        for (i, page) in self.pages.iter().enumerate() {
            if !page.window.is_null() {
                SetWindowPos(
                    page.window,
                    null_mut(),
                    0,
                    header,
                    rect.right,
                    (rect.bottom - header).max(1),
                    SWP_NOZORDER
                        | SWP_NOACTIVATE
                        | if i == self.active {
                            SWP_SHOWWINDOW
                        } else {
                            SWP_HIDEWINDOW
                        },
                );
            }
        }
        InvalidateRect(self.window, null(), 0);
    }

    fn is_loading(&self) -> bool {
        let page = &self.pages[self.active];
        page.window.is_null() && page.error.is_empty() && !self.closing
    }

    unsafe fn update_loading_timer(&self) {
        if self.animate_loading && self.is_loading() && IsIconic(self.window) == 0 {
            SetTimer(self.window, LOADING_TIMER, 33, None);
        } else {
            KillTimer(self.window, LOADING_TIMER);
        }
    }

    unsafe fn loading_frame(&self) {
        if self.is_loading() && IsIconic(self.window) == 0 {
            let mut area = RECT::default();
            GetClientRect(self.window, &mut area);
            area.top = self.header_height();
            InvalidateRect(self.window, &area, 0);
        } else {
            KillTimer(self.window, LOADING_TIMER);
        }
    }

    fn start_page(&self, i: usize) -> io::Result<Child> {
        let exe = self
            .root
            .join(if i == 1 { "Kadr.exe" } else { "Sorter.exe" });
        let mut cmd = Command::new(exe);
        if i == 2 {
            cmd.arg("--workspace-gifer");
        }
        cmd.env("CONTENT_MANAGER_PARENT", (self.window as usize).to_string())
            .env("CONTENT_MANAGER_PID", std::process::id().to_string())
            .env(
                "CONTENT_MANAGER_THEME_FILE",
                self.home.join("data/workspace-theme.txt"),
            )
            .env("CONTENT_MANAGER_INITIAL_THEME", self.theme)
            .env(
                "MEDIACATEGORIZER_HOME",
                if i == 2 {
                    self.home.join("workspaces/GIFER")
                } else {
                    self.home.clone()
                },
            )
            .env("GIFER_DATA_DIR", self.home.join("data/GIFER"))
            .env("PYINSTALLER_RESET_ENVIRONMENT", "1")
            .current_dir(&self.root);
        if i == 1 {
            cmd.env("LOCALAPPDATA", self.home.join("data"));
            let temp = self.home.join("temp/kadr");
            fs::create_dir_all(&temp)?;
            cmd.env("TMP", &temp).env("TEMP", temp);
        }
        let path = env::var_os("PATH").unwrap_or_default();
        let paths = std::iter::once(self.root.join("ffmpeg")).chain(env::split_paths(&path));
        cmd.env("PATH", env::join_paths(paths).map_err(io::Error::other)?);
        cmd.spawn()
    }

    unsafe fn select(&mut self, i: usize) {
        if i >= self.pages.len() || self.closing {
            return;
        }
        let old = self.pages[self.active].window;
        if !old.is_null() && IsWindowEnabled(old) == 0 {
            self.focus_dialog();
            return;
        }
        self.active = i;
        if self.pages[i].process.is_none() {
            self.loading_since = Instant::now();
            self.pages[i].error.clear();
            match self.start_page(i) {
                Ok(child) => self.pages[i].process = Some(child),
                Err(e) => {
                    self.pages[i].error = format!(
                        "Не удалось открыть {}. {}. Нажмите вкладку ещё раз.",
                        TABS[i], e
                    )
                }
            }
        }
        self.layout();
        self.update_loading_timer();
        for b in self.buttons {
            InvalidateRect(b, null(), 0);
        }
        let child = self.pages[i].window;
        if !child.is_null() {
            SetFocus(child);
        }
    }

    unsafe fn ready(&mut self, hwnd: HWND) {
        let mut pid = 0;
        GetWindowThreadProcessId(hwnd, &mut pid);
        if GetParent(hwnd) != self.window {
            return;
        }
        if let Some(i) = self
            .pages
            .iter()
            .position(|p| p.process.as_ref().is_some_and(|c| c.id() == pid))
        {
            self.pages[i].window = hwnd;
            self.layout();
            self.update_loading_timer();
            if i == self.active {
                SetFocus(hwnd);
            }
        }
    }

    unsafe fn focus_dialog(&self) {
        let page = &self.pages[self.active];
        if page.window.is_null() || IsWindowEnabled(page.window) != 0 {
            return;
        }
        let Some(child) = page.process.as_ref() else {
            return;
        };
        let mut candidate = (self.window, child.id(), null_mut::<core::ffi::c_void>());
        unsafe extern "system" fn find(hwnd: HWND, context: LPARAM) -> i32 {
            let (host, child, found) = &mut *(context as *mut (HWND, u32, HWND));
            let mut pid = 0;
            GetWindowThreadProcessId(hwnd, &mut pid);
            if pid == *child
                && GetAncestor(hwnd, GA_ROOTOWNER) == *host
                && IsWindowVisible(hwnd) != 0
                && IsWindowEnabled(hwnd) != 0
                && GetWindowLongW(hwnd, GWL_EXSTYLE) as u32 & WS_EX_NOACTIVATE == 0
            {
                *found = hwnd;
                return 0;
            }
            1
        }
        EnumWindows(Some(find), &mut candidate as *mut _ as LPARAM);
        if !candidate.2.is_null() {
            if IsIconic(candidate.2) != 0 {
                ShowWindowAsync(candidate.2, SW_RESTORE);
            }
            SetForegroundWindow(candidate.2);
        }
    }

    unsafe fn tick(&mut self) {
        self.refresh_theme();
        let mut cursor = POINT::default();
        let hovered = if self.fullscreen.is_none() && GetCursorPos(&mut cursor) != 0 {
            let under_cursor = WindowFromPoint(cursor);
            self.buttons
                .iter()
                .position(|button| *button == under_cursor)
        } else {
            None
        };
        if self.hovered != hovered {
            for index in [self.hovered, hovered].into_iter().flatten() {
                InvalidateRect(self.buttons[index], null(), 0);
            }
            self.hovered = hovered;
        }
        for (i, page) in self.pages.iter_mut().enumerate() {
            if let Some(status) = page
                .process
                .as_mut()
                .and_then(|c| c.try_wait().ok().flatten())
            {
                page.process = None;
                page.window = null_mut();
                if self.awaiting == Some(i) {
                    self.awaiting = None;
                }
                if !self.closing {
                    page.error = if status.success() {
                        "Вкладка закрыта.".into()
                    } else {
                        format!("{} завершилась с ошибкой ({}).", TABS[i], status)
                    };
                    page.error
                        .push_str(" Чтобы открыть снова, нажмите вкладку.");
                    InvalidateRect(self.window, null(), 0);
                }
            }
        }
        if self.closing && self.awaiting.is_none() {
            // Close tools before the sorter. Their own save/cancel decisions are authoritative.
            if let Some(i) = [2, 1, 0]
                .into_iter()
                .find(|&i| self.pages[i].process.is_some())
            {
                let child = self.pages[i].window;
                if !child.is_null() {
                    self.active = i;
                    self.layout();
                    if IsWindowEnabled(child) == 0 {
                        self.closing = false;
                        self.focus_dialog();
                        return;
                    }
                    self.awaiting = Some(i);
                    PostMessageW(child, WM_CLOSE, 0, 0);
                }
            } else {
                self.persist();
                DestroyWindow(self.window);
            }
        }
    }

    unsafe fn fullscreen(&mut self, enable: bool) {
        if self.active != 0 || enable == self.fullscreen.is_some() {
            return;
        }
        if enable {
            let mut placement = WINDOWPLACEMENT {
                length: size_of::<WINDOWPLACEMENT>() as _,
                ..Default::default()
            };
            GetWindowPlacement(self.window, &mut placement);
            self.fullscreen = Some(placement);
            let mut info = MONITORINFO {
                cbSize: size_of::<MONITORINFO>() as _,
                ..Default::default()
            };
            GetMonitorInfoW(
                MonitorFromWindow(self.window, MONITOR_DEFAULTTONEAREST),
                &mut info,
            );
            let r = info.rcMonitor;
            SetWindowLongPtrW(
                self.window,
                GWL_STYLE,
                (WS_POPUP | WS_CLIPCHILDREN | WS_VISIBLE) as _,
            );
            SetWindowPos(
                self.window,
                null_mut(),
                r.left,
                r.top,
                r.right - r.left,
                r.bottom - r.top,
                SWP_NOZORDER | SWP_FRAMECHANGED,
            );
        } else if let Some(p) = self.fullscreen.take() {
            SetWindowLongPtrW(
                self.window,
                GWL_STYLE,
                (WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN | WS_VISIBLE) as _,
            );
            SetWindowPlacement(self.window, &p);
            SetWindowPos(
                self.window,
                null_mut(),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED,
            );
        }
        self.layout();
    }

    unsafe fn persist(&self) {
        let mut p = self.fullscreen.unwrap_or_default();
        if self.fullscreen.is_none() {
            p.length = size_of::<WINDOWPLACEMENT>() as _;
            if GetWindowPlacement(self.window, &mut p) == 0 {
                return;
            }
        }
        let r = p.rcNormalPosition;
        let path = self.home.join("data/manager-window.json");
        let tmp = path.with_extension(format!("{}.tmp", std::process::id()));
        let _ = fs::create_dir_all(path.parent().unwrap());
        let config = serde_json::json!({"bounds":[r.left,r.top,r.right,r.bottom],"maximized":p.showCmd==SW_SHOWMAXIMIZED as u32});
        if fs::write(&tmp, config.to_string()).is_ok() {
            let _ = fs::rename(&tmp, path);
        }
    }

    unsafe fn draw_tab(&self, item: &DRAWITEMSTRUCT) {
        let i = (item.CtlID as usize).wrapping_sub(100);
        if i >= self.buttons.len() {
            return;
        }
        let dc = item.hDC;
        let mut r = item.rcItem;
        let [bg, _, text_color, accent, _] = self.colors;
        let focused = item.itemState & ODS_FOCUS != 0 && item.itemState & ODS_NOFOCUSRECT == 0;
        let hover = self.hovered == Some(i) || item.itemState & ODS_SELECTED != 0;
        if i >= 3 {
            let close = hover && i == 5;
            let surface = if close {
                0x00312ac4
            } else if hover || focused {
                color_mix(bg, text_color, 13)
            } else {
                bg
            };
            fill(dc, &r, surface);
            let pen = CreatePen(
                PS_SOLID,
                self.pixels(1),
                if close { 0xffffff } else { text_color },
            );
            let old = SelectObject(dc, pen);
            let brush = SelectObject(dc, GetStockObject(NULL_BRUSH));
            let (x, y, d) = (r.right / 2, r.bottom / 2, self.pixels(5));
            let line = |x1, y1, x2, y2| {
                MoveToEx(dc, x1, y1, null_mut());
                LineTo(dc, x2, y2);
            };
            match i {
                3 => line(x - d, y, x + d + 1, y),
                4 if IsZoomed(self.window) != 0 => {
                    let k = self.pixels(2);
                    Rectangle(dc, x - d, y - d + k, x + d - k + 1, y + d + 1);
                    line(x - d + k, y - d + k, x - d + k, y - d);
                    line(x - d + k, y - d, x + d, y - d);
                    line(x + d, y - d, x + d, y + d - k);
                    line(x + d, y + d - k, x + d - k, y + d - k);
                }
                4 => {
                    Rectangle(dc, x - d, y - d, x + d + 1, y + d + 1);
                }
                _ => {
                    line(x - d, y - d, x + d + 1, y + d + 1);
                    line(x - d, y + d, x + d + 1, y - d - 1);
                }
            }
            SelectObject(dc, brush);
            SelectObject(dc, old);
            DeleteObject(pen);
            return;
        }
        let selected = i == self.active;
        fill(
            dc,
            &r,
            if hover || focused {
                color_mix(bg, accent, 10)
            } else {
                bg
            },
        );
        if selected {
            let cx = r.right / 2;
            let mark = RECT {
                left: cx - self.pixels(13),
                right: cx + self.pixels(13),
                top: r.bottom - self.pixels(3),
                bottom: r.bottom,
            };
            rounded_rect(dc, &mark, self.pixels(3), accent, accent);
        }
        let old = SelectObject(dc, self.font);
        SetBkMode(dc, TRANSPARENT as i32);
        SetTextColor(
            dc,
            if selected && self.dark {
                accent
            } else {
                text_color
            },
        );
        let text = wide(TABS[i]);
        let mut text_size = SIZE::default();
        GetTextExtentPoint32W(dc, text.as_ptr(), (text.len() - 1) as i32, &mut text_size);
        let icon_size = if self.icons[i].is_null() {
            0
        } else {
            self.pixels(24)
        };
        let gap = if icon_size == 0 { 0 } else { self.pixels(7) };
        let start = r.left + (r.right - r.left - text_size.cx - icon_size - gap) / 2;
        if icon_size > 0 {
            DrawIconEx(
                dc,
                start,
                r.top + (r.bottom - r.top - icon_size) / 2,
                self.icons[i],
                icon_size,
                icon_size,
                0,
                null_mut(),
                DI_NORMAL,
            );
        }
        r.left = start + icon_size + gap;
        DrawTextW(
            dc,
            text.as_ptr(),
            -1,
            &mut r,
            DT_LEFT | DT_VCENTER | DT_SINGLELINE,
        );
        SelectObject(dc, old);
    }

    unsafe fn paint(&self) {
        let mut ps = PAINTSTRUCT::default();
        let dc = BeginPaint(self.window, &mut ps);
        let message = &self.pages[self.active].error;
        if self.pages[self.active].window.is_null() && message.is_empty() {
            let top = self.header_height();
            if ps.rcPaint.top < top {
                let mut header = ps.rcPaint;
                header.bottom = header.bottom.min(top);
                fill(dc, &header, self.colors[0]);
            }
            if ps.rcPaint.bottom > top {
                let mut area = RECT::default();
                GetClientRect(self.window, &mut area);
                area.top = top;
                // Present the complete loading frame once. Clearing the visible
                // body before the blit exposes a blank frame during animation.
                if !loading::paint(self, dc, area) {
                    fill(dc, &area, self.colors[0]);
                }
            }
        } else {
            fill(dc, &ps.rcPaint, self.colors[0]);
        }
        if self.pages[self.active].window.is_null() && !message.is_empty() {
            let mut r = RECT::default();
            GetClientRect(self.window, &mut r);
            r.top = self.header_height();
            let old = SelectObject(dc, self.font);
            SetTextColor(dc, self.colors[2]);
            SetBkMode(dc, TRANSPARENT as i32);
            DrawTextW(
                dc,
                wide(message).as_ptr(),
                -1,
                &mut r,
                DT_CENTER | DT_VCENTER | DT_SINGLELINE,
            );
            SelectObject(dc, old);
        }
        EndPaint(self.window, &ps);
    }
}

impl Drop for Manager {
    fn drop(&mut self) {
        unsafe {
            DeleteObject(self.font);
            for icon in self.icons {
                if !icon.is_null() {
                    DestroyIcon(icon);
                }
            }
        }
    }
}

fn color_mix(background: u32, foreground: u32, percent: u32) -> u32 {
    [0, 8, 16].into_iter().fold(0, |result, shift| {
        let bg = (background >> shift) & 0xff;
        let fg = (foreground >> shift) & 0xff;
        result | (((bg * (100 - percent) + fg * percent) / 100) << shift)
    })
}

unsafe fn rounded_rect(dc: HDC, rect: &RECT, diameter: i32, color: u32, border: u32) {
    let brush = SelectObject(dc, GetStockObject(DC_BRUSH));
    let pen = SelectObject(dc, GetStockObject(DC_PEN));
    SetDCBrushColor(dc, color);
    SetDCPenColor(dc, border);
    RoundRect(
        dc,
        rect.left,
        rect.top,
        rect.right,
        rect.bottom,
        diameter,
        diameter,
    );
    SelectObject(dc, pen);
    SelectObject(dc, brush);
}

unsafe fn fill(dc: HDC, rect: &RECT, color: u32) {
    let brush = CreateSolidBrush(color);
    FillRect(dc, rect, brush);
    DeleteObject(brush);
}

unsafe extern "system" fn wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    // Keep the system resize edges and snap behaviour, but return the
    // caption to the client. This runs during creation and nested resizes.
    if msg == WM_NCCALCSIZE && lp != 0 {
        let rect = lp as *mut RECT;
        let top = (*rect).top;
        let left = (*rect).left;
        DefWindowProcW(hwnd, msg, wp, lp);
        (*rect).top = top
            + if IsZoomed(hwnd) != 0 {
                (*rect).left - left
            } else {
                0
            };
        return 0;
    }
    if msg == WM_NCACTIVATE {
        return DefWindowProcW(hwnd, msg, wp, -1);
    }
    if msg == WM_DESTROY {
        PostQuitMessage(0);
        return 0;
    }
    let handled = APP.with(|cell| {
        let mut slot = cell.try_borrow_mut().ok()?;
        let m = slot.as_mut()?;
        match msg {
            WM_NCHITTEST if m.fullscreen.is_none() => {
                let mut p = POINT {
                    x: lp as i16 as i32,
                    y: (lp >> 16) as i16 as i32,
                };
                ScreenToClient(hwnd, &mut p);
                let mut r = RECT::default();
                GetClientRect(hwnd, &mut r);
                if p.x < 0 || p.x >= r.right || p.y < 0 || p.y >= r.bottom {
                    return None;
                }
                if IsZoomed(hwnd) == 0 && p.y < m.pixels(5) {
                    return Some(if p.x < m.pixels(10) {
                        HTTOPLEFT
                    } else if p.x >= r.right - m.pixels(10) {
                        HTTOPRIGHT
                    } else {
                        HTTOP
                    } as _);
                }
                return Some(if p.y < m.header_height() {
                    HTCAPTION
                } else {
                    HTCLIENT
                } as _);
            }
            WM_COMMAND if (103..106).contains(&(wp & 0xffff)) => {
                let command = match wp & 0xffff {
                    103 => SC_MINIMIZE,
                    104 if IsZoomed(hwnd) != 0 => SC_RESTORE,
                    104 => SC_MAXIMIZE,
                    _ => SC_CLOSE,
                };
                PostMessageW(hwnd, WM_SYSCOMMAND, command as _, 0);
            }
            WM_COMMAND if (100..103).contains(&(wp & 0xffff)) => m.select((wp & 0xffff) - 100),
            WM_SIZE => {
                if wp != SIZE_MINIMIZED as usize {
                    m.layout();
                }
                m.update_loading_timer();
            }
            WM_DPICHANGED => {
                let r = *(lp as *const RECT);
                SetWindowPos(
                    hwnd,
                    null_mut(),
                    r.left,
                    r.top,
                    r.right - r.left,
                    r.bottom - r.top,
                    SWP_NOZORDER | SWP_NOACTIVATE,
                );
                m.set_header_scale();
                m.layout();
            }
            WM_GETMINMAXINFO => {
                let limit = &mut *(lp as *mut MINMAXINFO);
                limit.ptMinTrackSize.x = m.pixels(840);
                limit.ptMinTrackSize.y = m.pixels(600);
            }
            WM_DRAWITEM if lp != 0 => m.draw_tab(&*(lp as *const DRAWITEMSTRUCT)),
            WM_PAINT => m.paint(),
            WM_ACTIVATE if wp & 0xffff != WA_INACTIVE as usize => {
                PostMessageW(hwnd, FOCUS_DIALOG, 0, 0);
                return None;
            }
            FOCUS_DIALOG => m.focus_dialog(),
            WM_SETTINGCHANGE => {
                m.animate_loading = loading::motion_enabled();
                m.update_loading_timer();
                InvalidateRect(hwnd, null(), 0);
                return None;
            }
            READY => m.ready(lp as HWND),
            FULLSCREEN => m.fullscreen(wp != 0),
            WM_CLOSE => m.closing = true,
            VETO => {
                m.closing = false;
                m.awaiting = None;
            }
            CLOSING if lp as HWND == m.pages[0].window => m.closing = true,
            WM_TIMER if wp == LOADING_TIMER => m.loading_frame(),
            WM_TIMER => m.tick(),
            WM_ERASEBKGND => return Some(1),
            _ => return None,
        }
        Some(0)
    });
    handled.unwrap_or_else(|| DefWindowProcW(hwnd, msg, wp, lp))
}

fn saved(home: &Path, name: &str) -> serde_json::Value {
    fs::read(home.join("data").join(name))
        .ok()
        .and_then(|bytes| serde_json::from_slice(&bytes).ok())
        .unwrap_or_default()
}

fn header_palette(id: &str) -> (&'static str, bool, [u32; 5]) {
    let (key, _, dark, c) = workspace_theme::themes()
        .find(|(key, _, _, _)| *key == id)
        .or_else(|| workspace_theme::themes().find(|(key, _, _, _)| *key == "blue_dark"))
        .expect("default theme");
    (key, dark, [c[0], c[1], c[7], c[9], c[5]])
}

unsafe fn gui(root: PathBuf, home: PathBuf) -> io::Result<()> {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    let mutex = CreateMutexW(null(), 0, wide("MediaCategorizer.Running").as_ptr());
    let instance = GetModuleHandleW(null());
    let class = wide("ContentManager.Workspace");
    let wc = WNDCLASSW {
        lpfnWndProc: Some(wndproc),
        hInstance: instance,
        lpszClassName: class.as_ptr(),
        hCursor: LoadCursorW(null_mut(), IDC_ARROW),
        hIcon: LoadIconW(instance, 1 as _),
        ..Default::default()
    };
    if RegisterClassW(&wc) == 0 {
        return Err(io::Error::last_os_error());
    }
    let cfg = saved(&home, "manager-window.json");
    let maximized = cfg["maximized"]
        .as_bool()
        .or_else(|| saved(&home, "settings_v4.json")["window_maximized"].as_bool())
        .unwrap_or(true);
    let mut bounds = (CW_USEDEFAULT, CW_USEDEFAULT, 1330, 850);
    if let Some(a) = cfg["bounds"].as_array().filter(|a| a.len() == 4) {
        let v: Vec<i32> = a
            .iter()
            .filter_map(|v| v.as_i64().and_then(|n| i32::try_from(n).ok()))
            .collect();
        if let [l, t, r, b] = v[..] {
            let rect = RECT {
                left: l,
                top: t,
                right: r,
                bottom: b,
            };
            if r.saturating_sub(l) >= 500
                && b.saturating_sub(t) >= 400
                && !MonitorFromRect(&rect, MONITOR_DEFAULTTONULL).is_null()
            {
                bounds = (l, t, r.saturating_sub(l), b.saturating_sub(t));
            }
        }
    }
    let hwnd = CreateWindowExW(
        0,
        class.as_ptr(),
        wide(TITLE).as_ptr(),
        WS_CLIPCHILDREN | WS_OVERLAPPEDWINDOW,
        bounds.0,
        bounds.1,
        bounds.2,
        bounds.3,
        null_mut(),
        null_mut(),
        instance,
        null(),
    );
    if hwnd.is_null() {
        return Err(io::Error::last_os_error());
    }
    let manager = Manager::new(hwnd, root, home);
    APP.with(|a| *a.borrow_mut() = Some(manager));
    APP.with(|a| a.borrow().as_ref().unwrap().layout());
    ShowWindow(hwnd, if maximized { SW_SHOWMAXIMIZED } else { SW_SHOW });
    SetTimer(hwnd, 1, 100, None);
    PostMessageW(hwnd, WM_COMMAND, 100, 0);
    let mut message = MSG::default();
    while GetMessageW(&mut message, null_mut(), 0, 0) > 0 {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    APP.with(|a| a.borrow_mut().take());
    if !mutex.is_null() {
        CloseHandle(mutex);
    }
    Ok(())
}

fn run() -> io::Result<()> {
    let root = env::current_exe()?.parent().unwrap().to_owned();
    let args: Vec<_> = env::args_os().skip(1).collect();
    if args
        .first()
        .is_some_and(|a| a.to_string_lossy().starts_with("--verify-"))
    {
        let status = Command::new(root.join("Sorter.exe")).args(args).status()?;
        std::process::exit(status.code().unwrap_or(1));
    }
    let home = env::var_os("MEDIACATEGORIZER_HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| root.clone());
    unsafe { gui(root, home) }
}

fn main() {
    if let Err(e) = run() {
        unsafe {
            MessageBoxW(
                null_mut(),
                wide(e.to_string()).as_ptr(),
                wide(TITLE).as_ptr(),
                MB_ICONERROR,
            );
        }
    }
}

#[cfg(test)]
mod workspace_tests {
    use super::*;
    use std::time::{Duration, Instant};

    unsafe fn until(mut ready: impl FnMut() -> bool) {
        let deadline = Instant::now() + Duration::from_secs(30);
        while !ready() {
            let mut msg = MSG::default();
            while PeekMessageW(&mut msg, null_mut(), 0, 0, PM_REMOVE) != 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            assert!(Instant::now() < deadline, "workspace response timed out");
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    #[test]
    #[ignore = "requires staged Qt and FFmpeg workers in CONTENT_MANAGER_TEST_BUNDLE"]
    fn all_workspaces_embed_switch_resize_and_close() {
        let root = PathBuf::from(env::var_os("CONTENT_MANAGER_TEST_BUNDLE").unwrap());
        let home = PathBuf::from(env::var_os("CONTENT_MANAGER_TEST_PROFILE").unwrap());
        unsafe {
            SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
            let instance = GetModuleHandleW(null());
            let class = wide("ContentManager.Workspace.Test");
            let wc = WNDCLASSW {
                lpfnWndProc: Some(wndproc),
                hInstance: instance,
                lpszClassName: class.as_ptr(),
                ..Default::default()
            };
            assert_ne!(RegisterClassW(&wc), 0);
            let hwnd = CreateWindowExW(
                0,
                class.as_ptr(),
                wide("Workspace verification").as_ptr(),
                WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN,
                0,
                0,
                1280,
                850,
                null_mut(),
                null_mut(),
                instance,
                null(),
            );
            assert!(!hwnd.is_null());
            APP.with(|a| *a.borrow_mut() = Some(Manager::new(hwnd, root, home)));
            APP.with(|a| loading::verify_frames(a.borrow().as_ref().unwrap()));
            // Caption commands must queue Windows system commands. Inspect
            // them before dispatch so this test never steals desktop focus.
            for (id, command) in [(103, SC_MINIMIZE), (104, SC_MAXIMIZE), (105, SC_CLOSE)] {
                SendMessageW(hwnd, WM_COMMAND, id, 0);
                let mut queued = MSG::default();
                assert_ne!(
                    PeekMessageW(&mut queued, hwnd, WM_SYSCOMMAND, WM_SYSCOMMAND, PM_REMOVE),
                    0
                );
                assert_eq!(queued.wParam, command as usize);
            }
            APP.with(|a| {
                let app = a.borrow();
                let manager = app.as_ref().unwrap();
                manager.layout();
                let mut last = RECT::default();
                GetWindowRect(manager.buttons[2], &mut last);
                for button in &manager.buttons[3..] {
                    let mut r = RECT::default();
                    GetWindowRect(*button, &mut r);
                    assert!(r.left >= last.right && r.right > r.left);
                    assert!(r.top <= last.bottom && r.bottom >= last.top);
                    last = r;
                }
            });
            SetTimer(hwnd, 1, 50, None);
            let mut first: HWND = null_mut();
            for i in [0, 1, 2, 0] {
                APP.with(|a| a.borrow_mut().as_mut().unwrap().select(i));
                until(|| APP.with(|a| !a.borrow().as_ref().unwrap().pages[i].window.is_null()));
                APP.with(|a| {
                    let a = a.borrow();
                    let m = a.as_ref().unwrap();
                    assert_eq!(m.active, i);
                    let child = m.pages[i].window;
                    assert_eq!(GetParent(child), hwnd);
                    if i == 0 {
                        if first.is_null() {
                            first = child
                        } else {
                            assert_eq!(first, child)
                        }
                    }
                    for (j, p) in m
                        .pages
                        .iter()
                        .enumerate()
                        .filter(|(_, p)| !p.window.is_null())
                    {
                        assert_eq!(
                            GetWindowLongW(p.window, GWL_STYLE) as u32 & WS_VISIBLE != 0,
                            i == j
                        );
                    }
                    let mut parent = RECT::default();
                    let mut page = RECT::default();
                    GetClientRect(hwnd, &mut parent);
                    GetClientRect(child, &mut page);
                    assert_eq!(page.right, parent.right);
                    assert_eq!(page.bottom, parent.bottom - m.header_height());
                    let group = m.tab_group(parent.right);
                    assert!((group.left + group.right - parent.right).abs() <= 1);
                    let mut first = RECT::default();
                    let mut last = RECT::default();
                    let mut window = RECT::default();
                    GetWindowRect(m.buttons[0], &mut first);
                    GetWindowRect(m.buttons[2], &mut last);
                    GetWindowRect(hwnd, &mut window);
                    assert!((first.left + last.right - window.left - window.right).abs() <= 1);
                    let mut middle = RECT::default();
                    GetWindowRect(m.buttons[1], &mut middle);
                    assert_eq!(middle.left - first.right, m.pixels(TAB_GAP));
                    assert_eq!(last.left - middle.right, m.pixels(TAB_GAP));
                });
                // Resize the native container between tab switches.
                MoveWindow(hwnd, 0, 0, 1100 + 40 * i as i32, 790 + 12 * i as i32, 0);
            }
            let path = APP.with(|a| {
                a.borrow()
                    .as_ref()
                    .unwrap()
                    .home
                    .join("data/workspace-theme.txt")
            });
            fs::create_dir_all(path.parent().unwrap()).unwrap();
            for theme in ["rose_light", "green_dark"] {
                fs::write(&path, theme).unwrap();
                until(|| APP.with(|a| a.borrow().as_ref().unwrap().theme == theme));
                APP.with(|a| {
                    let a = a.borrow();
                    let manager = a.as_ref().unwrap();
                    let (_, dark, colors) = header_palette(theme);
                    assert_eq!((manager.dark, manager.colors), (dark, colors));
                });
            }
            PostMessageW(hwnd, WM_CLOSE, 0, 0);
            until(|| IsWindow(hwnd) == 0);
            APP.with(|a| {
                let m = a.borrow_mut().take().unwrap();
                assert!(m.pages.iter().all(|p| p.process.is_none()));
            });
        }
    }
}
