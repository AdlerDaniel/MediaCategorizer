use std::env;
use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use crate::win::{self, color, Color};
use crate::workspace_theme;

#[derive(Clone)]
pub struct Palette {
    pub id: &'static str, pub name: &'static str, pub dark: bool,
    pub bg: Color, pub panel: Color, pub surface: Color, pub hover: Color,
    pub selection: Color, pub border: Color, pub track: Color,
    pub text: Color, pub muted: Color, pub accent: Color, pub on_accent: Color,
}

impl Palette {
    pub fn well(&self) -> Color { self.surface }
}

pub fn palettes() -> Vec<Palette> {
    if shared_theme_path().is_some() {
        return workspace_theme::themes().map(|(id, name, dark, colors)| {
            let [bg, panel, surface, hover, selection, border, track, text, muted, accent, on_accent] = colors;
            Palette { id, name, dark, bg, panel, surface, hover, selection, border, track, text, muted, accent, on_accent }
        }).collect();
    }
    let classic = Palette {
        id: "classic-dark", name: "Классическая", dark: true, bg: color(16, 18, 19),
        panel: color(24, 27, 29), surface: color(32, 36, 38), hover: color(44, 50, 51),
        selection: color(38, 46, 34), border: color(43, 47, 49), track: color(54, 61, 63),
        text: color(237, 240, 237), muted: color(162, 170, 166), accent: color(216, 244, 122),
        on_accent: color(26, 35, 14),
    };
    let light = Palette {
        id: "classic-light", name: "Классическая", dark: false, bg: color(238, 241, 235),
        panel: color(249, 251, 246), surface: color(230, 235, 225), hover: color(218, 228, 211),
        selection: color(214, 228, 193), border: color(194, 204, 185), track: color(156, 174, 144),
        text: color(28, 37, 27), muted: color(82, 98, 78), accent: color(100, 125, 47),
        on_accent: color(255, 255, 248),
    };
    [classic, light].into_iter().chain(include_str!("../../assets/themes.tsv").lines().map(|line| {
        let v: Vec<_> = line.split('\t').collect();
        let c = |i: usize| win::from_hex(v[i]);
        Palette { id: v[0], name: v[1], dark: v[2] == "dark", bg: c(3), panel: c(4), surface: c(5),
            hover: c(6), selection: c(7), border: c(9), track: c(10), text: c(11),
            muted: c(12), accent: c(14), on_accent: c(16) }
    })).collect()
}

pub fn shared_theme_path() -> Option<PathBuf> {
    env::var_os("CONTENT_MANAGER_THEME_FILE").map(PathBuf::from)
}

pub fn shared_theme_index(themes: &[Palette]) -> Option<usize> {
    let path = shared_theme_path()?;
    let theme = workspace_theme::read(&path).or_else(|| env::var("CONTENT_MANAGER_INITIAL_THEME").ok())?;
    themes.iter().position(|palette| palette.id == theme)
}

pub fn save_shared_theme(id: &str) -> io::Result<()> {
    let path = shared_theme_path().ok_or(io::ErrorKind::NotFound)?;
    if let Some(dir) = path.parent() {
        fs::create_dir_all(dir)?;
    }
    let temp = path.with_extension(format!("{}.tmp", std::process::id()));
    let result = fs::write(&temp, format!("{id}\n")).and_then(|_| win::move_file(&temp, &path, true));
    if result.is_err() {
        let _ = fs::remove_file(temp);
    }
    result
}

pub const SIZES: [&str; 3] = ["Компактный", "Обычный", "Крупный"];
pub const RATES: [f64; 5] = [0.5, 0.75, 1.0, 1.5, 2.0];
pub const RATE_LABELS: [&str; 5] = ["0,5×", "0,75×", "1×", "1,5×", "2×"];

#[derive(Clone)]
pub struct Settings {
    pub theme: usize,
    pub size: usize,
    pub icon_labels: bool,
    pub remember_folders: bool,
    pub source_folder: bool,
    pub auto_export: bool,
    pub start_maximized: bool,
    pub shortcuts: bool,
    pub loop_preview: bool,
    pub muted: bool,
    pub volume: u8,
    pub rate: usize,
    pub quality: usize,
    pub output: PathBuf,
    pub last_input: PathBuf,
}

