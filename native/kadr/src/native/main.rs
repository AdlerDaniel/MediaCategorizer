#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod media;
mod drop_target;
mod settings;
mod ui;
mod win;
#[path = "../../../workspace_theme.rs"]
mod workspace_theme;

use std::cell::RefCell;
use std::ffi::c_void;
use std::path::PathBuf;
use std::ptr::null_mut;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc};
use std::thread;
use std::time::{Duration, Instant};

use media::{Clip, Cut, Frame, Playback, Quality, Tools};
use settings::{Palette, Settings, RATES};
use ui::{Action, Hit, Layout};
use win::*;

thread_local! { static APP: RefCell<Option<App>> = const { RefCell::new(None) }; }

struct Entry {
    clip: Clip,
    start: f64,
    end: f64,
    name: String,
    position: f64,
    result: ResultState,
    thumbnail: Option<Vec<u8>>,
    strip: Option<Vec<Vec<u8>>>,
}

enum ResultState { Ready, Queued, Saving(u8), Saved(String), Error(String), Cancelled }

enum Event {
    Import(Result<(Clip, Option<Vec<u8>>), String>),
    ImportDone(bool),
    Poster(u64, Result<Vec<u8>, String>),
    Strip(PathBuf, Vec<Vec<u8>>),
    Saving(usize, u8),
    Saved(usize, Result<PathBuf, String>, bool),
    ExportDone,
}

enum Drag { Position, Start(f64), End(f64), Volume }

struct App {
    hwnd: Hwnd,
    edits: [Hwnd; 3],
    tools: Option<Tools>,
    themes: Vec<Palette>,
    cfg: Settings,
    clip_list: Vec<Entry>,
    selected: Option<usize>,
    queue_scroll: usize,
    show_settings: bool,
    file_hover: bool,
    layout: Layout,
    hits: Vec<Hit>,
    hover: Option<Action>,
    keyboard_focus: Option<Action>,
    drag: Option<Drag>,
    theme_brush: Handle,
    edit_fonts: [Handle; 2],
    status: String,
    status_error: bool,
    toast_until: Option<Instant>,
    importing: usize,
    import_errors: Vec<String>,
    job: Option<Arc<AtomicBool>>,
    last_results: Option<PathBuf>,
    close_after_export: bool,
    send: mpsc::Sender<Event>,
    events: mpsc::Receiver<Event>,
    video: Option<(Arc<AtomicBool>, mpsc::Receiver<Frame>)>,
    pixels: Option<Vec<u8>>,
    poster_deadline: Option<Instant>,
    poster_generation: u64,
    poster_inflight: bool,
    strip_inflight: bool,
}

impl App {
    unsafe fn new(hwnd: Hwnd) -> Self {
        let themes = settings::palettes();
        let mut cfg = Settings::load(&themes);
        if let Some(theme) = settings::shared_theme_index(&themes) {
            cfg.theme = theme;
        }
        let tools = Tools::locate();
        let status = if tools.is_some() { "" } else {
            "FFmpeg не найден. Поместите ffmpeg.exe и ffprobe.exe рядом с Kadr.exe."
        }.into();
        let (send, events) = mpsc::channel();
        let edits = [edit(hwnd, 1), edit(hwnd, 2), edit(hwnd, 3)];
        let mut app = Self {
            hwnd, edits, tools, themes, cfg, clip_list: Vec::new(), selected: None, queue_scroll: 0,
            show_settings: false, file_hover: false, layout: Layout::new(hwnd), hits: Vec::new(), hover: None,
            keyboard_focus: None, drag: None, theme_brush: null_mut(), edit_fonts: [null_mut(); 2],
            status, status_error: false, toast_until: None, importing: 0, import_errors: Vec::new(), job: None,
            last_results: None, close_after_export: false, send, events, video: None, pixels: None,
            poster_deadline: None, poster_generation: 0, poster_inflight: false, strip_inflight: false,
        };
        app.refresh_theme();
        app.arrange();
        app
    }

    fn palette(&self) -> &Palette { &self.themes[self.cfg.theme] }
    fn entry(&self) -> Option<&Entry> { self.selected.and_then(|i| self.clip_list.get(i)) }
    fn can_import(&self) -> bool {
        !self.show_settings && self.tools.is_some() && self.importing == 0 && self.job.is_none()
    }

    fn note(&mut self, text: impl Into<String>, error: bool) {
        self.status = text.into();
        self.status_error = error;
        self.toast_until = error.then(|| Instant::now() + Duration::from_secs(6));
    }

    fn show_notification(&mut self) {
        self.toast_until = Some(Instant::now() + Duration::from_secs(4));
    }

    unsafe fn show_edits(&self) {
        let show = !self.show_settings && !self.file_hover && self.selected.is_some();
        for edit in self.edits { ShowWindow(edit, if show { 8 } else { 0 }); }
    }

