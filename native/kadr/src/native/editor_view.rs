use super::*;

#[derive(Clone, Copy)]
enum Icon {
    Add, Export, Film, Play, Pause, Prev, Next, Volume, Muted,
    Folder, Open, Reset, Layers, Close, Stop, In, Out, Gear, Check,
}

#[derive(Clone, Copy)]
enum Button { Plain, Raised, Primary, Stop }

fn mix(a: Color, b: Color, towards_b: u32) -> Color {
    [0, 8, 16].into_iter().fold(0, |rgb, shift| {
        let channel = |c: Color| (c >> shift) & 255;
        rgb | (((channel(a) * (100 - towards_b) + channel(b) * towards_b) / 100) << shift)
    })
}

unsafe fn icon(c: &Canvas, cx: i32, cy: i32, size: i32, glyph: Icon, ink: Color) {
    let paths: &[&[(i32, i32)]] = match glyph {
        Icon::Add => &[&[(5, 12), (19, 12)], &[(12, 5), (12, 19)]],
        Icon::Export => &[&[(12, 3), (12, 15)], &[(7, 10), (12, 15), (17, 10)], &[(4, 15), (4, 20), (5, 21), (19, 21), (20, 20), (20, 15)]],
        Icon::Film => &[&[(5, 4), (19, 4), (21, 6), (21, 18), (19, 20), (5, 20), (3, 18), (3, 6), (5, 4)], &[(7, 4), (7, 20)], &[(17, 4), (17, 20)], &[(3, 9), (7, 9)], &[(3, 15), (7, 15)], &[(17, 9), (21, 9)], &[(17, 15), (21, 15)]],
        Icon::Play => &[&[(8, 4), (20, 12), (8, 20)]],
        Icon::Pause => &[&[(8, 5), (8, 19)], &[(16, 5), (16, 19)]],
        Icon::Prev => &[&[(5, 5), (5, 19)], &[(18, 6), (9, 12), (18, 18), (18, 6)]],
        Icon::Next => &[&[(19, 5), (19, 19)], &[(6, 6), (15, 12), (6, 18), (6, 6)]],
        Icon::Volume => &[&[(3, 9), (7, 9), (12, 5), (12, 19), (7, 15), (3, 15), (3, 9)], &[(16, 9), (18, 12), (16, 15)], &[(19, 6), (21, 9), (22, 12), (21, 15), (19, 18)]],
        Icon::Muted => &[&[(3, 9), (7, 9), (12, 5), (12, 19), (7, 15), (3, 15), (3, 9)], &[(16, 9), (21, 15)], &[(21, 9), (16, 15)]],
        Icon::Folder => &[&[(3, 6), (5, 4), (9, 4), (11, 7), (20, 7), (21, 8), (21, 18), (19, 20), (5, 20), (3, 18), (3, 6)]],
        Icon::Open => &[&[(14, 4), (20, 4), (20, 10)], &[(12, 12), (20, 4)], &[(11, 5), (5, 5), (4, 6), (4, 19), (5, 20), (18, 20), (19, 19), (19, 13)]],
        Icon::Reset => &[&[(4, 11), (5, 8), (8, 5), (12, 4), (17, 5), (20, 9), (20, 14), (17, 18), (13, 20), (8, 19), (6, 17)], &[(4, 5), (4, 11), (10, 11)]],
        Icon::Layers => &[&[(12, 3), (21, 8), (12, 13), (3, 8), (12, 3)], &[(3, 12), (12, 17), (21, 12)], &[(3, 16), (12, 21), (21, 16)]],
        Icon::Close => &[&[(6, 6), (18, 18)], &[(6, 18), (18, 6)]],
        Icon::Stop => &[&[(6, 6), (18, 6), (18, 18), (6, 18), (6, 6)]],
        Icon::In => &[&[(8, 5), (5, 5), (5, 19), (8, 19)], &[(20, 12), (12, 12), (16, 8)], &[(12, 12), (16, 16)]],
        Icon::Out => &[&[(16, 5), (19, 5), (19, 19), (16, 19)], &[(4, 12), (12, 12), (8, 8)], &[(12, 12), (8, 16)]],
        Icon::Gear => &[&[(10, 3), (14, 3), (15, 6), (18, 7), (21, 9), (20, 12), (21, 15), (18, 17), (15, 18), (14, 21), (10, 21), (9, 18), (6, 17), (3, 15), (4, 12), (3, 9), (6, 7), (9, 6), (10, 3)], &[(12, 9), (15, 12), (12, 15), (9, 12), (12, 9)]],
        Icon::Check => &[&[(5, 12), (10, 17), (19, 7)]],
    };
    let scale = c.lay.scale * size as f64 / 24.0;
    let center = c.lay.pixels(Rect::new(cx, cy, 0, 0));
    let point = |(x, y): (i32, i32)| Point {
        x: center.left + ((x - 12) as f64 * scale).round() as i32,
        y: center.top + ((y - 12) as f64 * scale).round() as i32,
    };
    let pen = CreatePen(0, (1.6 * scale).round().max(1.0) as i32, ink);
    let old_pen = SelectObject(c.dc, pen);
    for &path in paths {
        if matches!(glyph, Icon::Play) {
            let points = [point(path[0]), point(path[1]), point(path[2])];
            let brush = CreateSolidBrush(ink);
            let old_brush = SelectObject(c.dc, brush);
            Polygon(c.dc, points.as_ptr(), points.len() as i32);
            SelectObject(c.dc, old_brush);
            DeleteObject(brush);
        } else {
            let start = point(path[0]);
            MoveToEx(c.dc, start.x, start.y, null_mut());
            for &at in &path[1..] {
                let at = point(at);
                LineTo(c.dc, at.x, at.y);
            }
        }
    }
    SelectObject(c.dc, old_pen);
    DeleteObject(pen);
}

