use std::env;
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, BufReader, Read};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc};
use std::thread;
use std::time::{Duration, Instant};

use crate::win;

// The clip dimensions already include rotation and pixel aspect ratio.
fn scaled_size(clip: &Clip, limit: i32) -> (i32, i32) {
    let factor = (limit as f64 / clip.width.max(clip.height) as f64).min(1.0);
    let scaled = |v| ((v as f64 * factor * 0.5).round() as i32).max(1) * 2;
    (scaled(clip.width), scaled(clip.height))
}

pub fn preview_size(clip: &Clip) -> (i32, i32) {
    let factor = (1280.0 / clip.width.max(clip.height) as f64)
        .min(720.0 / clip.width.min(clip.height) as f64).min(1.0);
    let scaled = |v| ((v as f64 * factor * 0.5).round() as i32).max(1) * 2;
    (scaled(clip.width), scaled(clip.height))
}
pub fn thumb_size(clip: &Clip) -> (i32, i32) { scaled_size(clip, 144) }
fn frame_bytes((w, h): (i32, i32)) -> usize { (w * h * 4) as usize }


const PREVIEW_FPS: u32 = 30;

const VIDEO_EXTENSIONS: &str =
    "*.mp4;*.m4v;*.mov;*.mkv;*.webm;*.avi;*.mpg;*.mpeg;*.wmv;*.mts;*.m2ts;*.3gp;*.ogv;*.ts;*.flv;*.vob;*.mxf";

pub fn video_filter() -> String {
    format!("Видео\0{VIDEO_EXTENSIONS}\0Все файлы\0*.*\0\0")
}

#[derive(Clone)]
pub struct Clip {
    pub path: PathBuf,
    pub duration: f64,
    pub width: i32,
    pub height: i32,
    pub fps: f64,
    pub stream: u32,
    pub has_audio: bool,
}

impl Clip {
    pub fn filename(&self) -> String {
        self.path.file_name().unwrap_or_default().to_string_lossy().into_owned()
    }

    pub fn default_name(&self) -> String {
        let stem = self.path.file_stem().unwrap_or_default().to_string_lossy();
        let source: String = stem.chars().take(170).collect();
        name(&source).unwrap_or_else(|_| "Видео".into())
    }
}

#[derive(Clone)]
pub struct Cut {
    pub clip: Clip,
    pub start: f64,
    pub end: f64,
    pub name: String,
    pub folder: PathBuf,
}

#[derive(Clone, Copy)]
pub enum Quality { Compact, Standard, High }

impl Quality {
    pub const LABELS: [&'static str; 3] = ["Компактное", "Стандартное", "Высокое"];
    pub fn from_index(i: usize) -> Self {
        [Self::Compact, Self::Standard, Self::High][i.min(2)]
    }
    fn crf(self) -> &'static str {
        match self { Self::Compact => "24", Self::Standard => "19", Self::High => "16" }
    }
}

#[derive(Clone)]
pub struct Tools {
    ffmpeg: PathBuf,
    ffprobe: PathBuf,
}

impl Tools {
    pub fn locate() -> Option<Self> {
        let exe = env::current_exe().ok()?;
        let base = exe.parent()?;
        let dirs = [base.join("ffmpeg"), base.to_path_buf(), base.join("ffmpeg").join("bin")];
        let path = env::var_os("PATH").unwrap_or_default();
        let find = |name: &str| {
            dirs.iter().cloned().chain(env::split_paths(&path))
                .map(|dir| dir.join(name)).find(|path| path.is_file())
        };
        Some(Self { ffmpeg: find("ffmpeg.exe")?, ffprobe: find("ffprobe.exe")? })
    }

