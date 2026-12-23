use crate::{color_mix, fill, rounded_rect, wide, Manager, TABS};
use std::{f64::consts::TAU, ptr::null_mut};
use windows_sys::Win32::{Foundation::RECT, Graphics::Gdi::*, UI::WindowsAndMessaging::*};

pub(super) unsafe fn motion_enabled() -> bool {
    let mut enabled = 1i32;
    SystemParametersInfoW(
        SPI_GETCLIENTAREAANIMATION,
        0,
        (&mut enabled as *mut i32).cast(),
        0,
    );
    enabled != 0
}

fn rect(left: i32, top: i32, width: i32, height: i32) -> RECT {
    RECT {
        left,
        top,
        right: left + width,
        bottom: top + height,
    }
}

unsafe fn gradient(dc: HDC, width: i32, height: i32, colors: [u32; 5], phase: f64, dark: bool) {
    let [base, panel, _, accent, _] = colors;
    let center = (0.50 + phase.cos() * 0.19, 0.50 + phase.sin() * 0.13);
    let vertices: [TRIVERTEX; 25] = std::array::from_fn(|i| {
        let x = (i % 5) as f64 / 4.;
        let y = (i / 5) as f64 / 4.;
        let a = (-6.5 * ((x - center.0).powi(2) + (y - center.1).powi(2))).exp();
        let b = (-9. * ((x - 0.18).powi(2) + (y - 0.81).powi(2))).exp();
        let c = color_mix(
            color_mix(base, panel, (b * 70.) as u32),
            accent,
            (a * if dark { 22. } else { 14. }) as u32,
        );
        TRIVERTEX {
            x: (width as f64 * x) as i32,
            y: (height as f64 * y) as i32,
            Red: ((c & 255) << 8) as u16,
            Green: (c & 0xff00) as u16,
            Blue: ((c >> 8) & 0xff00) as u16,
            Alpha: 0,
        }
    });
    let mesh: [GRADIENT_TRIANGLE; 32] = std::array::from_fn(|i| {
        let a = (i / 8 * 5 + (i % 8) / 2) as u32;
        if i % 2 == 0 {
            GRADIENT_TRIANGLE {
                Vertex1: a,
                Vertex2: a + 1,
                Vertex3: a + 6,
            }
        } else {
            GRADIENT_TRIANGLE {
                Vertex1: a,
                Vertex2: a + 6,
                Vertex3: a + 5,
            }
        }
    });
    GradientFill(
        dc,
        vertices.as_ptr(),
        vertices.len() as u32,
        mesh.as_ptr().cast(),
        mesh.len() as u32,
        GRADIENT_FILL_TRIANGLE,
    );
}

unsafe fn text(dc: HDC, value: &str, mut area: RECT, color: u32) {
    SetTextColor(dc, color);
    DrawTextW(
        dc,
        wide(value).as_ptr(),
        -1,
        &mut area,
        DT_CENTER | DT_VCENTER | DT_SINGLELINE,
    );
}

