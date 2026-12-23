use chrono::NaiveDateTime;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::Violations;

use crate::entity::file;

/// Java `FileConfigSaveReqVO`。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct FileConfigSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub storage: Option<i32>,
    #[schema(required = true, value_type = Object)]
    #[serde(default, deserialize_with = "config_map")]
    pub config: Option<serde_json::Map<String, serde_json::Value>>,
    pub remark: Option<String>,
}

/// `Map<String, Object> config`：不经 `Option` 绑定，空串按 Jackson 报 `InvalidFormatException`
/// （`Option<Map>` 会把空串当 null，变成“存储配置不能为空”）。
fn config_map<'de, D: serde::Deserializer<'de>>(
    deserializer: D,
) -> Result<Option<serde_json::Map<String, serde_json::Value>>, D::Error> {
    struct Visit;
    impl<'de> serde::de::Visitor<'de> for Visit {
        type Value = Option<serde_json::Map<String, serde_json::Value>>;

        fn expecting(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            f.write_str("a JSON object")
        }

        fn visit_map<A: serde::de::MapAccess<'de>>(
            self,
            mut access: A,
        ) -> Result<Self::Value, A::Error> {
            let mut map = serde_json::Map::new();
            while let Some((key, value)) = access.next_entry::<String, serde_json::Value>()? {
                map.insert(key, value);
            }
            Ok(Some(map))
        }

        fn visit_unit<E>(self) -> Result<Self::Value, E> {
            Ok(None)
        }

        fn visit_none<E>(self) -> Result<Self::Value, E> {
            Ok(None)
        }
    }
    deserializer.deserialize_map(Visit)
}

impl Validate for FileConfigSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("name", self.name.is_some(), "配置名不能为空")
            .check("storage", self.storage.is_some(), "存储器不能为空")
            .check("config", self.config.is_some(), "存储配置不能为空");
        v.finish()
    }
}

/// Java `FileConfigRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct FileConfigRespVo {
    pub id: JsonLong,
    pub name: String,
    pub storage: i32,
    pub master: bool,
    #[schema(value_type = Object)]
    pub config: serde_json::Value,
    pub remark: Option<String>,
    pub create_time: JsonDateTime,
}

pub(super) struct FileConfigPageQuery {
    pub name: Option<String>,
    pub storage: Option<i32>,
    pub create_time: [Option<NaiveDateTime>; 2],
}

/// Java `FileCreateReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct FileCreateReqVo {
    #[schema(required = true)]
    pub config_id: Option<i64>,
    #[schema(required = true)]
    pub path: Option<String>,
    #[schema(required = true)]
    pub name: Option<String>,
    #[schema(required = true)]
    pub url: Option<String>,
    // `type` 由服务端按文件名重新识别，请求里的值不使用
    pub size: Option<i64>,
}

impl Validate for FileCreateReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("configId", self.config_id.is_some(), "文件配置编号不能为空")
            .check("path", self.path.is_some(), "文件路径不能为空")
            .check("name", self.name.is_some(), "原文件名不能为空")
            .check("url", self.url.is_some(), "文件 URL不能为空");
        v.finish()
    }
}

/// Java `FileRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct FileRespVo {
    pub id: JsonLong,
    pub config_id: Option<JsonLong>,
    pub path: String,
    pub name: Option<String>,
    pub url: String,
    pub r#type: Option<String>,
    pub size: i64,
    pub create_time: JsonDateTime,
}

impl From<file::Model> for FileRespVo {
    fn from(m: file::Model) -> Self {
        Self {
            id: JsonLong(m.id),
            config_id: m.config_id.map(JsonLong),
            path: m.path,
            name: m.name,
            url: m.url,
            r#type: m.r#type,
            size: m.size.into(),
            create_time: JsonDateTime(m.create_time),
        }
    }
}

#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(super) struct FilePresignedUrlRespVo {
    pub config_id: JsonLong,
    pub upload_url: String,
    pub url: String,
    pub path: String,
}

pub(super) struct FilePageQuery {
    pub path: Option<String>,
    pub r#type: Option<String>,
    pub create_time: [Option<NaiveDateTime>; 2],
}
