use std::ptr::null_mut;

use crate::media::{self, Quality};
use crate::settings::{Palette, RATE_LABELS, SIZES};
use crate::win::*;
use crate::{App, ResultState};

#[path = "editor_view.rs"]
mod editor;

pub const MIN_WIDTH: i32 = 610;
pub const MIN_HEIGHT: i32 = 565;

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Action {
    Add, Select(usize), Remove, RemoveClip(usize), Folder, OpenResult, Export, Cancel, Play, Step(i32), SetStart, SetEnd, ResetCut,
    ApplyAll, Settings, Theme(usize), Mode(bool), Size(usize), Labels, Remember, SourceFolder, Auto,
    Maximize, Shortcuts, Loop, Mute, Rate(usize), Quality(usize), Reset, Dismiss,
}

pub struct Hit { pub area: Rect, pub action: Action }

pub struct Layout {
    pub scale: f64,
    width: i32,
    height: i32,
    pub queue: Rect,
    compact: bool,
    dense: bool,
    top: i32,
    footer: i32,
    drop_zone: Rect,
    monitor: Rect,
    preview: Rect,
    transport: Rect,
    timeline_panel: Rect,
    pub timeline: Rect,
    pub timeline_click: Rect,
    inspector: Rect,
    fields: [Rect; 3],
    apply: Rect,
    length: Rect,
    destination: Rect,
    pub edits: [Rect; 3],
    pub volume: Rect,
}

impl Layout {
    pub unsafe fn new(hwnd: Hwnd) -> Self {
        let mut scale = GetDpiForWindow(hwnd).max(96) as f64 / 96.0;
        let mut client = Rect::default();
        GetClientRect(hwnd, &mut client);
        if client.width() > 0 && client.height() > 0 {
            scale = scale.min(client.width() as f64 / MIN_WIDTH as f64)
                .min(client.height() as f64 / MIN_HEIGHT as f64);
        }
        let w = (client.width() as f64 / scale).round() as i32;
        let h = (client.height() as f64 / scale).round() as i32;
        Self::at(w, h, scale)
    }

