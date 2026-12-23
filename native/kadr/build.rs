use std::env;
use std::fs;
use std::path::PathBuf;

fn word(output: &mut Vec<u8>, value: u16) { output.extend(value.to_le_bytes()); }
fn dword(output: &mut Vec<u8>, value: u32) { output.extend(value.to_le_bytes()); }
fn get32(input: &[u8], offset: usize) -> usize {
    u32::from_le_bytes(input[offset..offset + 4].try_into().unwrap()) as usize
}

fn resource(output: &mut Vec<u8>, kind: u16, id: u16, flags: u16, data: &[u8]) {
    dword(output, data.len() as u32);
    dword(output, 32);
    for value in [0xffff, kind, 0xffff, id] { word(output, value); }
    dword(output, 0);
    word(output, flags);
    word(output, 0);
    dword(output, 0);
    dword(output, 0);
    output.extend(data);
    output.resize((output.len() + 3) & !3, 0);
}

fn main() {
    println!("cargo:rerun-if-changed=assets/kadr.ico");
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") { return; }
    let icon = include_bytes!("assets/kadr.ico");
    let count = u16::from_le_bytes([icon[4], icon[5]]);
    let mut group = icon[..6].to_vec();
    let mut resources = Vec::new();
    resource(&mut resources, 0, 0, 0, &[]);
    for i in 0..count {
        let entry = 6 + 16 * i as usize;
        let at = get32(icon, entry + 12);
        let size = get32(icon, entry + 8);
        group.extend(&icon[entry..entry + 12]);
        word(&mut group, i + 2);
        resource(&mut resources, 3, i + 2, 0x1010, &icon[at..at + size]);
    }
    resource(&mut resources, 14, 1, 0x1030, &group);
    let object = PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("kadr.res");
    fs::write(&object, resources).expect("write Windows icon resources");
    println!("cargo:rustc-link-arg-bin=Kadr={}", object.display());
}