unsafe fn button(c: &mut Canvas, r: Rect, label: &str, glyph: Icon, action: Action, style: Button, enabled: bool) {
    let t = c.theme;
    let over = enabled && c.hover == Some(action);
    let focus = enabled && c.keyboard_focus == Some(action);
    let (surface, border, text) = match style {
        Button::Plain => (over.then_some(t.hover), focus.then_some(t.accent),
            if enabled { t.muted } else { mix(t.muted, t.panel, 38) }),
        Button::Raised => (Some(if over { t.hover } else if enabled { t.surface } else { mix(t.surface, t.panel, 62) }),
            focus.then_some(t.accent),
            if enabled { t.text } else { mix(t.muted, t.panel, 34) }),
        Button::Primary => (Some(if enabled { if over { mix(t.accent, t.text, 22) } else { t.accent } }
            else { mix(t.panel, t.accent, 12) }), Some(if enabled { t.accent } else { mix(t.border, t.accent, 13) }),
            if enabled { t.on_accent } else { mix(t.muted, t.accent, 12) }),
        Button::Stop => (Some(if over { color(81, 53, 45) } else { color(64, 43, 37) }),
            Some(color(92, 57, 48)), color(255, 229, 217)),
    };
    if let Some(surface) = surface.or_else(|| focus.then_some(t.panel)) {
        c.rounded(r, 7, surface, border);
    }
    if focus && matches!(style, Button::Primary) {
        c.border(Rect::new(r.left + 3, r.top + 3, r.width() - 6, r.height() - 6), 5, t.on_accent, false);
    }
    let size = if r.height() < 30 { 15 } else { 18 };
    let x = if label.is_empty() { r.left + r.width() / 2 } else {
        let label_wide = wide(label);
        let mut metrics = Point::default();
        let saved = SelectObject(c.dc, c.fonts[Font::Strong as usize]);
        GetTextExtentPoint32W(c.dc, label_wide.as_ptr(), label_wide.len() as i32 - 1, &mut metrics);
        SelectObject(c.dc, saved);
        let label_width = ((metrics.x as f64 / c.lay.scale).ceil() as i32 + 2).min(r.width() - size - 18);
        let start = r.left + (r.width() - label_width - size - 7) / 2;
        c.text(Rect::new(start + size + 7, r.top, (r.right - start - size - 12).max(1), r.height()),
            label, Font::Strong, text, TEXT_LEFT);
        start + size / 2
    };
    icon(c, x, r.top + r.height() / 2, size, glyph, text);
    if enabled { c.hits.push(Hit { area: r, action }); }
}