    fn at(w: i32, h: i32, scale: f64) -> Self {
        let compact = w < 820;
        let dense = compact || h < 650;
        let (pad, gap) = if w <= 1030 { (11, 10) } else { (18, 14) };
        let top = 54;
        let footer = 32;
        let y = top;
        let bottom = h - footer;
        let height = (bottom - y).max(0);
        let width = (w - 2 * pad).max(0);
        let sidebar = if compact { (width / 3).clamp(164, 224) }
            else { ((width - 2 * gap) * 85 / 450).max(if w <= 1030 { 165 } else { 220 }) };
        let inspector_width = ((width - 2 * gap) * 100 / 450).max(if w <= 1030 { 245 } else { 252 });
        let inspector_height = if compact { 183 } else { height };
        let upper = (height - if compact { inspector_height + gap } else { 0 }).max(0);
        let queue = Rect::new(pad, y, sidebar, upper);
        let drop_zone = Rect::new(queue.left + 8, y + if dense { 36 } else { 42 }, queue.width() - 16, 34);
        let center = queue.right + gap;
        let center_w = (w - pad - center - if compact { 0 } else { inspector_width + gap }).max(0);
        let timeline_h = if dense { 111 } else { 134 };
        let monitor = Rect::new(center, y, center_w, (upper - timeline_h - gap).max(0));
        let head = if dense { 34 } else { 40 };
        let transport_h = if dense { 44 } else { 50 };
        let transport = Rect::new(center + 1, monitor.bottom - transport_h, center_w - 2, transport_h - 1);
        let preview = Rect::new(center + 1, y + head + 1, center_w - 2, (transport.top - y - head - 1).max(0));
        let timeline_panel = Rect::new(center, monitor.bottom + gap, center_w, timeline_h);
        let timeline = Rect::new(center + 41, timeline_panel.top + if dense { 54 } else { 60 },
            (center_w - 56).max(1), if dense { 32 } else { 43 });
        let timeline_click = Rect::new(timeline.left - 3, timeline.top - 5, timeline.width() + 6, timeline.height() + 11);
        let inspector = if compact { Rect::new(pad, bottom - inspector_height, width, inspector_height) }
            else { Rect::new(w - pad - inspector_width, y, inspector_width, height) };
        let x = inspector.left + 14;
        let inner = if compact { inspector.width() / 2 - 24 } else { inspector.width() - 28 };
        let y = inspector.top + head + if dense { 24 } else { 30 };
        let field = if dense { 32 } else { 36 };
        let middle = if compact { (inner - 8) / 2 } else { inner };
        let time_in = Rect::new(x, y, middle, field);
        let time_out = if compact { Rect::new(x + middle + 8, y, inner - middle - 8, field) }
            else { Rect::new(x, time_in.bottom + 30, inner, field) };
        let length = Rect::new(x, time_out.bottom + 4, inner, 25);
        let apply = Rect::new(x, length.bottom + 3, inner, field);
        let name_x = if compact { inspector.left + inspector.width() / 2 + 8 } else { x };
        let name_y = if compact { y } else { apply.bottom + if dense { 34 } else { 42 } };
        let name = Rect::new(name_x, name_y, inspector.right - 14 - name_x, field);
        let fields = [time_in, time_out, name];
        let mut edits = fields.map(|r| Rect::new(r.left + 3, r.top + 1, (r.width() - 35).max(1), r.height() - 2));
        edits[2].right -= 10;
        let destination = if compact { Rect::new(name_x - 8, name.bottom + 3, inspector.right - name_x + 7, inspector.bottom - name.bottom - 4) }
            else { Rect::new(inspector.left + 1, inspector.bottom - if dense { 106 } else { 122 },
                inspector.width() - 2, if dense { 104 } else { 120 }) };
        let col = (w - 50) / 2;
        let volume = Rect::new(27, 464, (col - 100).max(40), 22);
        Self { scale, width: w, height: h, queue, compact, dense, top, footer, drop_zone, monitor, preview,
            transport, timeline_panel, timeline, timeline_click, inspector, fields, apply, length, destination, edits, volume }
    }

    pub fn pixels(&self, r: Rect) -> Rect {
        let pos = |n: i32| (n as f64 * self.scale).round() as i32;
        Rect { left: pos(r.left), top: pos(r.top), right: pos(r.right), bottom: pos(r.bottom) }
    }
    pub fn logical(&self, point: Point) -> Point {
        Point { x: (point.x as f64 / self.scale).round() as i32, y: (point.y as f64 / self.scale).round() as i32 }
    }
    pub fn queue_capacity(&self) -> usize { ((self.queue.bottom - self.drop_zone.bottom - 16) / 55).max(1) as usize }
    pub fn timeline_x(&self, fraction: f64) -> i32 {
        self.timeline.left + (self.timeline.width() as f64 * fraction.clamp(0.0, 1.0)).round() as i32
    }
    pub fn timeline_fraction(&self, point: Point) -> f64 {
        (point.x - self.timeline.left) as f64 / self.timeline.width() as f64
    }
    pub fn volume_fraction(&self, point: Point) -> f64 {
        ((point.x - self.volume.left) as f64 / self.volume.width() as f64).clamp(0.0, 1.0)
    }
}

struct Canvas<'a> {
    dc: Dc,
    lay: &'a Layout,
    theme: &'a Palette,
    fonts: [Handle; 5],
    hits: Vec<Hit>,
    hover: Option<Action>,
    keyboard_focus: Option<Action>,
}

#[derive(Clone, Copy)]
enum Font { Small, Regular, Strong, Heading, Mono }

pub unsafe fn font(scale: f64, size: usize, height: i32, weight: i32, face: &str) -> Handle {
    let height = (height as f64 * scale * [0.90, 1.0, 1.18][size]).round() as i32;
    CreateFontW(-height, 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, wide(face).as_ptr())
}

