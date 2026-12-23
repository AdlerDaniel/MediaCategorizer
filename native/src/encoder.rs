//! Supervise FFmpeg without blocking a workspace or leaving an encoder running after cancellation.
use serde_json::{json, Value};
use std::{
    collections::VecDeque,
    ffi::c_char,
    io::{BufRead, BufReader, Read},
    os::windows::process::CommandExt,
    process::{Child, Command, Stdio},
    sync::atomic::{AtomicI64, Ordering},
    thread,
    time::Duration,
};

struct Running(Child);
impl Drop for Running {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

fn encode(args: &[String], poll: extern "C" fn(i64) -> i32) -> std::io::Result<Value> {
    let (exe, args) = args.split_first().ok_or(std::io::ErrorKind::InvalidInput)?;
    if poll(-1) == 0 {
        return Ok(json!({"cancelled": true}));
    }
    let mut child = Running(
        Command::new(exe)
            .args(args)
            .creation_flags(0x08000000)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?,
    );
    let output = child.0.stdout.take().unwrap();
    let mut errors = child.0.stderr.take().unwrap();
    let position = AtomicI64::new(-1);
    thread::scope(|scope| {
        let pos = &position;
        scope.spawn(move || {
            for line in BufReader::new(output)
                .lines()
                .map_while(std::result::Result::ok)
            {
                if let Some(us) = line
                    .strip_prefix("out_time_us=")
                    .and_then(|v| v.parse().ok())
                {
                    pos.store(us, Ordering::Relaxed);
                }
            }
        });
        let tail = scope.spawn(move || {
            let mut detail = VecDeque::with_capacity(4096);
            let mut buf = [0u8; 2048];
            while let Ok(n) = errors.read(&mut buf) {
                if n == 0 {
                    break;
                }
                detail.extend(&buf[..n]);
                detail.drain(..detail.len().saturating_sub(4096));
            }
            Vec::from(detail)
        });
        // Drop before joining readers so a cancelled or failed process closes both pipes.
        let mut child = child;
        loop {
            if poll(position.load(Ordering::Relaxed)) == 0 {
                return Ok(json!({"cancelled": true}));
            }
            if let Some(status) = child.0.try_wait()? {
                if status.success() {
                    return Ok(json!({}));
                }
                let bytes = tail.join().unwrap_or_default();
                let detail = String::from_utf8_lossy(&bytes);
                let message = if detail.trim().is_empty() {
                    format!("FFmpeg завершился с ошибкой ({status}).")
                } else {
                    detail.trim().to_owned()
                };
                return Ok(json!({"error": message}));
            }
            thread::sleep(Duration::from_millis(32));
        }
    })
}

#[no_mangle]
pub unsafe extern "C" fn run_encoder(
    input: *const c_char,
    poll: extern "C" fn(i64) -> i32,
) -> *mut c_char {
    crate::json_call(input, |v| {
        let args: Vec<String> = serde_json::from_value(v).ok()?;
        Some(encode(&args, poll).unwrap_or_else(|e| json!({"error":e.to_string()})))
    })
}