unsafe fn panel(c: &Canvas, bounds: Rect, head: i32, title: &str) {
    let t = c.theme;
    c.rounded(bounds, 10, t.panel, None);
    c.title(Rect::new(bounds.left + 15, bounds.top, bounds.width() - 30, head), title);
}

pub(super) unsafe fn settings_actions(c: &mut Canvas, bottom: i32) {
    let width = c.lay.width;
    let t = c.theme;
    icon(c, 27, 32, 20, Icon::Gear, t.accent);
    c.text(Rect::new(47, 8, 320, 48), "Настройки", Font::Heading, t.text, TEXT_LEFT);
    button(c, Rect::new(width - 135, 15, 119, 34), "Готово", Icon::Check,
        Action::Settings, Button::Primary, true);
    button(c, Rect::new(width - 210, bottom - 2, 194, 32), "Сбросить настройки", Icon::Reset,
        Action::Reset, Button::Raised, true);
}

pub(super) unsafe fn paint(c: &mut Canvas, app: &App) {
    let t = c.theme;
    let l = c.lay;
    let locked = app.job.is_some();
    let top_bg = t.bg;
    let y = l.top / 2;
    let pad = l.queue.left;
    icon(c, pad + 12, y, 20, Icon::Film, t.accent);
    c.text(Rect::new(pad + 32, y - 16, 202, 32), "Обрезка видео", Font::Heading, t.text, TEXT_LEFT);

    let export = Rect::new(l.width - pad - 170, y - 17, 170, 34);
    button(c, export, if locked { "Сохранение…" } else { "Сохранить видео" }, Icon::Export, Action::Export, Button::Primary,
        app.tools.is_some() && !app.clip_list.is_empty() && app.importing == 0 && !locked);
    let mut right = export.left - 11;
    if locked {
        let cancel = Rect::new(right - 130, y - 17, 130, 34);
        button(c, cancel, "Остановить", Icon::Stop, Action::Cancel, Button::Stop, true);
        right = cancel.left - 10;
    }
    if l.width >= 880 || !locked && l.width > 700 {
        let format = Rect::new(right - 134, y - 15, 134, 31);
        c.text(format, "1080p · 30 кадр/с", Font::Mono, t.muted, TEXT_CENTER);
        right = format.left - 8;
    }
    let labels = app.cfg.icon_labels && (!locked || l.width >= 790);
    let gear_width = if labels { 119 } else { 34 };
    button(c, Rect::new(right - gear_width, y - 16, gear_width, 33),
        if labels { "Настройки" } else { "" }, Icon::Gear, Action::Settings, Button::Raised, true);

    queue(c, app, locked);
    monitor(c, app);
    timeline(c, app);
    inspector(c, app, locked);
    footer(c, app, top_bg);
    if app.file_hover {
        let r = Rect::new(8, 8, l.width - 16, l.height - 16);
        c.tint(r, mix(t.bg, t.accent, 6), 239);
        c.border(r, 10, t.accent, true);
        c.border(Rect::new(r.left + 1, r.top + 1, r.width() - 2, r.height() - 2), 9, t.accent, true);
        let y = l.height / 2;
        icon(c, l.width / 2, y - 20, 45, Icon::Film, t.accent);
        c.text(Rect::new(24, y + 10, l.width - 48, 37), "Отпустите видеофайлы", Font::Heading, t.accent, TEXT_CENTER);
    }
}

