//! Hash the same open file handles that protect the original and its duplicate.
use sha2::{Digest, Sha256};
use std::{
    ffi::c_void,
    fs::File,
    io::{self, Read},
    mem::ManuallyDrop,
    os::windows::io::FromRawHandle,
};

enum Comparison {
    Digest([u8; 32]),
    Different,
    Cancelled,
}

fn inspect(
    reader: &mut impl Read,
    mut other: Option<&mut dyn Read>,
    ready: impl Fn() -> bool,
) -> io::Result<Comparison> {
    let mut block = vec![0; 1024 * 1024];
    let mut duplicate = vec![0; if other.is_some() { block.len() } else { 0 }];
    let mut hash = Sha256::new();
    loop {
        if !ready() {
            return Ok(Comparison::Cancelled);
        }
        let count = reader.read(&mut block)?;
        if count == 0 {
            if let Some(rhs) = other.as_mut() {
                if rhs.read(&mut duplicate[..1])? != 0 {
                    return Ok(Comparison::Different);
                }
            }
            return Ok(Comparison::Digest(hash.finalize().into()));
        }
        if let Some(rhs) = other.as_mut() {
            let expected = &mut duplicate[..count];
            if let Err(e) = rhs.read_exact(expected) {
                if e.kind() == io::ErrorKind::UnexpectedEof {
                    return Ok(Comparison::Different);
                }
                return Err(e);
            }
            if block[..count] != *expected {
                return Ok(Comparison::Different);
            }
        }
        hash.update(&block[..count]);
    }
}

/// Both input handles are borrowed and start at byte zero. Output holds 32 bytes.
#[no_mangle]
pub unsafe extern "C" fn digest_locked(
    source: *mut c_void,
    other: *mut c_void,
    output: *mut u8,
    ready: extern "C" fn() -> i32,
) -> i32 {
    if source.is_null() || output.is_null() {
        return 87;
    }
    let mut input = ManuallyDrop::new(File::from_raw_handle(source));
    let mut second = (!other.is_null()).then(|| ManuallyDrop::new(File::from_raw_handle(other)));
    match inspect(
        &mut *input,
        second.as_mut().map(|file| &mut **file as &mut dyn Read),
        || ready() != 0,
    ) {
        Ok(Comparison::Digest(bytes)) => {
            std::ptr::copy_nonoverlapping(bytes.as_ptr(), output, 32);
            0
        }
        Ok(Comparison::Different) => -1,
        Ok(Comparison::Cancelled) => -2,
        Err(e) => e.raw_os_error().unwrap_or(1),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn compares_length_content_and_cancellation() {
        let first = b"abc";
        for other in [b"ab".as_slice(), b"abcd", b"abd"] {
            assert!(matches!(
                inspect(&mut first.as_slice(), Some(&mut &other[..]), || true).unwrap(),
                Comparison::Different
            ));
        }
        let expected: [u8; 32] = Sha256::digest(first).into();
        assert!(
            matches!(inspect(&mut first.as_slice(),Some(&mut first.as_slice()),||true).unwrap(),Comparison::Digest(bytes) if bytes==expected)
        );
        assert!(matches!(
            inspect(&mut first.as_slice(), None, || false).unwrap(),
            Comparison::Cancelled
        ));
    }
}
