//! Shared theme catalog used by the native shell and the embedded editor.
use std::{fs, path::Path};

pub fn themes() -> impl Iterator<Item = (&'static str, &'static str, bool, [u32; 11])> {
    include_str!("workspace-palettes.tsv").lines().map(|line| {
        let mut fields = line.split('\t');
        let id = fields.next().unwrap();
        let name = fields.next().unwrap();
        let colors = std::array::from_fn(|_| {
            let rgb =
                u32::from_str_radix(fields.next().unwrap().trim_start_matches('#'), 16).unwrap();
            ((rgb & 0xff) << 16) | (rgb & 0xff00) | (rgb >> 16)
        });
        (id, name, id.ends_with("_dark"), colors)
    })
}

pub fn read(path: &Path) -> Option<String> {
    let contents = fs::read_to_string(path).ok()?;
    let id = contents.trim();
    themes()
        .any(|(key, _, _, _)| key == id)
        .then(|| id.to_owned())
}