impl Canvas<'_> {
    unsafe fn fill(&self, r: Rect, color: Color) {
        if r.width() <= 0 || r.height() <= 0 { return; }
        let brush = CreateSolidBrush(color);
        FillRect(self.dc, &self.lay.pixels(r), brush);
        DeleteObject(brush);
    }
    unsafe fn rounded(&self, r: Rect, radius: i32, color: Color, stroke: Option<Color>) {
        if r.width() <= 0 || r.height() <= 0 { return; }
        let r = self.lay.pixels(r);
        let brush = CreateSolidBrush(color);
        let pen = stroke.map_or_else(|| GetStockObject(8), |c| CreatePen(0, 1, c));
        let old_brush = SelectObject(self.dc, brush);
        let old_pen = SelectObject(self.dc, pen);
        let round = (radius as f64 * self.lay.scale * 2.0).round() as i32;
        RoundRect(self.dc, r.left, r.top, r.right, r.bottom, round, round);
        SelectObject(self.dc, old_pen);
        SelectObject(self.dc, old_brush);
        DeleteObject(brush);
        if stroke.is_some() { DeleteObject(pen); }
    }
    unsafe fn border(&self, r: Rect, radius: i32, color: Color, dashed: bool) {
        if r.width() <= 0 || r.height() <= 0 { return; }
        let r = self.lay.pixels(r);
        let radius = (radius as f64 * self.lay.scale * 2.0).round() as i32;
        let pen = CreatePen(i32::from(dashed), 1, color);
        let old_pen = SelectObject(self.dc, pen);
        let old_brush = SelectObject(self.dc, GetStockObject(5));
        let mode = SetBkMode(self.dc, 1);
        RoundRect(self.dc, r.left, r.top, r.right, r.bottom, radius, radius);
        SetBkMode(self.dc, mode);
        SelectObject(self.dc, old_brush);
        SelectObject(self.dc, old_pen);
        DeleteObject(pen);
    }
    unsafe fn thumbnail(&self, r: Rect, image: &[u8], clip: &media::Clip) {
        let (sw, sh) = media::thumb_size(clip);
        if r.width() <= 0 || r.height() <= 0 { return; }
        let w = sw.min(sh * r.width() / r.height()).max(1);
        let h = sh.min(sw * r.height() / r.width()).max(1);
        let crop = Rect::new((sw - w) / 2, (sh - h) / 2, w, h);
        bitmap_region(self.dc, self.lay.pixels(r), image, sw, sh, crop);
    }
    unsafe fn tint(&self, r: Rect, color: Color, alpha: u8) {
        if r.width() > 0 && r.height() > 0 { tint_rect(self.dc, self.lay.pixels(r), color, alpha); }
    }
    unsafe fn dot(&self, p: Point, radius: i32, color: Color) {
        let r = self.lay.pixels(Rect::new(p.x - radius, p.y - radius, 2 * radius, 2 * radius));
        let brush = CreateSolidBrush(color);
        let old_brush = SelectObject(self.dc, brush);
        let old_pen = SelectObject(self.dc, GetStockObject(8));
        Ellipse(self.dc, r.left, r.top, r.right, r.bottom);
        SelectObject(self.dc, old_pen);
        SelectObject(self.dc, old_brush);
        DeleteObject(brush);
    }
    unsafe fn line(&self, x: i32, y: i32, end_x: i32, end_y: i32, width: i32, color: Color) {
        let bounds = self.lay.pixels(Rect { left: x, top: y, right: end_x, bottom: end_y });
        let pen = CreatePen(0, (width as f64 * self.lay.scale).round() as i32, color);
        let old_pen = SelectObject(self.dc, pen);
        MoveToEx(self.dc, bounds.left, bounds.top, null_mut());
        LineTo(self.dc, bounds.right, bounds.bottom);
        SelectObject(self.dc, old_pen);
        DeleteObject(pen);
    }
    unsafe fn text(&self, r: Rect, text: &str, font: Font, color: Color, place: u32) {
        if r.width() <= 0 || r.height() <= 0 { return; }
        let mut r = self.lay.pixels(r);
        let mut caption = wide(text);
        let count = caption.len() as i32 - 1;
        let old = SelectObject(self.dc, self.fonts[font as usize]);
        SetBkMode(self.dc, 1);
        SetTextColor(self.dc, color);
        DrawTextW(self.dc, caption.as_mut_ptr(), count, &mut r, place | 0x0000_8824);
        SelectObject(self.dc, old);
    }
    unsafe fn label(&self, r: Rect, text: &str) { self.text(r, text, Font::Small, self.theme.muted, TEXT_LEFT); }
    unsafe fn title(&self, r: Rect, text: &str) { self.text(r, text, Font::Strong, self.theme.text, TEXT_LEFT); }
    unsafe fn control(&mut self, r: Rect, text: &str, action: Action, primary: bool, enabled: bool) {
        let t = self.theme;
        let active = matches!(self.hover, Some(a) if a == action);
        let focus = matches!(self.keyboard_focus, Some(a) if a == action);
        let background = if enabled && primary { t.accent } else if enabled && active { t.hover } else { t.surface };
        let foreground = if !enabled { t.muted } else if primary { t.on_accent } else { t.text };
        self.rounded(r, 8, background, focus.then_some(t.accent));
        if focus {
            self.rounded(Rect::new(r.left + 3, r.top + 3, r.width() - 6, r.height() - 6), 6,
                background, Some(if primary { t.on_accent } else { t.accent }));
        }
        self.text(inset(r, 5), text, Font::Regular, foreground, TEXT_CENTER);
        if enabled { self.hits.push(Hit { area: r, action }); }
    }
    unsafe fn toggle(&mut self, r: Rect, text: &str, action: Action, value: bool) {
        let t = self.theme;
        if self.hover == Some(action) || self.keyboard_focus == Some(action) {
            self.rounded(r, 6, t.hover, (self.keyboard_focus == Some(action)).then_some(t.accent));
        }
        self.text(Rect::new(r.left + 7, r.top, r.width() - 53, r.height()), text, Font::Regular, t.text, TEXT_LEFT);
        let s = Rect::new(r.right - 42, r.top + (r.height() - 19) / 2, 34, 19);
        self.rounded(s, 9, if value { t.accent } else { t.track }, None);
        self.dot(Point { x: if value { s.right - 10 } else { s.left + 10 }, y: s.top + 9 }, 6,
            if value { t.on_accent } else { t.text });
        self.hits.push(Hit { area: r, action });
    }
}

