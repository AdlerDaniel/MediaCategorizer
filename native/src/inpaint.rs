use std::collections::VecDeque;

// Extend colours and local gradients from the edge of the selection inwards.
// All pixels on one front use only earlier fronts, so stroke direction and
// scanline order cannot introduce horizontal bands.
pub fn restore(rgba: &mut [u8], mask: &[u8], width: usize, height: usize) -> bool {
    restore_mode(rgba, mask, width, height, 0)
}

// Auto, texture healing and smooth interpolation. Never sample an occluded
// pixel. Keep full precision until the final blend, including at the boundary.
pub fn restore_mode(rgba: &mut [u8], mask: &[u8], width: usize, height: usize, mode: u32) -> bool {
    if mask.iter().all(|&m| m != 0) {
        return false;
    }
    if !mask.iter().any(|&m| m != 0) {
        return true;
    }
    if mask.len() <= 12_000_000 {
        let donor = if mode == 2 {
            None
        } else {
            matching_texture(rgba, mask, width, height, mode)
        };
        heal(rgba, mask, width, height, donor, mode);
        return true;
    }
    // Limit memory on very large selections.

    let unknown = u32::MAX;
    let mut distance: Vec<u32> = mask
        .iter()
        .map(|&p| if p == 0 { 0 } else { unknown })
        .collect();
    let mut front = VecDeque::new();
    let mut selected = 0;
    for (i, &value) in mask.iter().enumerate() {
        if value == 0 {
            continue;
        }
        selected += 1;
        if neighbors(i, width, height).any(|n| mask[n] == 0) {
            distance[i] = 1;
            front.push_back(i);
        }
    }
    if selected == mask.len() {
        return false;
    }
    while let Some(i) = front.pop_front() {
        let level = distance[i];
        let x = i % width;
        let y = i / width;
        let mut sums = [0.0f32; 4];
        let mut weight_sum = 0.0;
        for ny in y.saturating_sub(3)..=(y + 3).min(height - 1) {
            for nx in x.saturating_sub(3)..=(x + 3).min(width - 1) {
                let sample = ny * width + nx;
                if distance[sample] >= level {
                    continue;
                }
                let dx = x as isize - nx as isize;
                let dy = y as isize - ny as isize;
                let squared = (dx * dx + dy * dy) as f32;
                if squared > 10.0 {
                    continue;
                }
                let w = 1.0 / (squared * squared);
                let bx = nx as isize - dx;
                let by = ny as isize - dy;
                let behind = if bx >= 0 && by >= 0 && bx < width as isize && by < height as isize {
                    let j = by as usize * width + bx as usize;
                    (distance[j] <= distance[sample]).then_some(j)
                } else {
                    None
                };
                for c in 0..4 {
                    let colour = rgba[4 * sample + c] as f32;
                    let slope = behind.map_or(0.0, |j| {
                        (colour - rgba[4 * j + c] as f32).clamp(-12.0, 12.0)
                    });
                    sums[c] += w * (colour + slope);
                }
                weight_sum += w;
            }
        }
        for c in 0..4 {
            rgba[4 * i + c] = (sums[c] / weight_sum).round().clamp(0.0, 255.0) as u8;
        }
        for n in neighbors(i, width, height) {
            if distance[n] == unknown {
                distance[n] = level + 1;
                front.push_back(n);
            }
        }
    }
    true
}