    unsafe fn refresh_theme(&mut self) {
        if !self.theme_brush.is_null() { DeleteObject(self.theme_brush); }
        self.theme_brush = CreateSolidBrush(self.palette().well());
        title_style(self.hwnd, self.palette().dark);
    }

    unsafe fn update_shared_theme(&mut self) {
        if let Some(theme) = settings::shared_theme_index(&self.themes) {
            if theme != self.cfg.theme {
                self.cfg.theme = theme;
                self.refresh_theme();
                invalid(self.hwnd);
            }
        }
    }

    unsafe fn choose_theme(&mut self, index: usize) {
        if settings::shared_theme_path().is_some() {
            if let Err(error) = settings::save_shared_theme(self.themes[index].id) {
                self.note(format!("Не удалось сохранить общую тему. {error}"), true);
                return;
            }
        }
        self.cfg.theme = index;
        self.refresh_theme();
        if settings::shared_theme_path().is_none() {
            self.persist();
        }
    }

    unsafe fn arrange(&mut self) {
        self.layout = Layout::new(self.hwnd);
        let fonts = [
            ui::font(self.layout.scale, self.cfg.size, 11, 400, "Consolas"),
            ui::font(self.layout.scale, self.cfg.size, 13, 400, "Segoe UI"),
        ];
        for (i, (edit, bounds)) in self.edits.into_iter().zip(self.layout.edits.iter().copied()).enumerate() {
            let r = self.layout.pixels(bounds);
            let line = ((if i < 2 { 16.0 } else { 18.0 }) * self.layout.scale
                * [0.90, 1.0, 1.18][self.cfg.size]).round() as i32;
            MoveWindow(edit, r.left, r.top + (r.height() - line).max(0) / 2, r.width(), line.min(r.height()), 1);
            SendMessageW(edit, 0x30, fonts[usize::from(i == 2)] as usize, 1);
        }
        for old in std::mem::replace(&mut self.edit_fonts, fonts) {
            if !old.is_null() { DeleteObject(old); }
        }
        self.show_edits();
        self.keep_selected_visible();
    }

    fn persist(&mut self) {
        if let Err(error) = self.cfg.save(self.palette()) {
            self.note(format!("Не удалось сохранить настройки. {error}"), true);
        }
    }

    unsafe fn update_edits(&self) {
        if let Some(item) = self.entry() {
            set_text(self.edits[0], &media::time_label(item.start));
            set_text(self.edits[1], &media::time_label(item.end));
            set_text(self.edits[2], &item.name);
        }
    }

    unsafe fn commit(&mut self) -> bool {
        let Some(i) = self.selected else { return true; };
        let item = &mut self.clip_list[i];
        let start = media::parse_time(&get_text(self.edits[0]));
        let end = media::parse_time(&get_text(self.edits[1])).map(|value| {
            if (value - item.clip.duration).abs() <= 0.0005 { item.clip.duration } else { value }
        });
        let Some((start, end)) = start.zip(end).filter(|&(start, end)| media::valid_range(start, end, item.clip.duration)) else {
            self.note("Укажите начало и конец в пределах длительности видео.", true);
            invalid(self.hwnd);
            return false;
        };
        match media::name(&get_text(self.edits[2])) {
            Ok(name) => { item.name = name; item.start = start; item.end = end; true }
            Err(error) => { self.note(error, true); invalid(self.hwnd); false }
        }
    }

    fn keep_selected_visible(&mut self) {
        let cap = self.layout.queue_capacity();
        let Some(i) = self.selected else { self.queue_scroll = 0; return; };
        if i < self.queue_scroll { self.queue_scroll = i; }
        if i >= self.queue_scroll + cap { self.queue_scroll = i + 1 - cap; }
        self.queue_scroll = self.queue_scroll.min(self.clip_list.len().saturating_sub(cap));
    }

    unsafe fn select(&mut self, index: usize) {
        if index >= self.clip_list.len() { return; }
        self.stop_video();
        self.selected = Some(index);
        self.pixels = None;
        self.update_edits();
        self.arrange();
        self.queue_poster();
    }

    unsafe fn open(&mut self) {
        if self.job.is_some() || self.importing > 0 { return; }
        let folder = self.cfg.last_input.is_dir().then_some(self.cfg.last_input.as_path());
        let paths = file_dialog(self.hwnd, folder, &media::video_filter());
        self.import(paths);
    }