unsafe fn queue(c: &mut Canvas, app: &App, locked: bool) {
    let t = c.theme;
    let l = c.lay;
    let q = l.queue;
    let head = if l.dense { 34 } else { 40 };
    let add = app.can_import();
    panel(c, q, head, "Очередь");
    let count = Rect::new(q.left + 88, q.top + (head - 17) / 2,
        if app.clip_list.len() > 99 { 31 } else { 22 }, 17);
    c.rounded(count, 5, mix(t.surface, t.text, 7), None);
    c.text(count, &app.clip_list.len().to_string(), Font::Mono, t.muted, TEXT_CENTER);
    let d = l.drop_zone;
    button(c, d, if app.importing > 0 { "Читаю видео…" } else if d.width() < 166 { "Добавить" } else { "Добавить видео" },
        Icon::Add, Action::Add, Button::Raised, add);
    let first_y = d.bottom + 8;
    let capacity = l.queue_capacity();
    for (row, (i, entry)) in app.clip_list.iter().enumerate().skip(app.queue_scroll).take(capacity).enumerate() {
        let y = first_y + row as i32 * 55;
        let row = Rect::new(q.left + 8, y, q.width() - 16, 51.min(q.bottom - y - 8));
        if row.height() < 40 { break; }
        let action = Action::Select(i);
        let selected = Some(i) == app.selected;
        let hot = c.hover == Some(action);
        let focus = c.keyboard_focus == Some(action);
        c.rounded(row, 7, if selected { t.selection } else if hot { t.hover } else { t.surface },
            focus.then_some(t.accent));
        if selected { c.rounded(Rect::new(row.left, y + 11, 3, 29), 1, t.accent, None); }
        let slot = if row.width() < 180 { 32 } else { 44 };
        let thumb = Rect::new(row.left + 7, y + 8, slot, 34);
        if let Some(image) = &entry.thumbnail {
            let w = (34.0 * entry.clip.width as f64 / entry.clip.height as f64).round().clamp(1.0, slot as f64) as i32;
            c.thumbnail(Rect::new(thumb.left + (slot - w) / 2, thumb.top, w, 34), image, &entry.clip);
        } else {
            c.rounded(thumb, 4, t.track, None);
            icon(c, thumb.left + slot / 2, thumb.top + 17, 15, Icon::Film, t.muted);
        }
        c.text(Rect::new(thumb.right + 8, y + 6, row.width() - slot - 44, 19), &entry.clip.filename(), Font::Strong, t.text, TEXT_LEFT);
        let (meta, ink) = match &entry.result {
            ResultState::Ready => (short_time(entry.clip.duration), t.muted),
            ResultState::Queued => ("В очереди".into(), t.muted),
            ResultState::Saving(pct) => (format!("Сохраняю… {pct}%"), t.accent),
            ResultState::Saved(name) => (format!("Сохранено · {name}"), t.accent),
            ResultState::Error(error) => (format!("Ошибка · {error}"), color(255, 173, 155)),
            ResultState::Cancelled => ("Остановлено".into(), t.muted),
        };
        c.text(Rect::new(thumb.right + 8, y + 26, row.width() - slot - 44, 17), &meta, Font::Small, ink, TEXT_LEFT);
        c.hits.push(Hit { area: row, action });
        button(c, Rect::new(row.right - 29, y + 11, 26, 28), "", Icon::Close, Action::RemoveClip(i), Button::Plain, !locked);
    }
    if app.clip_list.len() > capacity && q.bottom > first_y + 16 {
        let rail = Rect::new(q.right - 5, first_y + 1, 2, q.bottom - first_y - 9);
        let thumb = (rail.height() * capacity as i32 / app.clip_list.len() as i32).max(9);
        let y = app.queue_scroll as i32 * (rail.height() - thumb) / (app.clip_list.len() - capacity) as i32;
        c.fill(Rect::new(rail.left, rail.top + y, rail.width(), thumb), t.track);
    }
}

