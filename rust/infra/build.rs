//! 把 `resources/codegen` 下的代码生成模板编进二进制：生成 `(classpath 路径, 内容)` 列表。

use std::path::{Path, PathBuf};
use std::{env, fs};

fn collect(dir: &Path, out: &mut Vec<PathBuf>) {
    let entries =
        fs::read_dir(dir).unwrap_or_else(|error| panic!("读取 {}：{error}", dir.display()));
    for entry in entries {
        let path = entry.expect("目录项").path();
        if path.is_dir() {
            collect(&path, out);
        } else if path.extension().is_some_and(|ext| ext == "vm") {
            out.push(path);
        }
    }
}

fn main() {
    let manifest = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let resources = manifest.join("resources");
    let root = resources.join("codegen");
    println!("cargo:rerun-if-changed={}", root.display());
    let mut files = Vec::new();
    collect(&root, &mut files);
    files.sort();
    let mut code = String::from("pub(super) static TEMPLATES: &[(&str, &str)] = &[\n");
    for file in &files {
        let relative = file
            .strip_prefix(&resources)
            .expect("模板在 resources 下")
            .components()
            .map(|part| part.as_os_str().to_string_lossy().into_owned())
            .collect::<Vec<_>>()
            .join("/");
        code.push_str(&format!(
            "    ({relative:?}, include_str!({:?})),\n",
            file.display().to_string()
        ));
    }
    code.push_str("];\n");
    let out = PathBuf::from(env::var("OUT_DIR").expect("OUT_DIR")).join("codegen_templates.rs");
    fs::write(out, code).expect("写入模板清单");
}