    fn import(&mut self, paths: Vec<PathBuf>) {
        if paths.is_empty() || self.importing > 0 || self.job.is_some() { return; }
        let Some(tools) = self.tools.clone() else {
            self.note("Для добавления видео нужны ffmpeg.exe и ffprobe.exe.", true);
            return;
        };
        if let Some(folder) = paths[0].parent() {
            self.cfg.last_input = folder.to_owned();
            self.persist();
        }
        self.importing = paths.len();
        self.import_errors.clear();
        self.note("Читаю видео…", false);
        let auto = self.cfg.auto_export;
        let send = self.send.clone();
        thread::spawn(move || {
            for path in paths {
                let label = path.file_name().unwrap_or_default().to_string_lossy().into_owned();
                let event = Event::Import(tools.inspect(path).map(|clip| {
                    let thumbnail = tools.thumbnail(&clip, clip.duration * 0.08);
                    (clip, thumbnail)
                }).map_err(|error| format!("{label}: {error}")));
                if send.send(event).is_err() { return; }
            }
            let _ = send.send(Event::ImportDone(auto));
        });
    }

    fn queue_poster(&mut self) {
        self.poster_generation = self.poster_generation.wrapping_add(1);
        self.poster_deadline = Some(Instant::now() + Duration::from_millis(75));
    }

    fn stop_video(&mut self) {
        if let Some((stop, _)) = self.video.take() { stop.store(true, Ordering::Relaxed); }
    }

    fn seek(&mut self, seconds: f64) {
        self.stop_video();
        if let Some(i) = self.selected {
            let item = &mut self.clip_list[i];
            item.position = seconds.clamp(0.0, item.clip.duration);
            self.queue_poster();
        }
    }

    fn play(&mut self) {
        if self.video.is_some() {
            self.stop_video();
            return;
        }
        let Some(item) = self.entry() else { return; };
        let Some(tools) = self.tools.clone() else { return; };
        let end = if self.cfg.loop_preview { item.end.min(item.clip.duration) } else { item.clip.duration };
        let beginning = if self.cfg.loop_preview { item.start } else { 0.0 };
        let start = if item.position < beginning || item.position + 1.0 / 30.0 >= end { beginning } else { item.position };
        let clip = item.clip.clone();
        if end <= start { return; }
        let stop = Arc::new(AtomicBool::new(false));
        let request = Playback { start, end, stop: stop.clone(), rate: RATES[self.cfg.rate],
            volume: if self.cfg.muted { 0 } else { self.cfg.volume } };
        let (send, receive) = mpsc::sync_channel(2);
        self.poster_deadline = None;
        self.poster_generation = self.poster_generation.wrapping_add(1);
        self.video = Some((stop, receive));
        thread::spawn(move || tools.playback(&clip, request, send));
    }

    unsafe fn set_boundary(&mut self, start: bool, position: f64) {
        let Some(i) = self.selected else { return; };
        let item = &mut self.clip_list[i];
        if start {
            item.start = position.clamp(0.0, (item.end - 0.001).max(0.0));
            set_text(self.edits[0], &media::time_label(item.start));
        } else {
            item.end = position.clamp((item.start + 0.001).min(item.clip.duration), item.clip.duration);
            set_text(self.edits[1], &media::time_label(item.end));
        }
    }

    unsafe fn save_batch(&mut self, automatic: bool) {
        if self.job.is_some() || self.importing > 0 || self.clip_list.is_empty() || !self.commit() { return; }
        let Some(tools) = self.tools.clone() else { return; };
        let pending: Vec<_> = self.clip_list.iter().enumerate().filter(|(_, item)| {
            !automatic || matches!(item.result, ResultState::Ready)
        }).map(|(i, item)| (i, Cut {
            clip: item.clip.clone(), start: item.start, end: item.end, name: item.name.clone(),
            folder: if self.cfg.source_folder {
                item.clip.path.parent().unwrap_or(&self.cfg.output).to_owned()
            } else { self.cfg.output.clone() },
        })).collect();
        if pending.is_empty() { return; }
        for (i, _) in &pending { self.clip_list[*i].result = ResultState::Queued; }
        let stop = Arc::new(AtomicBool::new(false));
        self.job = Some(stop.clone());
        self.last_results = None;
        self.note("Сохраняю видео…", false);
        let quality = Quality::from_index(self.cfg.quality);
        let send = self.send.clone();
        thread::spawn(move || {
            for (i, cut) in pending {
                if stop.load(Ordering::Relaxed) { break; }
                let _ = send.send(Event::Saving(i, 0));
                let result = tools.export(&cut, quality, &stop, |n| { let _ = send.send(Event::Saving(i, n)); });
                let cancelled = stop.load(Ordering::Relaxed);
                if send.send(Event::Saved(i, result, cancelled)).is_err() { return; }
            }
            let _ = send.send(Event::ExportDone);
        });
    }

    unsafe fn open_result(&mut self) {
        let path = self.last_results.as_deref().or_else(|| {
            if self.cfg.source_folder { self.entry().and_then(|item| item.clip.path.parent()) }
            else { Some(self.cfg.output.as_path()) }
        });
        if let Some(path) = path {
            if !path.is_dir() || !open_folder(self.hwnd, path) { self.note("Папка результатов пока недоступна.", true); }
        }
    }