// Search nearby intact rectangles for a translation of the selected object.
// Compare the real border around the object, compensating for gradual changes
// in lighting. Only accept a close match; otherwise continue gradients inwards.
fn matching_texture(pixels: &[u8], mask: &[u8], w: usize, h: usize, mode: u32) -> Option<isize> {
    let (mut left, mut top, mut right, mut bottom) = (w, h, 0, 0);
    let mut border = Vec::new();
    for (i, &p) in mask.iter().enumerate() {
        if p != 0 {
            left = left.min(i % w);
            right = right.max(i % w);
            top = top.min(i / w);
            bottom = bottom.max(i / w);
        } else if neighbors(i, w, h).any(|j| mask[j] != 0) {
            border.push(i);
        }
    }
    if border.len() < 6 {
        return None;
    }
    let sample: Vec<_> = border
        .iter()
        .step_by(border.len().div_ceil(96))
        .copied()
        .collect();
    let (bw, bh) = (right - left + 1, bottom - top + 1);
    // All candidate source rectangles and comparison pixels must be intact.
    // A summed-area table makes testing a rectangle constant-time.
    let stride = w + 1;
    if w.saturating_mul(h) > 12_000_000 {
        return None;
    }
    let mut integral = vec![0u32; stride * (h + 1)];
    for y in 0..h {
        let mut row = 0;
        for x in 0..w {
            row += u32::from(mask[y * w + x] != 0);
            integral[(y + 1) * stride + x + 1] = integral[y * stride + x + 1] + row;
        }
    }
    let best = std::cell::Cell::new(None);
    let mut score = f32::INFINITY;
    let mut consider = |x: usize, y: usize| {
        let a = y * stride + x;
        let b = (y + bh) * stride + x;
        if integral[b + bw] - integral[b] != integral[a + bw] - integral[a] {
            return;
        }
        let dx = x as isize - left as isize;
        let dy = y as isize - top as isize;
        let mut sum = [0i32; 4];
        let mut squares = 0f32;
        for &i in &sample {
            let nx = (i % w) as isize + dx;
            let ny = (i / w) as isize + dy;
            if nx < 0 || ny < 0 || nx >= w as isize || ny >= h as isize {
                return;
            }
            let j = ny as usize * w + nx as usize;
            if mask[j] != 0 {
                return;
            }
            for c in 0..4 {
                let delta = pixels[4 * i + c] as i32 - pixels[4 * j + c] as i32;
                sum[c] += delta;
                squares += (delta * delta) as f32;
            }
        }
        let n = sample.len() as f32;
        let bias = sum.map(|s| s as f32 / n);
        if bias
            .iter()
            .any(|v| v.abs() > if mode == 1 { 65.0 } else { 35.0 })
        {
            return;
        }
        let variance = (squares / n - bias.iter().map(|v| v * v).sum::<f32>()).max(0.0);
        let cost = variance
            + 0.12 * bias.iter().map(|v| v * v).sum::<f32>()
            + 0.001 * (dx.abs() + dy.abs()) as f32;
        if cost < score {
            score = cost;
            best.set(Some((x, y)));
        }
    };
    let nx = w - bw + 1;
    let ny = h - bh + 1;
    let step = ((nx * ny) as f64 / 12000.0).sqrt().ceil().max(1.0) as usize;
    for y in (0..ny).step_by(step) {
        for x in (0..nx).step_by(step) {
            consider(x, y);
        }
    }
    // Refine the coarse search down to a pixel and also try exact axial
    // alignment. The latter is important for bricks, lines and fabric.
    for x in 0..nx {
        consider(x, top);
    }
    for y in 0..ny {
        consider(left, y);
    }
    if let Some((cx, cy)) = best.get() {
        for y in cy.saturating_sub(step)..(cy + step + 1).min(ny) {
            for x in cx.saturating_sub(step)..(cx + step + 1).min(nx) {
                consider(x, y);
            }
        }
    }
    let (x, y) = best.get()?;
    if score > if mode == 1 { 8000.0 } else { 1800.0 } {
        return None;
    }
    let offset = (y * w + x) as isize - (top * w + left) as isize;
    if border.iter().any(|&i| {
        let j = (i as isize + offset) as usize;
        let col = (i % w) as isize + x as isize - left as isize;
        col < 0 || col >= w as isize || j >= mask.len() || mask[j] != 0
    }) {
        return None;
    }
    Some(offset)
}

// Solve the harmonic extension of the colour difference on a pyramid.
// The donor supplies detail while the correction follows local lighting
// around the whole contour, rather than a single mean colour shift.
fn extend(field: &mut [f32], mask: &[u8], w: usize, h: usize) {
    if w.max(h) > 4 {
        let (cw, ch) = (w.div_ceil(2), h.div_ceil(2));
        let mut coarse = vec![0f32; cw * ch];
        let mut covered = vec![1u8; cw * ch];
        for y in 0..ch {
            for x in 0..cw {
                let j = y * cw + x;
                let mut count = 0;
                for yy in 2 * y..(2 * y + 2).min(h) {
                    for xx in 2 * x..(2 * x + 2).min(w) {
                        let i = yy * w + xx;
                        if mask[i] == 0 {
                            coarse[j] += field[i];
                            count += 1;
                        }
                    }
                }
                if count > 0 {
                    covered[j] = 0;
                    coarse[j] /= count as f32;
                }
            }
        }
        extend(&mut coarse, &covered, cw, ch);
        for (i, &m) in mask.iter().enumerate() {
            if m != 0 {
                field[i] = coarse[(i / w / 2) * cw + (i % w / 2)];
            }
        }
    }
    // Alternating Gauss-Seidel passes avoid directional streaks.
    let passes = if w.max(h) < 64 { 32 } else { 8 };
    for k in 0..passes {
        for n in 0..mask.len() {
            let i = if k % 2 == 0 { n } else { mask.len() - 1 - n };
            if mask[i] == 0 {
                continue;
            }
            let mut sum = 0.;
            let mut count = 0;
            for j in neighbors(i, w, h) {
                sum += field[j];
                count += 1;
            }
            field[i] = sum / count as f32;
        }
    }
}

