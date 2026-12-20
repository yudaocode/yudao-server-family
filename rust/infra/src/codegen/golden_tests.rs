//! 与 Java 实际输出逐文件比对。
//!
//! `tests/fixtures/codegen/fixtures.json` 是夹具（单表、App 场景、DO/导入/单测开关、树表、三种主子表、单独子表、
//! 类名等于模块名、主子表类名/属性名冲突、8 种数据库），`golden.json` 是用 Java `CodegenEngine`
//! （基线 9be291b8 的编译产物与模板）对同一夹具按 10 种前端类型生成的结果：每个文件的路径与内容的
//! SHA-256，或业务异常的错误码与文案。设置环境变量 `CODEGEN_GOLDEN_DUMP=<文件>` 时把 Rust 的完整
//! 输出写成 JSON，便于与 Java 原文对比。

use serde::Deserialize;
use serde_json::{Value as Json, json};
use sha2::{Digest, Sha256};

use super::engine::generator::{
    CodegenBackend, CodegenSettings, GenerateError, GenerateInput, execute,
};
use super::engine::rust::SourceTypes;
use super::meta::model::{ColumnData, TableData};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Fixtures {
    cases: Vec<Case>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Case {
    name: String,
    table: TableData,
    columns: Vec<ColumnData>,
    #[serde(default)]
    sub_tables: Vec<TableData>,
    #[serde(default)]
    sub_columns_list: Vec<Vec<ColumnData>>,
    front_types: Vec<i32>,
    #[serde(default)]
    db_type: Option<String>,
    #[serde(default)]
    props: Props,
}

#[derive(Deserialize, Default)]
#[serde(rename_all = "camelCase")]
struct Props {
    vo_type: Option<i32>,
    delete_batch_enable: Option<bool>,
    unit_test_enable: Option<bool>,
    import_enable: Option<bool>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Expected {
    case: String,
    front_type: i32,
    files: Option<Vec<(String, String)>>,
    error: Option<ExpectedError>,
}

#[derive(Deserialize)]
struct ExpectedError {
    code: Option<i32>,
    message: String,
}

fn db_type_name(name: &str) -> &'static str {
    match name {
        "MYSQL" => "MYSQL",
        "POSTGRE_SQL" => "POSTGRE_SQL",
        "ORACLE" => "ORACLE",
        "SQL_SERVER" => "SQL_SERVER",
        "DM" => "DM",
        "KINGBASE_ES" => "KINGBASE_ES",
        "OCEAN_BASE" => "OCEAN_BASE",
        "OSCAR" => "OSCAR",
        "H2" => "H2",
        other => panic!("夹具里未知的数据库类型 {other}"),
    }
}

fn sha256(text: &str) -> String {
    hex::encode(Sha256::digest(text.as_bytes()))
}

#[test]
fn generated_code_matches_java() {
    let fixtures: Fixtures = serde_json::from_str(include_str!(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/codegen/fixtures.json"
    )))
    .unwrap();
    let expected: Vec<Expected> = serde_json::from_str(include_str!(concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/fixtures/codegen/golden.json"
    )))
    .unwrap();
    let mut dump = Vec::new();
    let mut failures = Vec::new();
    let mut checked_files = 0;
    let mut index = 0;
    for case in &fixtures.cases {
        let settings = CodegenSettings {
            // 对照 Java 原版输出
            backend: CodegenBackend::Java,
            vo_type: case.props.vo_type.unwrap_or(10),
            delete_batch_enable: case.props.delete_batch_enable.unwrap_or(true),
            unit_test_enable: case.props.unit_test_enable.unwrap_or(false),
            import_enable: case.props.import_enable.unwrap_or(false),
            ..CodegenSettings::default()
        };
        for &front_type in &case.front_types {
            let want = &expected[index];
            index += 1;
            assert_eq!(
                (want.case.as_str(), want.front_type),
                (case.name.as_str(), front_type)
            );
            let mut table = case.table.clone();
            table.front_type = Some(front_type);
            let input = GenerateInput {
                db_type: db_type_name(case.db_type.as_deref().unwrap_or("MYSQL")),
                table: &table,
                columns: &case.columns,
                sub_tables: &case.sub_tables,
                sub_columns_list: &case.sub_columns_list,
                source_types: &SourceTypes::Unchecked,
            };
            let label = format!("{}#{front_type}", case.name);
            match (execute(&settings, &input), &want.files, &want.error) {
                (Ok(files), Some(want_files), _) => {
                    dump.push(json!({
                        "case": case.name, "frontType": front_type,
                        "files": files.iter().map(|(path, code)| json!({"filePath": path, "code": code})).collect::<Vec<Json>>(),
                    }));
                    let got_paths: Vec<&str> =
                        files.iter().map(|(path, _)| path.as_str()).collect();
                    let want_paths: Vec<&str> =
                        want_files.iter().map(|(path, _)| path.as_str()).collect();
                    if got_paths != want_paths {
                        failures.push(format!(
                            "{label}: 文件清单不同\n  rust: {got_paths:?}\n  java: {want_paths:?}"
                        ));
                        continue;
                    }
                    for ((path, code), (_, want_hash)) in files.iter().zip(want_files) {
                        checked_files += 1;
                        if &sha256(code) != want_hash {
                            failures.push(format!("{label}: {path} 内容不同"));
                        }
                    }
                }
                (Err(GenerateError::Service(code, arg)), _, Some(want_error)) => {
                    let message = code.msg.replacen("{}", &arg, 1);
                    if Some(code.code) != want_error.code || message != want_error.message {
                        failures.push(format!(
                            "{label}: 错误不同 {} {message} / {:?} {}",
                            code.code, want_error.code, want_error.message
                        ));
                    }
                }
                (got, _, _) => failures.push(format!(
                    "{label}: 结果类型不同，rust={:?}",
                    got.map(|files| files.len())
                )),
            }
        }
    }
    assert_eq!(index, expected.len());
    if let Ok(path) = std::env::var("CODEGEN_GOLDEN_DUMP") {
        std::fs::write(path, serde_json::to_string(&dump).unwrap()).unwrap();
    }
    assert!(
        failures.is_empty(),
        "{} 处不同（已比对 {checked_files} 个文件）：\n{}",
        failures.len(),
        failures.join("\n")
    );
    assert_eq!(checked_files, 1532);
}