fn inset(r: Rect, pad: i32) -> Rect { Rect::new(r.left + pad, r.top, r.width() - 2 * pad, r.height()) }

pub unsafe fn paint(app: &mut App) {
    let mut paint: Paint = std::mem::zeroed();
    let device = BeginPaint(app.hwnd, &mut paint);
    let lay = &app.layout;
    let full = Rect::new(0, 0, lay.width, lay.height);
    let area = lay.pixels(full);
    if area.width() <= 0 || area.height() <= 0 { EndPaint(app.hwnd, &paint); return; }
    let back = CreateCompatibleDC(device);
    let pixmap = CreateCompatibleBitmap(device, area.width(), area.height());
    let buffered = !back.is_null() && !pixmap.is_null();
    let previous = if buffered { SelectObject(back, pixmap) } else { null_mut() };
    draw(app, if buffered { back } else { device });
    if buffered {
        BitBlt(device, 0, 0, area.width(), area.height(), back, 0, 0, SRCCOPY);
        SelectObject(back, previous);
    }
    if !pixmap.is_null() { DeleteObject(pixmap); }
    if !back.is_null() { DeleteDC(back); }
    EndPaint(app.hwnd, &paint);
}

unsafe fn draw(app: &mut App, dc: Dc) {
    let lay = &app.layout;
    let full = Rect::new(0, 0, lay.width, lay.height);
    let size = app.cfg.size;
    let make_font = |height, weight| font(lay.scale, size, height, weight, "Segoe UI");
    let mut c = Canvas { dc, lay, theme: app.palette(),
        fonts: [make_font(11, 400), make_font(13, 400), make_font(13, 550),
            make_font(17, 630), font(lay.scale, size, 11, 400, "Consolas")],
        hits: Vec::new(), hover: app.hover, keyboard_focus: app.keyboard_focus };
    c.fill(full, c.theme.bg);
    if app.show_settings { paint_settings(&mut c, app); } else { editor::paint(&mut c, app); }
    let Canvas { hits, fonts, .. } = c;
    app.hits = hits;
    for handle in fonts { DeleteObject(handle); }
}

