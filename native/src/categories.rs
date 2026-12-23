//! Decide the file operation before any directory or file is modified.
use serde_json::{json, Value};
use std::{collections::HashSet, ffi::c_char};

fn plan(input: &Value) -> Option<Value> {
    let entries = input["categories"].as_array()?;
    let selected = input["selected"].as_array()?;
    let mut tags = Vec::new();
    let mut skipped = Vec::new();
    let mut unique = HashSet::new();
    let mut existing = HashSet::new();
    let mut prefixes: Vec<_> = entries
        .iter()
        .filter_map(|c| c["key"].as_str())
        .filter(|s| !s.is_empty())
        .collect();
    prefixes.sort_by_key(|s| std::cmp::Reverse(s.len()));
    let mut rest = input["stem"].as_str()?;
    while let Some((matched, tail)) = prefixes.iter().find_map(|&prefix| {
        rest.strip_prefix(prefix).and_then(|tail| {
            if tail.is_empty() {
                Some((prefix, ""))
            } else {
                tail.strip_prefix('_').map(|t| (prefix, t))
            }
        })
    }) {
        existing.insert(matched);
        rest = tail;
    }
    let mut action = None;
    let mut destination = "";
    let mut dest_key = "";
    for chosen in selected {
        let name = chosen.as_str()?;
        let Some(category) = entries.iter().find(|c| c["name"].as_str() == Some(name)) else {
            continue;
        };
        let (kind, key, dest) = (
            category["action"].as_str()?,
            category["key"].as_str()?,
            category["destination_key"].as_str()?,
        );
        if let Some(a) = action {
            if a != kind || dest != dest_key {
                return Some(json!({"kind":"conflict"}));
            }
        } else {
            action = Some(kind);
            dest_key = dest;
            destination = category["destination"].as_str()?;
        }
        let tag = category["tag"].as_str()?;
        if key.is_empty() {
            continue;
        }
        if existing.contains(key) {
            skipped.push(tag);
        } else if unique.insert(key) {
            tags.push(tag);
        }
    }
    let Some(mut kind) = action else {
        return Some(json!({"kind":"none"}));
    };
    let ext = input["extension"].as_str()?;
    let suffix = match ext {
        ".mov" => Some(".mp4"),
        ".heic" | ".heif" => Some(".jpg"),
        _ => None,
    };
    if tags.is_empty() {
        kind = match kind {
            "rename_move" => "move",
            "rename_copy" => "copy",
            "rename" if suffix.is_none() => "skip",
            other => other,
        };
    }
    Some(
        json!({"kind":kind, "destination":destination, "tags":tags, "skipped":skipped, "suffix":suffix}),
    )
}

/// Input and output are UTF-8 JSON; the returned allocation is freed by free_plan.
#[no_mangle]
pub unsafe extern "C" fn category_plan(input: *const c_char) -> *mut c_char {
    crate::json_call(input, |value| plan(&value))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn recognizes_longest_prefix_and_still_changes_container_extension() {
        let cat = |name: &str| json!({"name":name,"tag":name,"key":name.to_lowercase(),"action":"rename","destination":"","destination_key":""});
        let args = json!({"categories":[cat("A"),cat("A_B"),cat("Фото")],"selected":["A_B","Фото","Фото"],"stem":"a_b_img","extension":".mov"});
        let result = plan(&args).unwrap();
        assert_eq!(result["skipped"], json!(["A_B"]));
        assert_eq!(result["tags"], json!(["Фото"]));
        assert_eq!(result["suffix"], ".mp4");
    }
}