fn short_time(seconds: f64) -> String {
    let seconds = seconds.round().max(0.0) as u64;
    if seconds >= 3600 { format!("{:02}:{:02}:{:02}", seconds / 3600, seconds / 60 % 60, seconds % 60) }
    else { format!("{:02}:{:02}", seconds / 60, seconds % 60) }
}

unsafe fn monitor(c: &mut Canvas, app: &App) {
    let t = c.theme;
    let l = c.lay;
    let head = if l.dense { 34 } else { 40 };
    panel(c, l.monitor, head, "Предпросмотр");
    let b = l.preview;
    let item = app.entry();
    if let Some(entry) = item {
        let fps = format!("{:.2}", entry.clip.fps);
        let meta = format!("{} × {} · {} кадр/с", entry.clip.width, entry.clip.height,
            fps.trim_end_matches('0').trim_end_matches('.'));
        c.text(Rect::new(l.monitor.left + 122, l.monitor.top, l.monitor.width() - 137, head),
            &meta, Font::Mono, t.muted, TEXT_RIGHT);
    }
    let mid = b.left + b.width() / 2;
    if let (Some(pixels), Some(entry)) = (&app.pixels, item) {
        let (sw, sh) = media::preview_size(&entry.clip);
        let factor = (b.width() as f64 / sw as f64).min(b.height() as f64 / sh as f64);
        let w = (factor * sw as f64).round() as i32;
        let h = (factor * sh as f64).round() as i32;
        if w > 0 && h > 0 {
            let r = Rect::new(b.left + (b.width() - w) / 2, b.top + (b.height() - h) / 2, w, h);
            bitmap(c.dc, l.pixels(r), pixels, sw, sh);
        }
    } else if item.is_some() {
        let message = if app.poster_deadline.is_some() || app.poster_inflight || app.video.is_some() {
            "Загружаю предпросмотр…"
        } else { "Кадр недоступен" };
        c.text(b, message, Font::Regular, t.muted, TEXT_CENTER);
    } else {
        let grid = mix(t.bg, t.track, 34);
        let visible = l.pixels(b);
        let step = (19.0 * l.scale).round().max(1.0) as usize;
        for y in (visible.top + 5..visible.bottom - 4).step_by(step) {
            for x in (visible.left + 5..visible.right - 4).step_by(step) {
                SetPixelV(c.dc, x, y, grid);
            }
        }
        let y = b.top + b.height() / 2;
        if b.height() >= 146 {
            let frame = Rect::new(mid - 52, y - 67, 105, 73);
            let ink = mix(t.bg, t.accent, 47);
            c.fill(frame, mix(t.bg, t.accent, 4));
            let corners = [(frame.left, frame.top, 16, 16), (frame.right, frame.top, -16, 16),
                (frame.left, frame.bottom, 16, -16), (frame.right, frame.bottom, -16, -16)];
            for (x, y, dx, dy) in corners {
                c.line(x, y, x + dx, y, 1, ink);
                c.line(x, y, x, y + dy, 1, ink);
            }
            icon(c, mid, y - 31, 29, Icon::Film, mix(t.accent, t.muted, 18));
        }
        let text_y = if b.height() >= 146 { y + 25 } else { y - 20 };
        c.text(Rect::new(b.left + 10, text_y, b.width() - 20, 24), "Здесь будет видео", Font::Heading, t.text, TEXT_CENTER);
        c.text(Rect::new(b.left + 8, text_y + 23, b.width() - 16, 17), "Добавьте ролики, чтобы начать обрезку.",
            Font::Small, t.muted, TEXT_CENTER);
    }

    let area = l.transport;
    let center = area.left + area.width() / 2;
    let y = area.top + area.height() / 2;
    let position = item.map_or(0.0, |entry| entry.position);
    let duration = item.map_or(0.0, |entry| entry.clip.duration);
    c.text(Rect::new(area.left + 12, area.top, (area.width() / 2 - 72).max(1), area.height()),
        &media::time_label(position), Font::Mono, mix(t.accent, t.muted, 14), TEXT_LEFT);
    c.text(Rect::new(center + 57, area.top, (area.right - center - 99).max(1), area.height()),
        &media::time_label(duration), Font::Mono, t.muted, TEXT_RIGHT);
    button(c, Rect::new(center - 57, y - 16, 31, 33), "", Icon::Prev, Action::Step(-1), Button::Plain, item.is_some());
    button(c, Rect::new(center - 18, y - 18, 36, 36), "", if app.video.is_some() { Icon::Pause } else { Icon::Play },
        Action::Play, Button::Primary, item.is_some());
    button(c, Rect::new(center + 25, y - 16, 31, 33), "", Icon::Next, Action::Step(1), Button::Plain, item.is_some());
    button(c, Rect::new(area.right - 40, y - 16, 31, 33), "", if app.cfg.muted { Icon::Muted } else { Icon::Volume },
        Action::Mute, Button::Plain, item.is_some());
}