unsafe fn scene(m: &Manager, dc: HDC, width: i32, height: i32, time: f64) {
    let p = |v| m.pixels(v);
    let [base, panel, foreground, accent, border] = m.colors;
    let phase = time * 0.75;
    let center = (width / 2, height / 2);
    fill(dc, &rect(0, 0, width, height), base);
    gradient(dc, width, height, m.colors, phase, m.dark);

    // Fine orbit lines and a few drifting points move independently of the card.
    let brush = SelectObject(dc, GetStockObject(HOLLOW_BRUSH));
    let pen = SelectObject(dc, GetStockObject(DC_PEN));
    SetDCPenColor(dc, color_mix(panel, accent, if m.dark { 19 } else { 15 }));
    for orbit in 0..4 {
        let angle = phase + 0.68 * orbit as f64;
        let w = width * (54 + orbit * 12) / 100;
        let h = height * (45 + orbit * 13) / 100;
        let x = center.0 - w / 2 + (angle.sin() * width as f64 * 0.13) as i32;
        let y = center.1 - h / 2 + (angle.cos() * height as f64 * 0.09) as i32;
        Ellipse(dc, x, y, x + w, y + h);
    }
    SelectObject(dc, pen);
    SelectObject(dc, brush);
    for i in 0..16 {
        let x = (width as f64 * ((i * 43 % 103) as f64 / 103.)
            + phase.sin() * p((i % 5 + 2) * 3) as f64) as i32;
        let y = (height as f64 * ((i * 59 % 107) as f64 / 107.)
            + (phase + i as f64).cos() * p(11) as f64) as i32;
        let size = p(if i % 5 == 0 { 4 } else { 2 });
        let tint = color_mix(panel, accent, 25 + (i % 4) as u32 * 8);
        rounded_rect(dc, &rect(x, y, size, size), size, tint, tint);
    }

    let card_w = p(368).min(width - p(32)).max(1);
    let card_h = p(212);
    let (x, y) = (center.0 - card_w / 2, center.1 - card_h / 2);
    let card = rect(x, y, card_w, card_h);
    let shadow = rect(x - p(3), y + p(5), card_w + p(6), card_h + p(3));
    let shadow_color = color_mix(base, panel, 52);
    rounded_rect(dc, &shadow, p(38), shadow_color, shadow_color);
    rounded_rect(dc, &card, p(33), panel, color_mix(panel, border, 70));
    let brand_y = y + p(26);
    let mark = rect(center.0 - p(29), brand_y, p(58), p(58));
    let mark_color = color_mix(panel, accent, if m.dark { 20 } else { 12 });
    rounded_rect(
        dc,
        &mark,
        p(22),
        mark_color,
        color_mix(mark_color, accent, 27),
    );
    let size = p(32);
    let icon = m.icons[m.active];
    if !icon.is_null() {
        DrawIconEx(
            dc,
            center.0 - size / 2,
            brand_y + (p(58) - size) / 2,
            icon,
            size,
            size,
            0,
            null_mut(),
            DI_NORMAL,
        );
    }
    SetBkMode(dc, TRANSPARENT as i32);
    let font = CreateFontW(
        -p(26),
        0,
        0,
        0,
        FW_SEMIBOLD as i32,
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
    let previous = SelectObject(dc, font);
    text(
        dc,
        TABS[m.active],
        rect(x, y + p(96), card_w, p(34)),
        foreground,
    );
    SelectObject(dc, m.font);
    text(
        dc,
        "Подготовка рабочей области",
        rect(x, y + p(138), card_w, p(22)),
        color_mix(panel, foreground, 77),
    );
    SelectObject(dc, previous);
    DeleteObject(font);

    let track_w = p(164).min(card_w - p(20)).max(1);
    let track = rect(center.0 - track_w / 2, y + p(179), track_w, p(5));
    let rail = color_mix(panel, accent, 18);
    rounded_rect(dc, &track, p(5), rail, rail);
    let progress_w = track_w / 3;
    let progress_x = (track_w - progress_w) as f64 * ((time * TAU / 1.8).cos() * -0.5 + 0.5);
    let slider = rect(track.left + progress_x as i32, track.top, progress_w, p(5));
    rounded_rect(dc, &slider, p(5), accent, accent);
}

pub(super) unsafe fn paint(m: &Manager, dc: HDC, area: RECT) -> bool {
    let width = area.right - area.left;
    let height = area.bottom - area.top;
    if width <= 0 || height <= 0 {
        return false;
    }
    let buffer = CreateCompatibleDC(dc);
    let bitmap = CreateCompatibleBitmap(dc, width, height);
    let mut presented = false;
    if !buffer.is_null() && !bitmap.is_null() {
        let previous = SelectObject(buffer, bitmap);
        let time = if m.animate_loading {
            m.loading_since.elapsed().as_secs_f64()
        } else {
            0.
        };
        scene(m, buffer, width, height, time);
        presented = BitBlt(
            dc, area.left, area.top, width, height, buffer, 0, 0, SRCCOPY,
        ) != 0;
        SelectObject(buffer, previous);
    }
    if !bitmap.is_null() {
        DeleteObject(bitmap);
    }
    if !buffer.is_null() {
        DeleteDC(buffer);
    }
    presented
}

#[cfg(test)]
pub(super) unsafe fn verify_frames(manager: &Manager) {
    let width = 900i32;
    let height = 560i32;
    let mut bits = null_mut();
    let info = BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: width,
            biHeight: -height,
            biPlanes: 1,
            biBitCount: 32,
            biCompression: BI_RGB,
            ..Default::default()
        },
        ..Default::default()
    };
    let dc = CreateCompatibleDC(null_mut());
    let bmp = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &mut bits, null_mut(), 0);
    assert!(!bmp.is_null() && !bits.is_null());
    let old = SelectObject(dc, bmp);
    let mut frames = Vec::new();
    for (index, time) in [0., 1.4].into_iter().enumerate() {
        scene(manager, dc, width, height, time);
        GdiFlush();
        let frame = std::slice::from_raw_parts(bits.cast::<u8>(), (width * height * 4) as usize);
        let background = &frame[..(width * 126 * 4) as usize];
        frames.push(background.to_vec());
        if let Some(dir) = std::env::var_os("CONTENT_MANAGER_LOAD_FRAMES") {
            std::fs::write(
                std::path::PathBuf::from(dir).join(format!("loading-{index}.bgra")),
                frame,
            )
            .unwrap();
        }
    }
    assert!(
        frames[0]
            .iter()
            .zip(&frames[1])
            .filter(|(a, b)| a != b)
            .count()
            > 5_000
    );
    SelectObject(dc, old);
    DeleteObject(bmp);
    DeleteDC(dc);
}