unsafe fn paint_settings(c: &mut Canvas, app: &App) {
    let t = c.theme;
    let l = c.lay;
    let width = l.width;
    let bottom = (l.height - 37).max(528);
    editor::settings_actions(c, bottom);
    let card = Rect::new(16, 65, width - 32, 231);
    c.rounded(card, 10, t.panel, None);
    c.title(Rect::new(28, 72, 211, 27), "Оформление");
    let mode = card.right - 214;
    c.control(Rect::new(mode, 74, 94, 25), "Тёмная", Action::Mode(true), t.dark, true);
    c.control(Rect::new(mode + 101, 74, 100, 25), "Светлая", Action::Mode(false), !t.dark, true);
    let columns = if width >= 710 { 5 } else { 4 };
    let column = (card.width() - 18) / columns;
    for (index, (i, theme)) in app.themes.iter().enumerate().filter(|(_, p)| p.dark == t.dark).enumerate() {
        let col = index as i32 % columns;
        let row = index as i32 / columns;
        let step = if columns == 5 { 56 } else { 38 };
        let r = Rect::new(28 + col * column, 110 + row * step, column - 6, step - 5);
        let selected = i == app.cfg.theme;
        let action = Action::Theme(i);
        c.rounded(r, 7, if selected { t.selection } else if c.hover == Some(action) { t.hover } else { t.surface },
            (selected || c.keyboard_focus == Some(action)).then_some(t.accent));
        let mid = r.top + r.height() / 2;
        c.rounded(Rect::new(r.left + 6, mid - 11, 22, 22), 5, theme.panel, Some(theme.border));
        c.dot(Point { x: r.left + 17, y: mid }, 6, theme.accent);
        c.text(Rect::new(r.left + 33, r.top, r.width() - 37, r.height()), theme.name, Font::Small, t.text, TEXT_LEFT);
        c.hits.push(Hit { area: r, action });
    }
    c.label(Rect::new(28, 229, 170, 20), "Размер интерфейса");
    for (i, choice) in SIZES.iter().enumerate() {
        c.control(Rect::new(28 + i as i32 * 104, 251, 98, 30), choice, Action::Size(i), app.cfg.size == i, true);
    }
    c.toggle(Rect::new(card.right - 235, 251, 221, 30), "Подписи на кнопках", Action::Labels, app.cfg.icon_labels);

    let col = (width - 50) / 2;
    let panel = Rect::new(16, 306, col, 216);
    c.rounded(panel, 10, t.panel, None);
    c.title(Rect::new(27, 313, col - 27, 27), "Предпросмотр и клавиши");
    let x = 27;
    let w = col - 22;
    for (y, value, label, command) in [
        (344, app.cfg.loop_preview, "Повторять отрезок", Action::Loop),
        (373, app.cfg.muted, "Выключить звук предпросмотра", Action::Mute),
        (491, app.cfg.shortcuts, "Горячие клавиши", Action::Shortcuts),
    ] {
        c.toggle(Rect::new(x, y, w, 27), label, command, value);
    }
    let step = w / 5;
    c.label(Rect::new(x, 402, w, 21), "Скорость предпросмотра");
    for (i, label) in RATE_LABELS.iter().enumerate() {
        c.control(Rect::new(x + i as i32 * step, 424, step - 4, 26), label, Action::Rate(i), app.cfg.rate == i, true);
    }
    let v = l.volume;
    c.rounded(Rect::new(v.left, v.top + 8, v.width(), 6), 3, t.track, None);
    let filled = v.width() * i32::from(app.cfg.volume) / 100;
    c.rounded(Rect::new(v.left, v.top + 8, filled, 6), 3, t.accent, None);
    c.dot(Point { x: v.left + filled, y: v.top + 11 }, 6, t.accent);
    c.text(Rect::new(v.right + 10, v.top, 54, v.height()), &format!("{}%", app.cfg.volume), Font::Small, t.text, TEXT_RIGHT);

    let second = Rect::new(panel.right + 18, panel.top, col, panel.height());
    c.rounded(second, 10, t.panel, None);
    let x = second.left + 11;
    c.title(Rect::new(x, 313, col - 27, 27), "Сохранение и запуск");
    for (y, value, label, action) in [
        (344, app.cfg.remember_folders, "Запоминать открытые папки", Action::Remember),
        (373, app.cfg.source_folder, "Сохранять рядом с исходником", Action::SourceFolder),
        (402, app.cfg.auto_export, "Сохранять сразу после добавления", Action::Auto),
        (431, app.cfg.start_maximized, "Разворачивать окно при запуске", Action::Maximize),
    ] {
        c.toggle(Rect::new(x, y, w, 27), label, action, value);
    }
    c.label(Rect::new(x, 462, w, 23), "Качество MP4");
    let button_width = w / 3;
    for (i, label) in Quality::LABELS.iter().enumerate() {
        c.control(Rect::new(x + i as i32 * button_width, 485, button_width - 4, 27),
            label, Action::Quality(i), app.cfg.quality == i, true);
    }

    c.label(Rect::new(17, bottom, width - 236, 28),
        if app.status.is_empty() { "Ctrl+O — добавить · Ctrl+S — сохранить · I / O — начало и конец · ← / → — по кадрам" }
        else { &app.status });
}