unsafe fn timeline(c: &mut Canvas, app: &App) {
    let t = c.theme;
    let l = c.lay;
    let full = l.timeline_panel;
    let r = l.timeline;
    let head = if l.dense { 28 } else { 32 };
    panel(c, full, head, "Таймлайн");
    let item = app.entry();
    let duration = item.map_or(20.0, |entry| entry.clip.duration);
    if let Some(entry) = item {
        c.text(Rect::new(full.left + 103, full.top, full.width() - 118, head),
            &entry.clip.filename(), Font::Small, t.muted, TEXT_RIGHT);
    }
    for i in 0..=20 {
        let x = r.left + r.width() * i / 20;
        c.line(x, r.top - 9, x, r.top - 5, 1, t.track);
        if i % 5 == 0 {
            let label = Rect::new(if i == 0 { x } else if i == 20 { x - 52 } else { x - 26 },
                r.top - if l.dense { 24 } else { 27 }, 52, 15);
            c.text(label, &short_time(duration * i as f64 / 20.0), Font::Mono, t.muted,
                if i == 0 { TEXT_LEFT } else if i == 20 { TEXT_RIGHT } else { TEXT_CENTER });
        }
    }
    icon(c, full.left + 22, r.top + r.height() / 2, 15, Icon::Film, t.muted);
    c.rounded(r, 5, if item.is_some() { t.selection } else { t.well() }, None);
    if let Some(entry) = item {
        let x = |p| l.timeline_x(p / duration);
        let start = x(entry.start);
        let end = x(entry.end);
        let pos = x(entry.position);
        if let Some(frames) = &entry.strip {
            let count = frames.len().min((r.width() / 16).max(1) as usize);
            for i in 0..count {
                let left = r.left + 1 + (r.width() - 2) * i as i32 / count as i32;
                let right = r.left + 1 + (r.width() - 2) * (i + 1) as i32 / count as i32;
                let frame = &frames[(2 * i + 1) * frames.len() / (2 * count)];
                if !frame.is_empty() {
                    let tile = Rect::new(left, r.top + 2, right - left - 1, r.height() - 4);
                    c.thumbnail(tile, frame, &entry.clip);
                }
            }
        }
        c.tint(Rect::new(r.left + 1, r.top + 1, start - r.left - 1, r.height() - 2), t.well(), 175);
        c.tint(Rect::new(end, r.top + 1, r.right - end - 1, r.height() - 2), t.well(), 175);
        c.tint(Rect::new(start, r.top + 2, end - start, r.height() - 4), t.accent, 25);
        c.fill(Rect::new(start, r.top, (end - start).max(1), 2), t.accent);
        c.fill(Rect::new(start, r.bottom - 2, (end - start).max(1), 2), t.accent);
        for handle in [start.min(r.right - 12), (end - 12).max(r.left)] {
            c.rounded(Rect::new(handle, r.top, 12, r.height()), 3, t.accent, None);
            let y = r.top + r.height() / 2;
            for x in [handle + 4, handle + 7] { c.line(x, y - 5, x, y + 6, 1, t.on_accent); }
        }
        let marker = t.text;
        c.line(pos, r.top - 6, pos, r.bottom + 3, 1, marker);
        c.fill(Rect::new(pos - 4, r.top - 6, 9, 4), marker);
    } else {
        c.border(r, 5, mix(t.track, t.muted, 9), true);
    }
    let hint = match app.drag {
        Some(crate::Drag::Start(_)) => item.map(|entry| format!("Начало · {}", media::time_label(entry.start))),
        Some(crate::Drag::End(_)) => item.map(|entry| format!("Конец · {}", media::time_label(entry.end))),
        _ => None,
    };
    c.text(Rect::new(r.left, r.bottom + if l.dense { 2 } else { 5 }, r.width(), 19),
        hint.as_deref().unwrap_or("Выберите фрагмент, двигая границы"), Font::Small,
        if hint.is_some() { t.accent } else { t.muted }, TEXT_LEFT);
}