    unsafe fn action(&mut self, action: Action) {
        match action {
            Action::Add => self.open(),
            Action::Select(i) => { if self.commit() { self.select(i); } }
            Action::Remove => { if let Some(i) = self.selected { self.remove(i); } }
            Action::RemoveClip(i) => self.remove(i),
            Action::Folder => {
                if self.job.is_none() {
                    if let Some(folder) = folder_dialog(self.hwnd, &self.cfg.output) {
                        self.cfg.output = folder;
                        self.cfg.source_folder = false;
                        self.persist();
                    }
                }
            }
            Action::OpenResult => self.open_result(),
            Action::Export => self.save_batch(false),
            Action::Cancel => { if let Some(cancel) = &self.job { cancel.store(true, Ordering::Relaxed); } }
            Action::Play => { if self.video.is_some() || self.commit() { self.play(); } }
            Action::Step(sign) => {
                if let Some(entry) = self.entry() { self.seek(entry.position + sign as f64 / entry.clip.fps); }
            }
            Action::SetStart | Action::SetEnd => {
                if self.commit() { if let Some(entry) = self.entry() { self.set_boundary(action == Action::SetStart, entry.position); } }
            }
            Action::ResetCut => {
                if let Some(i) = self.selected.filter(|_| self.job.is_none()) {
                    self.clip_list[i].start = 0.0;
                    self.clip_list[i].end = self.clip_list[i].clip.duration;
                    set_text(self.edits[0], &media::time_label(0.0));
                    set_text(self.edits[1], &media::time_label(self.clip_list[i].end));
                }
            }
            Action::ApplyAll => {
                if self.commit() {
                    if let Some(item) = self.entry() {
                        let (start, end) = (item.start, item.end);
                        let mut skipped = 0;
                        for item in &mut self.clip_list {
                            let bounded_end = end.min(item.clip.duration);
                            if start < bounded_end { item.start = start; item.end = bounded_end; }
                            else { skipped += 1; }
                        }
                        self.update_edits();
                        if skipped == 0 { self.note("Границы применены ко всем видео.", false); }
                        else { self.note(format!("Пропущено коротких роликов: {skipped}."), false); }
                        self.show_notification();
                    }
                }
            }
            Action::Settings => {
                if self.show_settings || self.commit() {
                    self.show_settings = !self.show_settings;
                    if self.show_settings { self.stop_video(); }
                    self.keyboard_focus = None;
                    self.hover = None;
                    SetFocus(self.hwnd);
                    self.arrange();
                }
            }
            Action::Theme(i) => self.choose_theme(i),
            Action::Mode(dark) => {
                let id = self.palette().id.rsplit_once(['-', '_']).unwrap().0;
                if let Some(i) = self.themes.iter().position(|t| t.dark == dark && t.id.rsplit_once(['-', '_']).unwrap().0 == id) {
                    self.choose_theme(i);
                }
            }
            Action::Size(i) => { self.cfg.size = i; self.arrange(); self.persist(); }
            Action::Labels => { self.cfg.icon_labels = !self.cfg.icon_labels; self.persist(); }
            Action::Remember => { self.cfg.remember_folders = !self.cfg.remember_folders; self.persist(); }
            Action::SourceFolder => { self.cfg.source_folder = !self.cfg.source_folder; self.persist(); }
            Action::Auto => { self.cfg.auto_export = !self.cfg.auto_export; self.persist(); }
            Action::Maximize => { self.cfg.start_maximized = !self.cfg.start_maximized; self.persist(); }
            Action::Shortcuts => { self.cfg.shortcuts = !self.cfg.shortcuts; self.persist(); }
            Action::Loop => { self.cfg.loop_preview = !self.cfg.loop_preview; self.persist(); }
            Action::Mute => {
                let active = self.video.is_some();
                self.stop_video();
                self.cfg.muted = !self.cfg.muted;
                if active { self.play(); }
                self.persist();
            }
            Action::Rate(i) => { self.cfg.rate = i; self.persist(); }
            Action::Quality(i) => { self.cfg.quality = i; self.persist(); }
            Action::Dismiss => { self.toast_until = None; }
            Action::Reset => {
                self.cfg = Settings::default();
                self.refresh_theme();
                self.arrange();
                self.note("Восстановлены исходные настройки.", false);
                self.persist();
            }
        }
        invalid(self.hwnd);
    }

    unsafe fn remove(&mut self, i: usize) {
        if self.job.is_some() || i >= self.clip_list.len() { return; }
        self.clip_list.remove(i);
        match self.selected {
            Some(selected) if i == selected => {
                self.stop_video();
                self.selected = None;
                self.pixels = None;
                self.select(i.min(self.clip_list.len().saturating_sub(1)));
                self.show_edits();
            }
            Some(selected) if i < selected => self.selected = Some(selected - 1),
            _ => {}
        }
        self.keep_selected_visible();
    }