#[cfg(test)]
mod tests {
    use super::{Layout, MIN_HEIGHT, MIN_WIDTH};

    #[test]
    fn editor_reflows_and_keeps_controls_inside_client() {
        for (width, height, scale) in [(MIN_WIDTH, MIN_HEIGHT, 1.0), (819, 620, 1.25), (820, 565, 1.0),
            (1024, 768, 1.0), (1424, 749, 1.5), (1920, 1080, 2.0)] {
            let l = Layout::at(width, height, scale);
            for r in [l.queue, l.monitor, l.preview, l.timeline_panel, l.timeline, l.inspector,
                l.destination, l.fields[0], l.fields[1], l.fields[2], l.apply] {
                assert!(r.left >= 0 && r.top >= 0 && r.right <= width && r.bottom <= height);
                assert!(r.width() > 0 && r.height() > 0);
            }
            assert!(l.monitor.left > l.queue.right);
            assert!(l.timeline_panel.top > l.monitor.bottom);
            if l.compact { assert!(l.inspector.top > l.timeline_panel.bottom); }
            else { assert!(l.inspector.left > l.monitor.right); }
            assert!(l.destination.top >= l.fields[2].bottom);
            assert!(l.edits[..2].iter().all(|edit| edit.width() >= 95));
            assert_eq!(l.timeline_x(0.0), l.timeline.left);
            assert_eq!(l.timeline_x(1.0), l.timeline.right);
        }
    }
}

#[cfg(test)]
mod review {
    use super::*;
    use crate::{Entry, APP};
    use std::{ffi::c_void, path::PathBuf};
    #[link(name="gdi32")]
    extern "system" {
        fn CreateDIBSection(dc: Dc, info: *const u32, mode: u32, bits: *mut *mut c_void, section: Handle, offset: u32) -> Handle;
        fn GdiFlush() -> i32;
        fn SetViewportOrgEx(dc: Dc, x: i32, y: i32, previous: *mut Point) -> i32;
    }