impl Default for Settings {
    fn default() -> Self {
        let home = env::var_os("USERPROFILE").map(PathBuf::from).unwrap_or_else(env::temp_dir);
        Self {
            theme: 0, size: 1, icon_labels: true, remember_folders: true, source_folder: false,
            auto_export: false, start_maximized: false, shortcuts: true, loop_preview: false,
            muted: false, volume: 75, rate: 2, quality: 1, last_input: PathBuf::new(),
            output: unsafe { win::videos_folder() }.unwrap_or_else(|| home.join("Videos")).join("Кадр"),
        }
    }
}

impl Settings {
    pub fn load(themes: &[Palette]) -> Self {
        let mut cfg = Self::default();
        let Some(file) = path() else { return cfg; };
        let Ok(text) = fs::read_to_string(file) else { return cfg; };
        let old_default = !text.lines().any(|line| line == "appearance=2");
        for (key, value) in text.lines().filter_map(|line| line.split_once('=')) {
            let bit = || value == "true";
            let num = |max| value.parse::<usize>().ok().filter(|&n| n <= max);
            match key {
                "theme" if old_default && value == "violet-dark" => cfg.theme = 0,
                "theme" => cfg.theme = themes.iter().position(|p| p.id == value).unwrap_or(0),
                "size" => cfg.size = num(2).unwrap_or(1),
                "icon_labels" => cfg.icon_labels = bit(),
                "remember_folders" => cfg.remember_folders = bit(),
                "source_folder" => cfg.source_folder = bit(),
                "auto_export" => cfg.auto_export = bit(),
                "start_maximized" => cfg.start_maximized = bit(),
                "shortcuts" => cfg.shortcuts = bit(),
                "loop_preview" => cfg.loop_preview = bit(),
                "muted" => cfg.muted = bit(),
                "volume" => cfg.volume = num(100).unwrap_or(75) as u8,
                "rate" => cfg.rate = num(RATES.len() - 1).unwrap_or(2),
                "quality" => cfg.quality = num(2).unwrap_or(1),
                "output" if Path::new(value).is_absolute() => cfg.output = value.into(),
                "last_input" if Path::new(value).is_absolute() => cfg.last_input = value.into(),
                _ => {}
            }
        }
        if !cfg.remember_folders {
            cfg.output = Self::default().output;
            cfg.last_input.clear();
        }
        cfg
    }

    pub fn save(&self, theme: &Palette) -> io::Result<()> {
        let path = path().ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "LOCALAPPDATA"))?;
        fs::create_dir_all(path.parent().unwrap())?;
        let temp = path.with_extension(format!("{}.tmp", std::process::id()));
        let mut file = OpenOptions::new().create(true).write(true).truncate(true).open(&temp)?;
        let result = (|| {
            writeln!(file, "appearance=2\ntheme={}\nsize={}\nicon_labels={}\nremember_folders={}\nsource_folder={}\nauto_export={}\nstart_maximized={}\nshortcuts={}\nloop_preview={}\nmuted={}\nvolume={}\nrate={}\nquality={}",
                theme.id, self.size, self.icon_labels, self.remember_folders, self.source_folder, self.auto_export,
                self.start_maximized, self.shortcuts, self.loop_preview, self.muted, self.volume, self.rate, self.quality)?;
            if self.remember_folders {
                writeln!(file, "output={}\nlast_input={}", self.output.display(), self.last_input.display())?;
            }
            file.sync_all()
        })();
        drop(file);
        let result = result.and_then(|_| win::move_file(&temp, &path, true));
        if result.is_err() { let _ = fs::remove_file(temp); }
        result
    }
}

fn path() -> Option<PathBuf> {
    Some(PathBuf::from(env::var_os("LOCALAPPDATA")?).join("Kadr").join("settings-v2.ini"))
}