    unsafe fn tick(&mut self) {
        let mut redraw = false;
        while let Ok(event) = self.events.try_recv() {
            redraw = true;
            match event {
                Event::Import(result) => match result {
                    Ok((clip, thumbnail)) => {
                        let end = clip.duration;
                        let name = clip.default_name();
                        let duplicate = self.clip_list.iter().any(|item| item.clip.path == clip.path);
                        if !duplicate {
                            self.clip_list.push(Entry { clip, start: 0.0, end, name, position: 0.0,
                                result: ResultState::Ready, thumbnail, strip: None });
                            if self.selected.is_none() { self.select(0); }
                        }
                    }
                    Err(error) => self.import_errors.push(error),
                },
                Event::ImportDone(auto) => {
                    self.importing = 0;
                    if let Some(first) = self.import_errors.first() {
                        self.note(if self.import_errors.len() == 1 { first.clone() }
                            else { format!("Не открыто файлов: {}. {first}", self.import_errors.len()) }, true);
                    } else { self.note("", false); }
                    if auto { self.save_batch(true); }
                }
                Event::Poster(generation, result) => {
                    self.poster_inflight = false;
                    if generation == self.poster_generation {
                        match result { Ok(frame) => self.pixels = Some(frame), Err(error) => self.note(error, true) }
                    }
                }
                Event::Strip(path, frames) => {
                    self.strip_inflight = false;
                    if let Some(entry) = self.clip_list.iter_mut().find(|entry| entry.clip.path == path) {
                        entry.strip = Some(frames);
                    }
                }
                Event::Saving(i, value) => self.clip_list[i].result = ResultState::Saving(value),
                Event::Saved(i, result, cancelled) => {
                    self.clip_list[i].result = match result {
                        Ok(path) => {
                            self.last_results = path.parent().map(|p| p.to_path_buf());
                            ResultState::Saved(path.file_name().unwrap_or_default().to_string_lossy().into_owned())
                        }
                        Err(_) if cancelled => ResultState::Cancelled,
                        Err(error) => ResultState::Error(error),
                    };
                }
                Event::ExportDone => {
                    let cancelled = self.job.take().is_some_and(|stop| stop.load(Ordering::Relaxed));
                    for item in &mut self.clip_list {
                        if matches!(item.result, ResultState::Queued | ResultState::Saving(_)) {
                            item.result = ResultState::Cancelled;
                        }
                    }
                    if self.close_after_export { PostMessageW(self.hwnd, WM_CLOSE, 0, 0); }
                    let done = self.clip_list.iter().filter(|i| matches!(i.result, ResultState::Saved(_))).count();
                    let failed = self.clip_list.iter().filter(|i| matches!(i.result, ResultState::Error(_))).count();
                    self.note(if cancelled { format!("Сохранение остановлено. Готово: {done}.") }
                        else if failed > 0 {
                            let details = self.clip_list.iter().find_map(|i| match &i.result {
                                ResultState::Error(error) => Some(error.as_str()),
                                _ => None,
                            }).unwrap_or("");
                            format!("Готово: {done}. Ошибок: {failed}. {details}")
                        }
                        else { format!("Сохранено видео: {done}.") }, failed > 0);
                    self.show_notification();
                }
            }
        }
        let mut ended = false;
        if let Some((_, receive)) = self.video.as_ref() {
            loop {
                match receive.try_recv() {
                    Ok(frame) => {
                        if let Some(i) = self.selected { self.clip_list[i].position = frame.position; }
                        self.pixels = Some(frame.pixels);
                        redraw = true;
                    }
                    Err(mpsc::TryRecvError::Empty) => break,
                    Err(mpsc::TryRecvError::Disconnected) => { ended = true; break; }
                }
            }
        }
        if ended {
            self.stop_video();
            redraw = true;
            if let Some(i) = self.selected {
                let item = &mut self.clip_list[i];
                let end = if self.cfg.loop_preview { item.end } else { item.clip.duration };
                if item.position + 0.20 >= end {
                    item.position = end;
                    if self.cfg.loop_preview { self.play(); }
                } else { self.note("Предпросмотр прервался. Проверьте видеофайл.", true); }
            }
        }
        if !self.poster_inflight && self.poster_deadline.is_some_and(|t| Instant::now() >= t) {
            self.poster_deadline = None;
            if let Some((clip, at)) = self.entry().map(|item| (item.clip.clone(), item.position)) {
                if let Some(tools) = self.tools.clone() {
                    self.poster_inflight = true;
                    let send = self.send.clone();
                    let generation = self.poster_generation;
                    thread::spawn(move || { let _ = send.send(Event::Poster(generation, tools.poster(&clip, at))); });
                }
            }
        }
        if !self.strip_inflight && !self.show_settings {
            if let Some((clip, tools)) = self.entry().filter(|entry| entry.strip.is_none())
                .and_then(|entry| self.tools.clone().map(|tools| (entry.clip.clone(), tools)))
            {
                self.strip_inflight = true;
                let send = self.send.clone();
                thread::spawn(move || {
                    let frames = tools.strip(&clip);
                    let _ = send.send(Event::Strip(clip.path, frames));
                });
            }
        }
        if self.toast_until.is_some_and(|time| time <= Instant::now()) {
            self.toast_until = None;
            redraw = true;
        }
        if redraw { invalid(self.hwnd); }
    }

