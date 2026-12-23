//! Shared edit decisions for the timeline, preview and FFmpeg export.
use serde::Deserialize;
use serde_json::{json, Value};
use std::ffi::c_char;

type Result<T> = std::result::Result<T, &'static str>;

#[derive(Deserialize)]
struct Edit {
    resolution: String,
    fps: u32,
    quality: String,
    rotation: u32,
    mirror: bool,
    normalize: bool,
    crop_ratio: String,
    crop_rect: Vec<f64>,
    cuts: Vec<[f64; 2]>,
}

impl Edit {
    fn validate(&self) -> Result<()> {
        match self.crop_rect.as_slice() {
            [] => {}
            [x, y, w, h]
                if *x >= 0.0
                    && *y >= 0.0
                    && *w > 0.0
                    && *h > 0.0
                    && x + w <= 1.000001
                    && y + h <= 1.000001 => {}
            _ => return Err("Неверная рамка кадрирования."),
        }
        if !matches!(self.rotation, 0 | 90 | 180 | 270)
            || !matches!(
                self.crop_ratio.as_str(),
                "" | "16:9" | "9:16" | "1:1" | "2:3" | "3:2" | "4:3" | "4:5" | "3:4"
            )
        {
            return Err("Неверные параметры кадрирования.");
        }
        if !matches!(self.fps, 0 | 24 | 25 | 30 | 60)
            || !matches!(self.resolution.as_str(), "720" | "1080" | "source")
            || !matches!(self.quality.as_str(), "high" | "balanced" | "compact")
        {
            return Err("Неверные параметры экспорта.");
        }
        if self.cuts.iter().any(|[a, b]| *a < 0.0 || a >= b) {
            return Err("Неверные границы удаляемого фрагмента.");
        }
        Ok(())
    }

    fn segments(&self, start: f64, end: f64) -> Vec<[f64; 2]> {
        let mut cuts = self.cuts.clone();
        cuts.sort_by(|a, b| a[0].total_cmp(&b[0]));
        let mut pieces = Vec::new();
        let mut cursor = start;
        for [a, b] in cuts {
            if a >= end {
                break;
            }
            if b <= cursor {
                continue;
            }
            if a - cursor >= 0.001 {
                pieces.push([cursor, a]);
            }
            cursor = b.min(end);
        }
        if end - cursor >= 0.001 {
            pieces.push([cursor, end]);
        }
        pieces
    }

    fn geometry(&self, source: [f64; 2]) -> Result<([i64; 4], [i64; 2])> {
        let [mut w, mut h] = source;
        if !(w > 0.0 && h > 0.0 && w <= i32::MAX as f64 && h <= i32::MAX as f64) {
            return Err("Не удалось определить размер видео.");
        }
        if self.rotation % 180 != 0 {
            std::mem::swap(&mut w, &mut h);
        }
        let even = |v: f64| (v as i64 / 2) * 2;
        let (width, height) = match self.crop_rect.as_slice() {
            [_, _, cw, ch] => (w * cw, h * ch),
            _ => match self.crop_ratio.as_str() {
                "" => (w, h),
                ratio => {
                    let r = match ratio {
                        "1:1" => 1.0,
                        "2:3" => 2.0 / 3.0,
                        "3:2" => 3.0 / 2.0,
                        "4:3" => 4.0 / 3.0,
                        "4:5" => 4.0 / 5.0,
                        "3:4" => 3.0 / 4.0,
                        "16:9" => 16.0 / 9.0,
                        _ => 9.0 / 16.0,
                    };
                    (w.min(h * r), h.min(w / r))
                }
            },
        };
        let (cw, ch) = (even(width).max(2), even(height).max(2));
        let (x, y) = match self.crop_rect.as_slice() {
            [x, y, _, _] => (even(w * x), even(h * y)),
            _ => (even((w - cw as f64) / 2.0), even((h - ch as f64) / 2.0)),
        };
        let output = if self.resolution == "source" {
            [cw, ch]
        } else {
            let (short, long) = if self.resolution == "720" {
                (720.0, 1280.0)
            } else {
                (1080.0, 1920.0)
            };
            let scale = (long / cw.max(ch) as f64).min(short / cw.min(ch) as f64);
            [cw, ch].map(|d| 2 * ((d as f64 * scale / 2.0).round_ties_even() as i64).max(1))
        };
        Ok(([cw, ch, x, y], output))
    }
}

fn encoding(suffix: &str, quality: &str) -> Result<(&'static str, Vec<&'static str>)> {
    let quality_index = match quality {
        "high" => 0,
        "balanced" => 1,
        "compact" => 2,
        _ => return Err("Неверное качество экспорта."),
    };
    Ok(match suffix {
        ".mp4" | ".m4v" | ".mov" | ".mkv" | ".avi" => {
            let mux = match suffix {
                ".mov" => "mov",
                ".mkv" => "matroska",
                ".avi" => "avi",
                _ => "mp4",
            };
            (
                mux,
                vec![
                    "-c:v",
                    "libx264",
                    "-preset",
                    "fast",
                    "-crf",
                    ["18", "20", "28"][quality_index],
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                ],
            )
        }
        ".webm" => (
            "webm",
            vec![
                "-c:v",
                "libvpx-vp9",
                "-deadline",
                "good",
                "-cpu-used",
                "4",
                "-crf",
                ["24", "30", "38"][quality_index],
                "-b:v",
                "0",
                "-c:a",
                "libopus",
                "-b:a",
                "160k",
            ],
        ),
        ".wmv" => (
            "asf",
            vec![
                "-c:v",
                "wmv2",
                "-b:v",
                ["8M", "5M", "2M"][quality_index],
                "-c:a",
                "wmav2",
                "-b:a",
                "192k",
            ],
        ),
        ".mpeg" | ".mpg" => (
            "mpeg",
            vec![
                "-c:v",
                "mpeg2video",
                "-q:v",
                ["2", "3", "7"][quality_index],
                "-c:a",
                "mp2",
                "-b:a",
                "192k",
            ],
        ),
        _ => return Err("Этот контейнер пока не поддерживается редактором."),
    })
}