unsafe fn inspector(c: &mut Canvas, app: &App, locked: bool) {
    let t = c.theme;
    let l = c.lay;
    let r = l.inspector;
    let head = if l.dense { 34 } else { 40 };
    let item = app.entry();
    panel(c, r, head, "Обрезка");
    button(c, Rect::new(r.right - 46, r.top + (head - 32) / 2, 32, 32), "", Icon::Reset,
        Action::ResetCut, Button::Plain, item.is_some() && !locked);
    let focused = GetFocus();
    for (i, label) in ["Начало", "Конец", "Имя выходного файла"].into_iter().enumerate() {
        let box_rect = l.fields[i];
        c.text(Rect::new(box_rect.left, box_rect.top - 22, box_rect.width(), 18), label, Font::Strong, t.text, TEXT_LEFT);
        c.rounded(box_rect, 6, t.well(), (focused == app.edits[i]).then_some(t.accent));
        if item.is_none() {
            c.text(Rect::new(box_rect.left + 8, box_rect.top, box_rect.width() - 31, box_rect.height()),
                if i < 2 { "00:00:00.000" } else { "Имя видео" },
                if i < 2 { Font::Mono } else { Font::Small }, mix(t.muted, t.panel, 35), TEXT_LEFT);
        }
        if i < 2 {
            button(c, Rect::new(box_rect.right - 27, box_rect.top + (box_rect.height() - 25) / 2, 24, 25), "",
                if i == 0 { Icon::In } else { Icon::Out }, if i == 0 { Action::SetStart } else { Action::SetEnd },
                Button::Plain, item.is_some() && !locked);
        } else {
            c.text(Rect::new(box_rect.right - 38, box_rect.top, 30, box_rect.height()), ".mp4", Font::Mono, t.muted, TEXT_RIGHT);
        }
    }
    let length = item.and_then(|entry| {
        let start = media::parse_time(&get_text(app.edits[0]))?;
        let end = media::parse_time(&get_text(app.edits[1]))?;
        media::valid_range(start, end, entry.clip.duration).then(|| media::time_label(end - start))
    });
    c.label(l.length, "Длина фрагмента");
    c.text(l.length, length.as_deref().unwrap_or("—"), Font::Mono, t.accent, TEXT_RIGHT);
    button(c, l.apply, "Применить ко всем", Icon::Layers, Action::ApplyAll, Button::Raised, app.clip_list.len() > 1 && !locked);
    let d = l.destination;
    let x = d.left + if l.compact { 8 } else { 13 };
    let top = if l.compact { d.top + 2 } else { d.bottom - 96 };
    c.text(Rect::new(x, top, d.right - x - 10, 21), "Папка сохранения", Font::Strong, t.text, TEXT_LEFT);
    let folder = if app.cfg.source_folder { "Рядом с исходными видео".into() } else { app.cfg.output.to_string_lossy() };
    c.text(Rect::new(x, top + 21, d.right - x - 13, 19), &folder, Font::Mono, t.muted, TEXT_LEFT);
    let h = if l.compact { 29 } else { 34 };
    let y = if l.compact { d.bottom - h - 3 } else { d.bottom - h - 13 };
    button(c, Rect::new(x, y, d.right - x - h - 21, h), "Выбрать папку", Icon::Folder, Action::Folder, Button::Raised, !locked);
    button(c, Rect::new(d.right - h - 13, y, h, h), "", Icon::Open, Action::OpenResult, Button::Raised,
        app.last_results.is_some() || app.cfg.output.is_dir() || app.cfg.source_folder && item.is_some());
}