    unsafe fn pointer(&mut self, p: Point, click: bool) {
        let p = self.layout.logical(p);
        if let Some(drag) = self.drag.as_ref() {
            match drag {
                Drag::Volume => {
                    let volume = self.layout.volume_fraction(p) * 100.0;
                    self.cfg.volume = volume.round() as u8;
                }
                _ => {
                    let full = self.entry().map_or(0.0, |item| item.clip.duration);
                    let at = full * self.layout.timeline_fraction(p);
                    match drag {
                        Drag::Position => self.seek(at),
                        Drag::Start(offset) => {
                            self.set_boundary(true, at - offset);
                            if let Some(entry) = self.entry() { self.seek(entry.start); }
                        }
                        Drag::End(offset) => {
                            self.set_boundary(false, at - offset);
                            if let Some(entry) = self.entry() { self.seek(entry.end); }
                        }
                        Drag::Volume => {}
                    }
                }
            }
            invalid(self.hwnd);
            return;
        }
        let hit = self.hits.iter().rev().find(|hit| hit.area.contains(p)).map(|hit| hit.action);
        if self.hover != hit { self.hover = hit; invalid(self.hwnd); }
        if !click { return; }
        if let Some(action) = hit {
            self.keyboard_focus = None;
            self.action(action);
        } else if self.show_settings && self.layout.volume.contains(p) {
            self.drag = Some(Drag::Volume);
        } else if !self.show_settings && self.layout.timeline_click.contains(p) && self.entry().is_some() && self.commit() {
            let item = self.entry().unwrap();
            let start = self.layout.timeline_x(item.start / item.clip.duration);
            let end = self.layout.timeline_x(item.end / item.clip.duration);
            let start_distance = (p.x - start.min(self.layout.timeline.right - 12) - 6).abs();
            let end_distance = (p.x - (end - 12).max(self.layout.timeline.left) - 6).abs();
            let at = self.layout.timeline_fraction(p) * item.clip.duration;
            self.drag = Some(if start_distance <= end_distance && start_distance <= 10 { Drag::Start(at - item.start) }
                else if end_distance <= 10 { Drag::End(at - item.end) }
                else { Drag::Position });
        }
        if self.drag.is_some() {
            SetFocus(self.hwnd);
            SetCapture(self.hwnd);
            self.pointer(Point { x: (p.x as f64 * self.layout.scale).round() as i32,
                y: (p.y as f64 * self.layout.scale).round() as i32 }, false);
        }
    }

    unsafe fn key(&mut self, key: usize) -> bool {
        let focused = GetFocus();
        let edit = self.edits.contains(&focused);
        let ctrl = GetKeyState(0x11) < 0;
        let shift = GetKeyState(0x10) < 0;
        if key == 9 {
            let mut actions = Vec::new();
            for hit in &self.hits {
                if !actions.contains(&hit.action) { actions.push(hit.action); }
            }
            let length = actions.len() + if self.selected.is_some() && !self.show_settings { 3 } else { 0 };
            if length == 0 { return false; }
            let current = self.edits.iter().position(|p| *p == focused).map(|j| actions.len() + j)
                .or_else(|| self.keyboard_focus.and_then(|a| actions.iter().position(|&x| x == a)));
            let next = match current {
                Some(i) if shift => (length + i - 1) % length,
                Some(i) => (i + 1) % length,
                None if shift => length - 1,
                None => 0,
            };
            if let Some(a) = actions.get(next) { SetFocus(self.hwnd); self.keyboard_focus = Some(*a); }
            else { SetFocus(self.edits[next - actions.len()]); self.keyboard_focus = None; }
            invalid(self.hwnd);
            return true;
        }
        if key == 13 {
            if edit { if self.commit() { self.update_edits(); SetFocus(self.hwnd); } return true; }
            if let Some(a) = self.keyboard_focus { self.action(a); return true; }
        }
        let action = if key == 27 && self.show_settings { Some(Action::Settings) }
            else if !self.cfg.shortcuts { None }
            else if ctrl {
                match key { 0x4f => Some(Action::Add), 0xbc => Some(Action::Settings), 0x53 => Some(Action::Export), _ => None }
            } else if edit || self.show_settings { None }
            else {
                match key {
                    0x20 => Some(self.keyboard_focus.unwrap_or(Action::Play)), 0x25 => Some(Action::Step(-1)),
                    0x27 => Some(Action::Step(1)), 0x49 => Some(Action::SetStart), 0x4f => Some(Action::SetEnd),
                    0x4d => Some(Action::Mute), 0x2e => Some(Action::Remove), _ => None
                }
            };
        if let Some(action) = action { self.action(action); true } else { false }
    }
}