#[derive(Deserialize)]
struct Export {
    source: [f64; 2],
    range: [f64; 2],
    volume: f64,
    suffix: String,
    video_stream: u32,
    audio_streams: Vec<u32>,
}

impl Export {
    fn plan(&self, edit: &Edit) -> Result<Value> {
        let [start, end] = self.range;
        if start < 0.0 || end <= start || !(0.0..=2.0).contains(&self.volume) {
            return Err("Проверьте начало, конец и громкость видео.");
        }
        let pieces = edit.segments(start, end);
        let duration: f64 = pieces.iter().map(|[a, b]| b - a).sum();
        if duration < 1.0 / 30.0 {
            return Err("После удаления фрагментов должен остаться хотя бы один кадр.");
        }
        let (crop, [w, h]) = edit.geometry(self.source)?;
        let (mux, codecs) = encoding(&self.suffix, &edit.quality)?;
        let count = pieces.len();
        let audio_count = self.audio_streams.len();
        let streams = std::iter::once(("v".to_owned(), self.video_stream)).chain(
            self.audio_streams
                .iter()
                .enumerate()
                .map(|(n, &id)| (format!("a{n}"), id)),
        );
        let mut graph = Vec::new();
        for (label, id) in streams {
            let (split, trim, pts) = if label == "v" {
                ("split", "trim", "setpts")
            } else {
                ("asplit", "atrim", "asetpts")
            };
            if count > 1 {
                let outputs: String = (0..count).map(|n| format!("[{label}src{n}]")).collect();
                graph.push(format!("[0:{id}]{split}={count}{outputs}"));
            }
            for (n, [a, b]) in pieces.iter().enumerate() {
                let input = if count > 1 {
                    format!("{label}src{n}")
                } else {
                    format!("0:{id}")
                };
                graph.push(format!(
                    "[{input}]{trim}=start={:.6}:end={:.6},{pts}=PTS-STARTPTS[{label}seg{n}]",
                    a - start,
                    b - start
                ));
            }
        }
        let mut inputs = String::new();
        for n in 0..count {
            inputs.push_str(&format!("[vseg{n}]"));
            for a in 0..audio_count {
                inputs.push_str(&format!("[a{a}seg{n}]"));
            }
        }
        let outputs: String = (0..audio_count).map(|a| format!("[joineda{a}]")).collect();
        graph.push(format!(
            "{inputs}concat=n={count}:v=1:a={audio_count}[joinedv]{outputs}"
        ));
        let mut filters = vec!["scale=trunc(iw*sar/2)*2:ih,setsar=1".to_owned()];
        match edit.rotation {
            90 => filters.push("transpose=clock".into()),
            180 => filters.push("hflip,vflip".into()),
            270 => filters.push("transpose=cclock".into()),
            _ => {}
        }
        if edit.mirror {
            filters.push("hflip".into());
        }
        if !edit.crop_rect.is_empty() || !edit.crop_ratio.is_empty() {
            let [cw, ch, x, y] = crop;
            filters.push(format!("crop={cw}:{ch}:{x}:{y}"));
        }
        filters.push(format!("scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"));
        if edit.fps > 0 {
            filters.push(format!("fps={}", edit.fps));
        }
        graph.push(format!("[joinedv]{}[outv]", filters.join(",")));
        let mut maps = vec!["-map".to_owned(), "[outv]".to_owned()];
        for a in 0..audio_count {
            let gain = format!("volume={:.6}", self.volume);
            let audio = if edit.normalize {
                format!("loudnorm=I=-16:TP=-1.5:LRA=11,{gain},alimiter=limit=0.89:level=false:latency=true")
            } else {
                gain
            };
            graph.push(format!("[joineda{a}]{audio}[outa{a}]"));
            maps.extend(["-map".into(), format!("[outa{a}]")]);
        }
        Ok(
            json!({"mux":mux,"codecs":codecs,"graph":graph.join(";"),"maps":maps,"size":[w,h],"duration":duration}),
        )
    }
}

fn request(data: Value) -> Result<Value> {
    let field_error = "Неверные параметры монтажа.";
    let op = data["op"].as_str().ok_or(field_error)?;
    if op == "encoding" {
        return encoding(data["suffix"].as_str().ok_or(field_error)?, "balanced")
            .map(|pair| json!(pair));
    }
    let edit: Edit = serde_json::from_value(data["edit"].clone()).map_err(|_| field_error)?;
    edit.validate()?;
    match op {
        "validate" => Ok(Value::Null),
        "segments" => {
            let [start, end]: [f64; 2] =
                serde_json::from_value(data["range"].clone()).map_err(|_| field_error)?;
            Ok(json!(edit.segments(start, end)))
        }
        "geometry" => {
            let size = serde_json::from_value(data["source"].clone()).map_err(|_| field_error)?;
            Ok(json!(edit.geometry(size)?))
        }
        "export" => {
            let export: Export = serde_json::from_value(data).map_err(|_| field_error)?;
            export.plan(&edit)
        }
        _ => Err(field_error),
    }
}

#[no_mangle]
pub unsafe extern "C" fn montage_plan(input: *const c_char) -> *mut c_char {
    crate::json_call(input, |data| {
        Some(match request(data) {
            Ok(result) => json!({"value":result}),
            Err(error) => json!({"error":error}),
        })
    })
}
