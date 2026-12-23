//! Direct box filtering of the common 4K and 1080p YUV planes into 720p.
//! Filtering NV12 chroma as pairs avoids splitting, resizing and rejoining U/V.

fn resize<const STEP: usize, const HD: bool>(
    src: &[u8],
    stride: usize,
    dst: &mut [u8],
    pitch: usize,
    width: usize,
    height: usize,
) {
    for y in 0..height {
        let row = if HD {
            (y / 2 * 3 + y % 2) * stride
        } else {
            y * 3 * stride
        };
        let out = &mut dst[y * pitch..y * pitch + width * STEP];
        let a = &src[row..row + stride];
        let b = &src[row + stride..row + 2 * stride];
        let c = if HD {
            b
        } else {
            &src[row + 2 * stride..row + 3 * stride]
        };
        if !HD {
            // Fixed chunks let LLVM eliminate the per-sample bounds checks.
            let len = 3 * STEP;
            for (((pixel, top), middle), bottom) in out
                .chunks_exact_mut(STEP)
                .zip(a.chunks_exact(len))
                .zip(b.chunks_exact(len))
                .zip(c.chunks_exact(len))
            {
                for (i, sample) in pixel.iter_mut().enumerate() {
                    let sum = |p: &[u8]| p[i] as u16 + p[i + STEP] as u16 + p[i + 2 * STEP] as u16;
                    *sample = ((sum(top) + sum(middle) + sum(bottom) + 4) / 9) as u8;
                }
            }
            continue;
        }
        let wy = 2 - (y % 2) as u16;
        for (x, pixel) in out.chunks_exact_mut(STEP).enumerate() {
            let at = (x / 2 * 3 + x % 2) * STEP;
            for (i, sample) in pixel.iter_mut().enumerate() {
                let col = at + i;
                let sum = |line: &[u8]| {
                    let wx = 2 - (x % 2) as u16;
                    line[col] as u16 * wx + line[col + STEP] as u16 * (3 - wx)
                };
                let value = sum(a) * wy + sum(b) * (3 - wy);
                *sample = ((value + 4) / 9) as u8;
            }
        }
    }
}

/// # Safety
/// Caller provides non-overlapping mapped planes of at least the declared lengths.
#[no_mangle]
pub unsafe extern "C" fn preview_plane(
    input: *const u8,
    input_len: usize,
    stride: usize,
    output: *mut u8,
    output_len: usize,
    pitch: usize,
    width: usize,
    height: usize,
    step: usize,
    divisor: usize,
) -> bool {
    if input.is_null()
        || output.is_null()
        || !(1..=2).contains(&divisor)
        || !(1..=2).contains(&step)
        || !(2..=1280).contains(&width)
        || !(2..=1280).contains(&height)
        || width % divisor != 0
        || height % divisor != 0
        || stride < width * step * 3 / divisor
        || pitch < width * step
        || stride > 65536
        || pitch > 65536
    {
        return false;
    }
    let bytes = height * 3 / divisor * stride;
    if input_len < bytes || output_len < height * pitch {
        return false;
    }
    let src = std::slice::from_raw_parts(input, bytes);
    let dst = std::slice::from_raw_parts_mut(output, height * pitch);
    match (step, divisor) {
        (1, 1) => resize::<1, false>(src, stride, dst, pitch, width, height),
        (2, 1) => resize::<2, false>(src, stride, dst, pitch, width, height),
        (1, 2) => resize::<1, true>(src, stride, dst, pitch, width, height),
        _ => resize::<2, true>(src, stride, dst, pitch, width, height),
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn interleaved_chroma_and_stride() {
        let row = [9, 60, 18, 90, 27, 120, 0, 0];
        let input = row.repeat(3);
        let mut output = [0; 12];
        resize::<2, true>(&input, 8, &mut output, 6, 2, 2);
        assert_eq!(output, [12, 70, 24, 110, 0, 0, 12, 70, 24, 110, 0, 0]);
        let input = row.repeat(6);
        resize::<2, false>(&input, 8, &mut output, 6, 1, 2);
        assert_eq!(&output[..2], &[18, 90]);
    }
}