impl Drop for App {
    fn drop(&mut self) {
        self.stop_video();
        unsafe {
            DeleteObject(self.theme_brush);
            for font in self.edit_fonts { DeleteObject(font); }
        }
    }
}

fn coordinates(lp: isize) -> Point { Point { x: lp as i16 as i32, y: (lp >> 16) as i16 as i32 } }

unsafe fn file_hover(offered: bool) -> bool {
    APP.with(|slot| {
        let Ok(mut slot) = slot.try_borrow_mut() else { return false; };
        let Some(app) = slot.as_mut() else { return false; };
        let accept = offered && app.can_import();
        if app.file_hover != accept {
            app.file_hover = accept;
            app.show_edits();
            invalid(app.hwnd);
        }
        accept
    })
}

unsafe fn receive_files(paths: Vec<PathBuf>) -> bool {
    APP.with(|slot| {
        let Ok(mut slot) = slot.try_borrow_mut() else { return false; };
        let Some(app) = slot.as_mut() else { return false; };
        if !app.can_import() || !app.commit() { return false; }
        app.import(paths);
        invalid(app.hwnd);
        true
    })
}

unsafe extern "system" fn window(hwnd: Hwnd, message: u32, wp: usize, lp: isize) -> isize {
    if message == WM_DESTROY {
        drop_target::revoke(hwnd);
        KillTimer(hwnd, 1);
        PostQuitMessage(0);
        return 0;
    }
    if message == WM_ERASEBKGND { return 1; }
    if message == WM_GETMINMAXINFO {
        DefWindowProcW(hwnd, message, wp, lp);
        if lp != 0 { (*(lp as *mut MinMaxInfo)).min_track = window_size(hwnd, ui::MIN_WIDTH, ui::MIN_HEIGHT); }
        return 0;
    }
    if message == WM_DROPFILES {
        file_hover(false);
        receive_files(dropped(wp as Handle));
        return 0;
    }
    let handled = APP.with(|slot| {
        let mut slot = slot.try_borrow_mut().ok()?;
        let app = slot.as_mut()?;
        match message {
            WM_SIZE => { if wp != 1 { app.arrange(); invalid(hwnd); } }
            0x18 if wp == 0 => app.stop_video(), // WM_SHOWWINDOW: pause a hidden workspace.
            WM_DPICHANGED => {
                let rect = *(lp as *const Rect);
                MoveWindow(hwnd, rect.left, rect.top, rect.width(), rect.height(), 1);
                app.arrange();
                invalid(hwnd);
            }
            WM_PAINT => ui::paint(app),
            WM_CTLCOLOREDIT | WM_CTLCOLORSTATIC => {
                if app.edits.contains(&(lp as Hwnd)) {
                    let palette = app.palette();
                    SetTextColor(wp as Dc, palette.text);
                    SetBkColor(wp as Dc, palette.well());
                    return Some(app.theme_brush as isize);
                }
                return None;
            }
            WM_TIMER if wp == 2 => app.update_shared_theme(),
            WM_TIMER => app.tick(),
            WM_MOUSEMOVE => app.pointer(coordinates(lp), false),
            WM_LBUTTONDOWN => app.pointer(coordinates(lp), true),
            WM_LBUTTONUP | WM_CAPTURECHANGED => {
                if let Some(drag) = app.drag.take() {
                    ReleaseCapture();
                    if matches!(drag, Drag::Volume) { app.persist(); }
                    invalid(hwnd);
                }
            }
            WM_MOUSEWHEEL if !app.show_settings => {
                let mut p = coordinates(lp);
                ScreenToClient(hwnd, &mut p);
                if app.layout.queue.contains(app.layout.logical(p)) {
                    let delta = (wp >> 16) as i16 as i32 / 120;
                    let max = app.clip_list.len().saturating_sub(app.layout.queue_capacity());
                    app.queue_scroll = (app.queue_scroll as i32 - delta * 2).clamp(0, max as i32) as usize;
                    invalid(hwnd);
                }
            }
            WM_CLOSE => {
                if let Some(cancel) = &app.job {
                    if !app.close_after_export {
                        if win::message(hwnd, "Остановить сохранение и закрыть «Кадр»?", 0x34) == 6 {
                            cancel.store(true, Ordering::Relaxed);
                            app.close_after_export = true;
                        } else if let Some(parent) = host_window() {
                            PostMessageW(parent, 0x8018, 0, 0);
                        }
                    }
                } else { DestroyWindow(hwnd); }
            }
            WM_COMMAND => { if app.edits.contains(&(lp as Hwnd)) { invalid(hwnd); } }
            WM_APP_ACTION => {}
            _ => return None,
        }
        Some(0)
    });
    // The default window procedure can synchronously send WM_SIZE and enter
    // the native resize loop. Release the application borrow before calling it.
    handled.unwrap_or_else(|| DefWindowProcW(hwnd, message, wp, lp))
}