fn heal(pixels: &mut [u8], mask: &[u8], w: usize, h: usize, donor: Option<isize>, mode: u32) {
    let mut field = vec![0f32; mask.len()];
    // When no single intact donor fits, reuse fine local detail instead
    // of extending high-contrast gradient noise into the whole hole.
    let mut grain = Vec::new();
    if donor.is_none() && mode != 2 {
        for (i, &m) in mask.iter().enumerate() {
            if m != 0 || !neighbors(i, w, h).any(|j| mask[j] != 0) {
                continue;
            }
            let mut sample = [0f32; 3];
            let mut count = 0;
            for j in neighbors(i, w, h).filter(|&j| mask[j] == 0) {
                for c in 0..3 {
                    sample[c] += pixels[4 * i + c] as f32 - pixels[4 * j + c] as f32;
                }
                count += 1;
            }
            if count >= 2 {
                let v = sample.map(|s| s / count as f32);
                if v.iter().all(|v| v.abs() < 35.) {
                    grain.push(v);
                }
            }
        }
    }
    let edge: Vec<_> = (0..mask.len())
        .filter(|&i| mask[i] == 0 && neighbors(i, w, h).any(|j| mask[j] != 0))
        .collect();
    for c in 0..4 {
        // Only the contour is a Dirichlet constraint. Outside this ring a
        // translated donor may be out of bounds or overlap the marked object.
        let difference = |i: usize| {
            pixels[4 * i + c] as f32
                - donor.map_or(0., |off| pixels[4 * (i as isize + off) as usize + c] as f32)
        };
        let mean = edge.iter().map(|&i| difference(i)).sum::<f32>() / edge.len() as f32;
        field.fill(mean);
        for &i in &edge {
            field[i] = difference(i);
        }
        extend(&mut field, mask, w, h);
        let mut random = 1234567u32;
        for (i, &m) in mask.iter().enumerate() {
            if m == 0 {
                continue;
            }
            let mut value = field[i];
            if let Some(off) = donor {
                let j = (i as isize + off) as usize;
                value += pixels[4 * j + c] as f32;
            } else if c < 3 && !grain.is_empty() {
                random ^= random << 13;
                random ^= random >> 17;
                random ^= random << 5;
                value +=
                    grain[random as usize % grain.len()][c] * if mode == 1 { 0.92 } else { 0.55 };
            }
            pixels[4 * i + c] = value.round().clamp(0., 255.) as u8;
        }
    }
}

fn neighbors(i: usize, width: usize, height: usize) -> impl Iterator<Item = usize> {
    let x = i % width;
    let y = i / width;
    [
        (x > 0).then(|| i - 1),
        (x + 1 < width).then(|| i + 1),
        (y > 0).then(|| i - width),
        (y + 1 < height).then(|| i + width),
    ]
    .into_iter()
    .flatten()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn repairs_aligned_gradient_up_to_the_image_edge() {
        let w = 64;
        let h = 36;
        let expected: Vec<u8> = (0..w * h)
            .flat_map(|i| [45 + (i % w) as u8, 87, 120, 200])
            .collect();
        let mut pixels = expected.clone();
        let mut mask = vec![0; w * h];
        for y in 0..23 {
            for x in 22..40 {
                let i = y * w + x;
                pixels[4 * i..4 * i + 4].fill(255);
                mask[i] = 255;
            }
        }
        assert!(restore(&mut pixels, &mask, w, h));
        for (i, (&a, &b)) in pixels.iter().zip(&expected).enumerate() {
            assert!(a.abs_diff(b) <= if mask[i / 4] == 0 { 0 } else { 3 });
        }
    }
    #[test]
    fn full_mask_has_no_background() {
        let mut pixels = vec![127; 24];
        assert!(!restore(&mut pixels, &[255; 6], 2, 3));
        assert_eq!(pixels, vec![127; 24]);
    }

    #[test]
    fn continues_stripes_through_removed_object() {
        let (w, h) = (88, 48);
        let background: Vec<u8> = (0..w * h)
            .flat_map(|i| {
                let value = if (i % w / 3 + i / w / 4) % 2 == 0 {
                    40
                } else {
                    200
                };
                [value, 70, 110, 255]
            })
            .collect();
        let mut image = background.clone();
        let mut mask = vec![0; w * h];
        for y in 12..28 {
            for x in 32..49 {
                let i = y * w + x;
                mask[i] = 1;
                image[4 * i..4 * i + 4].fill(255);
            }
        }
        assert!(restore(&mut image, &mask, w, h));
        assert_eq!(image, background);
    }

    #[test]
    fn texture_and_smooth_preserve_every_unmarked_pixel() {
        let (w, h) = (144, 120);
        let mut mask = vec![0; w * h];
        let mut original = Vec::new();
        for (i, m) in mask.iter_mut().enumerate() {
            let (x, y) = (i % w, i / w);
            original.extend([
                if (x / 4 + y / 3) % 2 == 0 { 80 } else { 160 },
                100,
                60,
                255,
            ]);
            if (60..85).contains(&x) && (46..70).contains(&y) {
                *m = 255;
            }
        }
        for mode in [0, 1, 2] {
            let mut image = original.clone();
            for (p, &m) in image.chunks_mut(4).zip(mask.iter()) {
                if m != 0 {
                    p.copy_from_slice(&[255, 0, 0, 255]);
                }
            }
            assert!(restore_mode(&mut image, &mask, w, h, mode));
            for (i, p) in image.chunks(4).enumerate() {
                if mask[i] == 0 || mode != 2 {
                    assert_eq!(p, &original[4 * i..4 * i + 4]);
                } else {
                    assert!((80..=160).contains(&p[0]));
                    assert_eq!(&p[1..], &[100, 60, 255]);
                }
            }
        }
    }
}