    // Render the actual GDI workspace and its native edit fields without
    // opening a visible window, using only explicitly provided test clips.
    #[test]
    #[ignore = "requires STUDIO_REVIEW with private vertical.mp4 and horizontal.mp4"]
    fn review_real_media() {
        let dir = PathBuf::from(std::env::var_os("STUDIO_REVIEW").unwrap());
        assert!(crate::settings::shared_theme_path().is_some());
        unsafe {
            let (instance, class) = setup_class(crate::window).unwrap();
            let hwnd = CreateWindowExW(0,class.as_ptr(),wide("Кадр").as_ptr(),0x80000000,
                0,0,840,550,null_mut(),null_mut(),instance,null_mut());
            assert!(!hwnd.is_null());
            let mut app = App::new(hwnd);
            let tools = app.tools.clone().unwrap();
            let mut posters=Vec::new();
            for name in ["vertical.mp4","horizontal.mp4"] {
                let clip=tools.inspect(dir.join(name)).unwrap();
                posters.push(tools.poster(&clip,1.0).unwrap());
                let thumbnail=tools.thumbnail(&clip,1.0);
                assert!(thumbnail.is_some());
                app.clip_list.push(Entry { end:clip.duration, start:0., position:1.,
                    name:"Проект — длинное название для проверки имени файла".into(),
                    thumbnail, strip:Some(tools.strip(&clip)), result:ResultState::Ready,clip });
            }
            for entry in &app.clip_list {
                let strip = entry.strip.as_ref().unwrap();
                println!("{} frames", strip.len());
                assert!(strip.iter().all(|frame| !frame.is_empty()));
            }
            APP.with(|slot| *slot.borrow_mut()=Some(app));
            for (name,idx,w,h,theme) in [("small",0,840,550,"neutral_dark"),("large",0,1316,795,"brown_light"),
                                             ("narrow",0,610,565,"blue_dark"),("land",1,995,680,"neutral_dark"),("settings",0,840,550,"brown_light")] {
                MoveWindow(hwnd,0,0,w,h,0);
                let mut bits=null_mut();
                let header=[40,w as u32,(-h) as u32,0x200001,0,0,0,0,0,0,0];
                let dc=CreateCompatibleDC(null_mut());
                let image=CreateDIBSection(dc,header.as_ptr(),0,&mut bits,null_mut(),0);
                assert!(!bits.is_null());
                let old=SelectObject(dc,image);
                let (edits,fields,ink)=APP.with(|slot| {
                    let mut a=slot.borrow_mut();
                    let a=a.as_mut().unwrap();
                    a.cfg.theme=a.themes.iter().position(|t|t.id==theme).unwrap();
                    a.show_settings=name=="settings";
                    a.cfg.source_folder=true;
                    a.selected=Some(idx);
                    a.pixels=Some(posters[idx].clone());
                    a.refresh_theme();
                    a.arrange();
                    a.update_edits();
                    draw(a,dc);
                    (a.edits,a.layout.edits.map(|r|a.layout.pixels(r)),a.palette().text)
                });
                if name!="settings" {
                    for (i,(edit,r)) in edits.into_iter().zip(fields).enumerate() {
                        let mut box_rect=Rect::default();
                        GetClientRect(edit,&mut box_rect);
                        SetViewportOrgEx(dc,r.left,r.top+(r.height()-box_rect.height())/2,null_mut());
                        // Hidden child EDIT windows suppress WM_PRINT. Check their
                        // real value and geometry and draw with their own font.
                        let font = SendMessageW(edit,0x31,0,0) as Handle;
                        let prev = SelectObject(dc,font);
                        let mut text = wide(&get_text(edit));
                        let len = text.len() as i32 - 1;
                        assert!(len > 0);
                        let mut metrics = Point::default();
                        GetTextExtentPoint32W(dc,text.as_ptr(),len,&mut metrics);
                        if i < 2 { assert!(metrics.x <= box_rect.width()-10); }
                        SetBkMode(dc,1);
                        SetTextColor(dc,ink);
                        box_rect.left += 5;
                        box_rect.right -= 5;
                        DrawTextW(dc,text.as_mut_ptr(),len,&mut box_rect,0x0824);
                        SelectObject(dc,prev);
                    }
                }
                GdiFlush();
                let pixels=std::slice::from_raw_parts(bits.cast::<u8>(),(w*h*4) as usize);
                std::fs::write(dir.join(format!("kadr-{name}-{w}-{h}.raw")),pixels).unwrap();
                SelectObject(dc,old);
                DeleteObject(image);
                DeleteDC(dc);
            }
            APP.with(|slot|slot.borrow_mut().take());
            DestroyWindow(hwnd);
        }
    }
}