    pub fn inspect(&self, path: PathBuf) -> Result<Clip, String> {
        let path = fs::canonicalize(path).map(win::normal_path).map_err(io_error)?;
        let mut cmd = process(&self.ffprobe);
        cmd.args(["-v", "error", "-protocol_whitelist", "file", "-select_streams", "V:0",
            "-show_entries", "stream=index,width,height,sample_aspect_ratio,avg_frame_rate,duration:stream_tags=rotate:stream_side_data=rotation:format=duration",
            "-of", "flat"]).arg(&path);
        let info = capture(cmd, Duration::from_secs(25))?;
        let fields = String::from_utf8_lossy(&info);
        let find = |suffix: &str| {
            fields.lines().filter_map(|line| line.split_once('='))
                .find(|(key, _)| key.ends_with(suffix))
                .map(|(_, value)| value.trim_matches('"')).unwrap_or("")
        };
        let mut width = number(find(".width")).round() as i32;
        let mut height = number(find(".height")).round() as i32;
        if width <= 0 || height <= 0 { return Err("В файле нет видеодорожки.".into()); }
        let mut duration = number(find("stream.0.duration"));
        if duration <= 0.0 { duration = number(find("format.duration")); }
        if duration <= 0.0 { return Err("Не удалось определить длительность видео.".into()); }
        let sar = ratio(find(".sample_aspect_ratio"), ':');
        if sar > 0.0 { width = ((width as f64 * sar).round() as i32).max(1); }
        let mut angle = number(find(".rotation"));
        if angle == 0.0 { angle = number(find(".rotate")); }
        if (45.0..135.0).contains(&(angle.abs() % 180.0)) { std::mem::swap(&mut width, &mut height); }
        let fps = ratio(find(".avg_frame_rate"), '/');
        let stream = number(find(".index")) as u32;
        let mut audio = process(&self.ffprobe);
        audio.args(["-v", "error", "-protocol_whitelist", "file", "-select_streams", "a:0",
            "-show_entries", "stream=index", "-of", "csv=p=0"]).arg(&path);
        let has_audio = capture(audio, Duration::from_secs(10)).is_ok_and(|buf| !buf.is_empty());
        Ok(Clip { path, duration, width, height, fps: if fps > 0.0 { fps } else { 30.0 }, stream, has_audio })
    }