fn host_window() -> Option<Hwnd> {
    std::env::var("CONTENT_MANAGER_PARENT").ok()?.parse::<usize>().ok()
        .filter(|value| *value != 0).map(|value| value as Hwnd)
}

fn gui() -> Result<(), String> {
    unsafe {
        SetProcessDpiAwarenessContext(-4);
        let ole = drop_target::Ole::initialize();
        let (instance, class) = setup_class(window).map_err(|e| e.to_string())?;
        let initial = window_size(null_mut(), 1270, 748);
        let parent = host_window();
        let style = if parent.is_some() { 0x46000000 } else { WINDOW_STYLE };
        let origin = if parent.is_some() { 0 } else { i32::MIN };
        let hwnd = CreateWindowExW(0, class.as_ptr(), wide("Кадр").as_ptr(), style,
            origin, origin, initial.x, initial.y, parent.unwrap_or(null_mut()), null_mut(), instance, null_mut::<c_void>());
        if hwnd.is_null() { return Err(std::io::Error::last_os_error().to_string()); }
        let mut app = App::new(hwnd);
        let show = if app.cfg.start_maximized { 3 } else { 5 };
        let initial = std::env::args_os().skip(1).map(PathBuf::from).collect();
        app.import(initial);
        APP.with(|slot| *slot.borrow_mut() = Some(app));
        if !ole.as_ref().is_some_and(|ole| ole.register(hwnd)) { DragAcceptFiles(hwnd, 1); }
        SetTimer(hwnd, 1, 24, null_mut());
        if settings::shared_theme_path().is_some() {
            SetTimer(hwnd, 2, 180, null_mut());
        }
        if let Some(parent) = parent {
            PostMessageW(parent, 0x8015, 0, hwnd as isize);
        } else {
            ShowWindow(hwnd, show);
        }
        UpdateWindow(hwnd);
        let mut message: Msg = std::mem::zeroed();
        while GetMessageW(&mut message, null_mut(), 0, 0) > 0 {
            let handled = message.message == WM_KEYDOWN && APP.with(|slot| {
                slot.borrow_mut().as_mut().is_some_and(|app| app.key(message.wp))
            });
            if !handled { TranslateMessage(&message); DispatchMessageW(&message); }
        }
        APP.with(|slot| { slot.borrow_mut().take(); });
        Ok(())
    }
}

fn main() {
    if let Err(error) = gui() {
        unsafe { win::message(host_window().unwrap_or(null_mut()), &format!("Не удалось открыть «Кадр». {error}"), 0x10); }
    }
}

#[cfg(test)]
mod theme_tests {
    use super::*;

    #[test]
    #[ignore = "requires a private CONTENT_MANAGER_THEME_FILE"]
    fn embedded_kadr_reads_and_changes_the_shared_palette() {
        let palette_file = settings::shared_theme_path().expect("test workspace theme");
        std::fs::create_dir_all(palette_file.parent().unwrap()).unwrap();
        std::fs::write(&palette_file, "sky_dark\n").unwrap();
        unsafe {
            let (instance, class) = setup_class(window).unwrap();
            let hwnd = CreateWindowExW(
                0, class.as_ptr(), wide("Проверка оформления").as_ptr(), WINDOW_STYLE,
                0, 0, 1100, 720, null_mut(), null_mut(), instance, null_mut(),
            );
            assert!(!hwnd.is_null());
            let mut app = App::new(hwnd);
            assert_eq!(app.themes.len(), 20);
            assert_eq!(app.palette().id, "sky_dark");
            assert_eq!(app.palette().accent, win::from_hex("#99dae9"));

            app.action(Action::Mode(false));
            assert_eq!(app.palette().id, "sky_light");
            assert_eq!(workspace_theme::read(&palette_file).as_deref(), Some("sky_light"));

            std::fs::write(&palette_file, "rose_dark\n").unwrap();
            app.update_shared_theme();
            assert_eq!(app.palette().id, "rose_dark");
            assert_eq!(app.palette().bg, win::from_hex("#1c1219"));
            DestroyWindow(hwnd);
        }
    }
}