unsafe fn footer(c: &mut Canvas, app: &App, background: Color) {
    let t = c.theme;
    let l = c.lay;
    let y = l.height - l.footer;
    let status = if !app.status.is_empty() { app.status.clone() }
        else if app.clip_list.is_empty() { "Добавьте видео, чтобы начать".into() }
        else { format!("В очереди: {}", app.clip_list.len()) };
    let dot = if app.status_error { color(246, 154, 131) } else if !app.clip_list.is_empty() { mix(t.accent, t.muted, 28) } else { t.muted };
    c.fill(Rect::new(0, y, l.width, l.footer), background);
    c.dot(Point { x: 24, y: y + l.footer / 2 }, 4, dot);
    c.label(Rect::new(36, y, l.width - if app.job.is_some() { 279 } else { 148 }, l.footer), &status);
    c.text(Rect::new(l.width - 111, y, 91, l.footer), "MP4 · H.264", Font::Mono, t.muted, TEXT_RIGHT);
    if app.job.is_some() {
        let pct = app.clip_list.iter().map(|entry| match entry.result {
            ResultState::Saving(pct) => pct as usize,
            ResultState::Saved(_) | ResultState::Error(_) => 100,
            _ => 0,
        }).sum::<usize>() / app.clip_list.len().max(1);
        let r = Rect::new(l.width - 230, y + l.footer / 2 - 2, 70, 5);
        c.rounded(r, 2, t.track, None);
        c.rounded(Rect::new(r.left, r.top, r.width() * pct as i32 / 100, r.height()), 2, t.accent, None);
        c.text(Rect::new(r.right + 5, y, 35, l.footer), &format!("{pct}%"), Font::Mono, t.muted, TEXT_LEFT);
    }
    if app.toast_until.is_some() && app.status_error && !app.status.is_empty() {
        let width = (l.monitor.width() - 16).min(430);
        let r = Rect::new(l.monitor.left + (l.monitor.width() - width) / 2, l.preview.bottom - 49, width, 43);
        c.rounded(r, 9, if app.status_error { color(51, 38, 36) } else { t.selection },
            Some(if app.status_error { color(107, 69, 59) } else { mix(t.track, t.accent, 23) }));
        icon(c, r.left + 20, r.top + 21, 17, if app.status_error { Icon::Stop } else { Icon::Check },
            if app.status_error { color(255, 173, 155) } else { t.accent });
        c.text(Rect::new(r.left + 38, r.top, r.width() - 78, r.height()), &status, Font::Small, t.text, TEXT_LEFT);
        button(c, Rect::new(r.right - 35, r.top + 6, 29, 31), "", Icon::Close, Action::Dismiss, Button::Plain, true);
    }
}