    fn video(&self, clip: &Clip, at: f64) -> Command {
        let mut cmd = process(&self.ffmpeg);
        cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-ss", &seconds(at),
            "-protocol_whitelist", "file", "-i"]).arg(&clip.path);
        cmd.args(["-map", &format!("0:{}", clip.stream)]);
        cmd
    }

    fn frame_command(&self, clip: &Clip, at: f64, moving: bool) -> Command {
        let mut cmd = self.video(clip, at);
        let (w, h) = preview_size(clip);
        let fps = if moving { format!("fps={PREVIEW_FPS},") } else { String::new() };
        let filter = format!("{fps}scale={w}:{h}:flags=fast_bilinear,setsar=1");
        cmd.args(["-an", "-sn", "-dn", "-filter_threads", "1", "-vf",
            &filter, "-pix_fmt", "bgra", "-threads:v", "1", "-f", "rawvideo"]);
        cmd
    }

    pub fn poster(&self, clip: &Clip, at: f64) -> Result<Vec<u8>, String> {
        let at = at.min((clip.duration - (1.0 / clip.fps).max(1.0 / 30.0)).max(0.0));
        let mut cmd = self.frame_command(clip, at, false);
        cmd.args(["-frames:v", "1", "pipe:1"]);
        let data = capture(cmd, Duration::from_secs(12))?;
        if data.len() == frame_bytes(preview_size(clip)) { Ok(data) } else { Err("Кадр недоступен.".into()) }
    }

    pub fn thumbnail(&self, clip: &Clip, at: f64) -> Option<Vec<u8>> {
        let at = at.min((clip.duration - (1.0 / clip.fps).max(1.0 / 30.0)).max(0.0));
        let mut cmd = self.video(clip, at);
        let (w, h) = thumb_size(clip);
        let filter = format!("scale={w}:{h},setsar=1");
        cmd.args(["-an", "-sn", "-dn", "-filter_threads", "1", "-vf", &filter, "-frames:v", "1",
            "-pix_fmt", "bgra", "-threads:v", "1", "-f", "rawvideo", "pipe:1"]);
        capture(cmd, Duration::from_secs(6)).ok()
            .filter(|data| data.len() == frame_bytes((w, h)))
    }

    pub fn strip(&self, clip: &Clip) -> Vec<Vec<u8>> {
        // Decode short clips once. For long material keep the cost bounded
        // by seeking to a small number of representative timestamps.
        if clip.duration <= 15.0 {
            let count = if clip.height > clip.width { 24 } else { 14 };
            let (w, h) = thumb_size(clip);
            let mut cmd = self.video(clip, 0.0);
            let filter = format!("fps={:.8}:start_time=0,scale={w}:{h},setsar=1", count as f64 / clip.duration);
            cmd.args(["-an", "-sn", "-dn", "-filter_threads", "1", "-vf", &filter, "-frames:v",
                &count.to_string(), "-pix_fmt", "bgra", "-threads:v", "1", "-f", "rawvideo", "pipe:1"]);
            if let Ok(bytes) = capture(cmd, Duration::from_secs(30)) {
                let frames: Vec<_> = bytes.chunks_exact(frame_bytes((w, h))).map(<[u8]>::to_vec).collect();
                if frames.len() >= count / 2 { return frames; }
            }
        }
        let mut frames: Vec<_> = (0..6).map(|i|
            self.thumbnail(clip, clip.duration * (i as f64 + 0.5) / 6.0).unwrap_or_default()
        ).collect();
        // Keep timestamps aligned when an individual seek fails. Use the
        // closest decoded image only for the missing slot.
        let valid: Vec<_> = (0..frames.len()).filter(|&i| !frames[i].is_empty()).collect();
        for i in 0..frames.len() {
            if frames[i].is_empty() {
                if let Some(&j) = valid.iter().min_by_key(|&&j| i.abs_diff(j)) {
                    frames[i] = frames[j].clone();
                }
            }
        }
        frames
    }

    pub fn playback(&self, clip: &Clip, request: Playback, send: mpsc::SyncSender<Frame>) {
        let mut cmd = self.frame_command(clip, request.start, true);
        cmd.args(["-t", &seconds(request.end - request.start), "pipe:1"])
            .stdout(Stdio::piped()).stderr(Stdio::null());
        let Ok(child) = cmd.spawn() else { return; };
        let mut video = RunningChild(child);
        let mut pipe = video.0.stdout.take().unwrap();
        let mut clock = None;
        let mut audio = None;
        let mut index = 0u64;
        while !request.stop.load(Ordering::Relaxed) {
            let mut pixels = vec![0; frame_bytes(preview_size(clip))];
            if pipe.read_exact(&mut pixels).is_err() { break; }
            let first = clock.is_none();
            let start = *clock.get_or_insert_with(Instant::now);
            let delay = Duration::from_secs_f64(index as f64 / PREVIEW_FPS as f64 / request.rate);
            index += 1;
            let due = start + delay;
            while Instant::now() < due && !request.stop.load(Ordering::Relaxed) {
                thread::sleep(due.saturating_duration_since(Instant::now()).min(Duration::from_millis(8)));
            }
            if request.stop.load(Ordering::Relaxed) { break; }
            if first && clip.has_audio && request.volume > 0 {
                let mut cmd = process(&self.ffmpeg);
                cmd.args(["-hide_banner", "-loglevel", "error", "-nostdin", "-ss", &seconds(request.start),
                    "-protocol_whitelist", "file", "-i"]).arg(&clip.path)
                    .args(["-t", &seconds(request.end - request.start), "-map", "0:a:0", "-vn",
                        "-af", &format!("atempo={},volume={}", request.rate, request.volume as f64 / 100.0),
                        "-ac", "2", "-ar", "48000", "-f", "s16le", "pipe:1"])
                    .stdout(Stdio::piped()).stderr(Stdio::null());
                let stop = request.stop.clone();
                audio = Some(thread::spawn(move || {
                    if let Ok(child) = cmd.spawn() {
                        let mut child = RunningChild(child);
                        let mut input = child.0.stdout.take().unwrap();
                        win::play_pcm(&mut input, &stop);
                    }
                }));
            }
            let _ = send.try_send(Frame { position: request.start + index.saturating_sub(1) as f64 / PREVIEW_FPS as f64, pixels });
        }
        if !request.stop.load(Ordering::Relaxed) {
            let finish = clock.map(|start| start + Duration::from_secs_f64(index as f64 / PREVIEW_FPS as f64 / request.rate));
            while finish.is_some_and(|end| Instant::now() < end) && !request.stop.load(Ordering::Relaxed) {
                thread::sleep(Duration::from_millis(5));
            }
        }
        request.stop.store(true, Ordering::Relaxed);
        if let Some(audio) = audio { let _ = audio.join(); }
    }

    pub fn export(&self, cut: &Cut, quality: Quality, cancel: &AtomicBool, progress: impl Fn(u8)) -> Result<PathBuf, String> {
        if !valid_range(cut.start, cut.end, cut.clip.duration) {
            return Err("Проверьте начало и конец обрезки.".into());
        }
        let name = name(&cut.name)?;
        fs::create_dir_all(&cut.folder).map_err(io_error)?;
        let temp = Temporary::create(&cut.folder).map_err(io_error)?;
        let (width, height) = if cut.clip.height > cut.clip.width { (1080, 1920) } else { (1920, 1080) };
        let mut cmd = self.video(&cut.clip, cut.start);
        cmd.args(["-y", "-t", &seconds(cut.end - cut.start), "-map", "0:a:0?",
            "-map_metadata", "-1", "-map_chapters", "-1", "-vf",
            &format!("{},fps=30", fit_pad(width, height)), "-c:v", "libx264", "-preset", "fast",
            "-crf", quality.crf(), "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "-progress", "pipe:1", "-nostats"])
            .arg(&temp.0).stdout(Stdio::piped()).stderr(Stdio::piped());
        let mut child = RunningChild(cmd.spawn().map_err(io_error)?);
        let stdout = child.0.stdout.take().unwrap();
        let stderr = reader(child.0.stderr.take().unwrap());
        let (send, receive) = mpsc::channel();
        let output = thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                if let Some(value) = line.strip_prefix("out_time_us=").and_then(|s| s.parse::<u64>().ok()) {
                    if send.send(value).is_err() { break; }
                }
            }
        });
        let result = loop {
            if cancel.load(Ordering::Relaxed) {
                break Err("Сохранение отменено.".into());
            }
            while let Ok(us) = receive.try_recv() {
                progress(((us as f64 / 10_000.0 / (cut.end - cut.start)) as u8).min(99));
            }
            match child.0.try_wait() {
                Ok(Some(status)) => break Ok(status),
                Err(error) => break Err(io_error(error)),
                Ok(None) => thread::sleep(Duration::from_millis(25)),
            }
        };
        drop(child);
        let _ = output.join();
        let error = stderr.join().unwrap_or_default();
        if !result?.success() { return Err(ffmpeg_error(&error)); }
        if cancel.load(Ordering::Relaxed) { return Err("Сохранение отменено.".into()); }
        for suffix in 1.. {
            let filename = if suffix == 1 { format!("{name}.mp4") } else { format!("{name}_{suffix}.mp4") };
            let path = cut.folder.join(filename);
            match win::move_file(&temp.0, &path, false) {
                Ok(()) => return Ok(path),
                Err(_) if path.exists() => continue,
                Err(error) => return Err(io_error(error)),
            }
        }
        unreachable!()
    }
}

pub struct Frame {
    pub position: f64,
    pub pixels: Vec<u8>,
}

pub struct Playback {
    pub start: f64,
    pub end: f64,
    pub rate: f64,
    pub volume: u8,
    pub stop: Arc<AtomicBool>,
}

pub fn name(input: &str) -> Result<String, String> {
    let mut input = input.trim();
    if input.get(input.len().saturating_sub(4)..).is_some_and(|s| s.eq_ignore_ascii_case(".mp4")) {
        input = input[..input.len() - 4].trim_end();
    }
    let first = input.split('.').next().unwrap_or("").trim_end().to_ascii_uppercase();
    let device = matches!(first.as_str(), "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$")
        || (first.starts_with("COM") || first.starts_with("LPT"))
            && first.get(3..).is_some_and(|s| matches!(s, "0" | "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "¹" | "²" | "³"));
    if input.is_empty() || input.encode_utf16().count() > 180 || input.ends_with('.') || device
        || input.chars().any(|c| c < ' ' || r#"\/:*?"<>|"#.contains(c)) {
        return Err("Укажите допустимое имя файла длиной до 180 символов.".into());
    }
    Ok(input.into())
}

pub fn parse_time(input: &str) -> Option<f64> {
    let input = input.trim().replace(',', ".");
    let parts: Vec<_> = input.split(':').collect();
    if parts.len() > 3 { return None; }
    let mut time = 0.0;
    for (index, part) in parts.iter().enumerate() {
        if part.is_empty() || !part.chars().all(|c| c.is_ascii_digit() || c == '.') { return None; }
        let value = part.parse::<f64>().ok()?;
        if !value.is_finite() || (index > 0 && value >= 60.0) ||
            (index + 1 < parts.len() && part.contains('.')) { return None; }
        time = time * 60.0 + value;
    }
    time.is_finite().then_some(time)
}

pub fn time_label(seconds: f64) -> String {
    let ms = (seconds.max(0.0) * 1000.0).round() as u64;
    format!("{:02}:{:02}:{:02}.{:03}", ms / 3_600_000, ms / 60_000 % 60, ms / 1000 % 60, ms % 1000)
}

pub fn valid_range(start: f64, end: f64, duration: f64) -> bool {
    start.is_finite() && end.is_finite() && start >= 0.0 && end > start && end <= duration + 0.0005
}

fn seconds(at: f64) -> String { format!("{at:.6}") }

fn number(value: &str) -> f64 { value.parse::<f64>().ok().filter(|n| n.is_finite()).unwrap_or(0.0) }

fn ratio(value: &str, sep: char) -> f64 {
    value.split_once(sep).map_or(0.0, |(a, b)| {
        let denominator = number(b);
        if denominator == 0.0 { 0.0 } else { number(a) / denominator }
    })
}

fn fit_pad(w: i32, h: i32) -> String {
    format!("scale=w='max(2,trunc(min({w},{h}*dar)/2)*2)':h='max(2,trunc(min({h},{w}/dar)/2)*2)',setsar=1,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
}

fn process(path: &Path) -> Command {
    let mut cmd = Command::new(path);
    cmd.creation_flags(0x08000000).stdin(Stdio::null());
    cmd
}

struct RunningChild(Child);
impl Drop for RunningChild {
    fn drop(&mut self) { let _ = self.0.kill(); let _ = self.0.wait(); }
}

fn reader(mut pipe: impl Read + Send + 'static) -> thread::JoinHandle<Vec<u8>> {
    thread::spawn(move || { let mut data = Vec::new(); let _ = pipe.read_to_end(&mut data); data })
}

fn poll(child: &mut Child, limit: Option<Instant>, cancel: Option<&AtomicBool>) -> Result<std::process::ExitStatus, String> {
    loop {
        if let Some(status) = child.try_wait().map_err(io_error)? { return Ok(status); }
        if cancel.is_some_and(|flag| flag.load(Ordering::Relaxed)) { return Err("Сохранение отменено.".into()); }
        if limit.is_some_and(|deadline| Instant::now() >= deadline) { return Err("Обработка файла заняла слишком много времени.".into()); }
        thread::sleep(Duration::from_millis(15));
    }
}

fn capture(mut cmd: Command, timeout: Duration) -> Result<Vec<u8>, String> {
    let mut child = RunningChild(cmd.stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().map_err(io_error)?);
    let stdout = reader(child.0.stdout.take().unwrap());
    let stderr = reader(child.0.stderr.take().unwrap());
    let result = poll(&mut child.0, Some(Instant::now() + timeout), None);
    drop(child);
    let output = stdout.join().unwrap_or_default();
    let error = stderr.join().unwrap_or_default();
    if result?.success() { Ok(output) } else { Err(ffmpeg_error(&error)) }
}

fn io_error(error: io::Error) -> String { error.to_string() }

fn ffmpeg_error(error: &[u8]) -> String {
    let details: String = String::from_utf8_lossy(error).trim().chars().take(460).collect();
    if details.is_empty() { "FFmpeg не смог обработать файл.".into() } else { format!("FFmpeg: {details}") }
}

struct Temporary(PathBuf);
impl Temporary {
    fn create(dir: &Path) -> io::Result<Self> {
        static NEXT: AtomicU64 = AtomicU64::new(1);
        loop {
            let path = dir.join(format!(".kadr-{}-{}.part.mp4", std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
            match OpenOptions::new().write(true).create_new(true).open(&path) {
                Ok(_) => return Ok(Self(path)),
                Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(error) => return Err(error),
            }
        }
    }
}
impl Drop for Temporary {
    fn drop(&mut self) { let _ = fs::remove_file(&self.0); }
}

#[cfg(test)]
mod tests {
    use super::{capture, name, parse_time, process, time_label, valid_range, Cut, Quality, Tools};
    use std::fs;
    use std::path::{Path, PathBuf};
    use std::sync::atomic::AtomicBool;
    use std::time::{Duration, SystemTime, UNIX_EPOCH};

    #[test]
    fn accepts_seconds_and_timecodes() {
        assert_eq!(parse_time("12,5"), Some(12.5));
        assert_eq!(parse_time("01:04:12.500"), Some(3852.5));
        assert_eq!(parse_time(&time_label(3852.5)), Some(3852.5));
        for invalid in ["NaN", "+2", "10:60", "1::2", "1.5:20"] {
            assert_eq!(parse_time(invalid), None, "{invalid}");
        }
    }

    #[test]
    fn keeps_cyrillic_names_and_rejects_windows_devices() {
        assert_eq!(name(" Мой ролик.MP4 ").unwrap(), "Мой ролик");
        for invalid in ["CON.mp4", "LPT².backup", "папка\\имя", "файл.", "", "NUL .mp4"] {
            assert!(name(invalid).is_err(), "{invalid}");
        }
    }

    #[test]
    fn checks_order_and_bounds() {
        assert!(valid_range(0.5, 1.2, 1.2));
        assert!(!valid_range(1.2, 1.2, 2.0));
        assert!(!valid_range(0.5, 1.3, 1.2));
        assert!(!valid_range(-0.1, 1.0, 1.2));
    }

    struct Fixtures {
        root: PathBuf,
        files: Vec<PathBuf>,
    }

    impl Fixtures {
        fn path(&mut self, name: &str) -> PathBuf {
            let file = self.root.join(name);
            self.files.push(file.clone());
            file
        }
    }

    impl Drop for Fixtures {
        fn drop(&mut self) {
            for file in &self.files { let _ = fs::remove_file(file); }
            let _ = fs::remove_dir(&self.root);
        }
    }

    fn make_video(tools: &Tools, path: &Path, width: u32, height: u32, audio: bool) {
        let mut ffmpeg = process(&tools.ffmpeg);
        let source = format!("testsrc2=size={width}x{height}:rate=60");
        ffmpeg.args(["-v", "error", "-f", "lavfi", "-i", &source]);
        if audio {
            ffmpeg.args(["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]);
        }
        ffmpeg.args(["-t", "2", "-c:v", "mpeg4", "-c:a", "aac"]).arg(path);
        capture(ffmpeg, Duration::from_secs(30)).expect("create synthetic video");
    }

    #[test]
    fn previews_and_exports_landscape_and_portrait() {
        let Some(tools) = Tools::locate() else {
            eprintln!("FFmpeg не найден, проверка экспорта пропущена.");
            return;
        };
        let stamp = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let root = std::env::temp_dir().join(format!("kadr-test-{}-{stamp}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let mut data = Fixtures { root, files: Vec::new() };
        let cancel = AtomicBool::new(false);

        for (i, (width, height, audio)) in [(160, 90, true), (90, 160, false)].into_iter().enumerate() {
            let source = data.path(&format!("Исходник {i}.mp4"));
            make_video(&tools, &source, width, height, audio);
            let bytes = fs::read(&source).unwrap();
            let clip = tools.inspect(source.clone()).expect("inspect fixture");
            assert_eq!(clip.has_audio, audio);
            assert_eq!(tools.poster(&clip, 0.25).unwrap().len(), super::frame_bytes(super::preview_size(&clip)));
            assert_eq!(tools.thumbnail(&clip, 0.25).expect("timeline thumbnail").len(),
                super::frame_bytes(super::thumb_size(&clip)));
            let (w,h) = super::preview_size(&clip);
            assert_eq!(w > h, width > height);
            let mut large = clip.clone();
            for (input, expected) in [((3840,2160),(1280,720)), ((2160,3840),(720,1280)),
                                      ((1440,1080),(960,720)), ((640,480),(640,480))] {
                (large.width, large.height) = input;
                assert_eq!(super::preview_size(&large), expected);
            }
            let strip = tools.strip(&clip);
            assert!(strip.len() > 6 && strip.iter().all(|image| !image.is_empty()));
            let cut = Cut { clip, start: 0.25, end: 1.6, name: "Обрезка".into(), folder: data.root.clone() };
            let file = data.path(if i == 0 { "Обрезка.mp4" } else { "Обрезка_2.mp4" });
            let result = tools.export(&cut, Quality::Standard, &cancel, |_| {}).expect("export fixture");
            assert_eq!(result, file);
            let output = tools.inspect(result).expect("inspect export");
            let dimensions = if i == 0 { (1920, 1080) } else { (1080, 1920) };
            assert_eq!((output.width, output.height), dimensions);
            assert_eq!(output.fps, 30.0);
            assert_eq!(output.has_audio, audio);
            assert!((output.duration - 1.35).abs() < 0.051);
            assert_eq!(fs::read(source).unwrap(), bytes);
        }
    }
}
