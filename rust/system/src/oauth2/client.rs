//! OAuth2 客户端，对应 Java `OAuth2ClientServiceImpl`、`OAuth2ClientMapper`。
//!
//! `system_oauth2_client` 是忽略租户的表。Java 以 `oauth_client:{clientId}` 缓存 1 小时（增删改时整体清空）；
//! 这里每次查库，修改立即生效。

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::{self, Set},
    ColumnTrait, ConnectionTrait, DatabaseBackend, EntityTrait, QueryFilter, QueryOrder,
};
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::db::{mark_deleted, not_deleted, request_id, select_one};
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::dto::OAuth2ClientSaveReqVo;
use crate::entity::oauth2_client::{ActiveModel, Column, Entity, Model};
use crate::enums::error_code::{
    OAUTH2_CLIENT_DISABLE, OAUTH2_CLIENT_EXISTS, OAUTH2_CLIENT_NOT_EXISTS,
};

/// 默认客户端编号，对应 Java `OAuth2ClientConstants.CLIENT_ID_DEFAULT`。
pub(crate) const CLIENT_ID_DEFAULT: &str = "default";

fn alive() -> sea_orm::Select<Entity> {
    Entity::find().filter(not_deleted(Entity))
}

/// Java `validOAuthClientFromCache`（单参数版本）。
pub(crate) async fn valid_client<C: ConnectionTrait>(db: &C, client_id: &str) -> Result<Model> {
    let client = alive()
        .filter(Column::ClientId.eq(client_id))
        .one(db)
        .await?
        .ok_or_else(|| Error::service(OAUTH2_CLIENT_NOT_EXISTS))?;
    if client.status == common_status::DISABLE {
        return Err(Error::service(OAUTH2_CLIENT_DISABLE));
    }
    Ok(client)
}

/// Java `createOAuth2Client`：`client_id` 唯一；请求里的 `id` 按 `db::request_id` 写入；null 字段不写（列取默认值）。
pub(super) async fn create_oauth2_client<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: OAuth2ClientSaveReqVo,
) -> Result<i64> {
    let client_id = req.client_id.clone().unwrap_or_default();
    validate_client_id_exists(db, None, &client_id).await?;
    let now = yudao_framework::common::util::time::now();
    let model = ActiveModel {
        id: request_id(db.get_database_backend(), req.id),
        client_id: Set(client_id),
        secret: Set(req.secret.unwrap_or_default()),
        name: Set(req.name.unwrap_or_default()),
        logo: Set(req.logo.unwrap_or_default()),
        description: optional(req.description.map(Some)),
        status: Set(status_column(
            db.get_database_backend(),
            req.status.unwrap_or_default(),
        )?),
        access_token_validity_seconds: Set(req.access_token_validity_seconds.unwrap_or_default()),
        refresh_token_validity_seconds: Set(req.refresh_token_validity_seconds.unwrap_or_default()),
        redirect_uris: Set(write_string_list(&req.redirect_uris.unwrap_or_default())),
        authorized_grant_types: Set(write_string_list(
            &req.authorized_grant_types.unwrap_or_default(),
        )),
        scopes: optional(req.scopes.map(|list| Some(write_string_list(&list)))),
        auto_approve_scopes: optional(
            req.auto_approve_scopes
                .map(|list| Some(write_string_list(&list))),
        ),
        authorities: optional(req.authorities.map(|list| Some(write_string_list(&list)))),
        resource_ids: optional(req.resource_ids.map(|list| Some(write_string_list(&list)))),
        additional_information: optional(req.additional_information.map(Some)),
        creator: Set(operator.clone()),
        create_time: Set(now),
        updater: Set(operator),
        update_time: Set(now),
    };
    Ok(yudao_framework::db::insert(db, model)
        .await?
        .exec_with_returning(db)
        .await?
        .id)
}

/// Java `updateOAuth2Client`：先校验存在（编号为空同样报不存在），再校验 `client_id` 未被占用；
/// `updateById` 只写非 null 字段。
pub(super) async fn update_oauth2_client<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: OAuth2ClientSaveReqVo,
) -> Result<()> {
    let id = validate_oauth2_client_exists(db, req.id).await?;
    let client_id = req.client_id.clone().unwrap_or_default();
    validate_client_id_exists(db, Some(id), &client_id).await?;
    let mut columns: Vec<(Column, sea_orm::Value)> = vec![(Column::ClientId, client_id.into())];
    let mut text = |column: Column, value: Option<String>| {
        if let Some(value) = value {
            columns.push((column, value.into()));
        }
    };
    text(Column::Secret, req.secret);
    text(Column::Name, req.name);
    text(Column::Logo, req.logo);
    text(Column::Description, req.description);
    text(Column::AdditionalInformation, req.additional_information);
    for (column, list) in [
        (Column::RedirectUris, req.redirect_uris),
        (Column::AuthorizedGrantTypes, req.authorized_grant_types),
        (Column::Scopes, req.scopes),
        (Column::AutoApproveScopes, req.auto_approve_scopes),
        (Column::Authorities, req.authorities),
        (Column::ResourceIds, req.resource_ids),
    ] {
        text(column, list.map(|list| write_string_list(&list)));
    }
    if let Some(status) = req.status {
        columns.push((
            Column::Status,
            status_column(db.get_database_backend(), status)?.into(),
        ));
    }
    for (column, seconds) in [
        (
            Column::AccessTokenValiditySeconds,
            req.access_token_validity_seconds,
        ),
        (
            Column::RefreshTokenValiditySeconds,
            req.refresh_token_validity_seconds,
        ),
    ] {
        if let Some(seconds) = seconds {
            columns.push((column, seconds.into()));
        }
    }
    let mut update = Entity::update_many()
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    for (column, value) in columns {
        update = update.col_expr(column, Expr::value(value));
    }
    update
        .filter(Column::Id.eq(id))
        .filter(not_deleted(Entity))
        .exec(db)
        .await?;
    Ok(())
}

/// Java `deleteOAuth2Client`：校验存在后逻辑删除。
pub(super) async fn delete_oauth2_client<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    validate_oauth2_client_exists(db, Some(id)).await?;
    delete_by_ids(db, operator, &[id]).await
}

/// Java `deleteOAuth2ClientList`：不校验存在。
pub(super) async fn delete_oauth2_client_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    delete_by_ids(db, operator, ids).await
}

/// MyBatis-Plus `deleteById`/`deleteByIds`（3.5.18.1，`useFill` 默认开）：`BaseDO` 的 `updater`、`update_time`
/// 有更新填充，逻辑删除时一并写入删除人与时间。
async fn delete_by_ids<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted(Entity::update_many())
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        )
        .filter(Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_oauth2_client<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<Model>> {
    Ok(alive().filter(Column::Id.eq(id)).one(db).await?)
}

/// Java `OAuth2ClientMapper#selectPage`：`name LIKE`（有非空白字符时）、`status =`，`ORDER BY id DESC`。
pub(super) async fn get_oauth2_client_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    name: Option<&str>,
    status: Option<i32>,
) -> Result<PageResult<Model>> {
    let mut select = alive();
    if let Some(name) = name.filter(|name| has_text(name)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = status {
        select = select.filter(Column::Status.eq(status));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// 返回校验通过的编号。Java `selectById(null)` 查不到行，同样报不存在。
async fn validate_oauth2_client_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<i64> {
    let Some(id) = id else {
        return Err(Error::service(OAUTH2_CLIENT_NOT_EXISTS));
    };
    match get_oauth2_client(db, id).await? {
        Some(_) => Ok(id),
        None => Err(Error::service(OAUTH2_CLIENT_NOT_EXISTS)),
    }
}

/// Java `validateClientIdExists`：`selectOne(client_id = ?)`，多于一行为系统异常。
async fn validate_client_id_exists<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    client_id: &str,
) -> Result<()> {
    let Some(client) = select_one(alive().filter(Column::ClientId.eq(client_id)), db).await? else {
        return Ok(());
    };
    if id != Some(client.id) {
        return Err(Error::service(OAUTH2_CLIENT_EXISTS));
    }
    Ok(())
}

/// `status` 列：MySQL 为有符号 `tinyint`（-128～127），PostgreSQL 为 `int2`（-32768～32767）。Java 把 `Integer`
/// 原样交给数据库，超出当前库的列范围时由数据库拒绝（MySQL 为严格模式，8.x 默认开启），落到全局异常处理返回系统
/// 异常（500）且不落库。这里按当前库的列范围在写库前报同样的系统异常，不把 `i32` 截断回绕成别的值写进去。
fn status_column(backend: DatabaseBackend, status: i32) -> Result<i16> {
    let column = match backend {
        DatabaseBackend::MySql => i8::try_from(status).map(i16::from).ok(),
        _ => i16::try_from(status).ok(),
    };
    column.ok_or_else(|| Error::internal(format!("OAuth2 客户端状态超出列范围：{status}")))
}

/// 插入时 null 字段不写，列取默认值（MyBatis-Plus 默认 `NOT_NULL` 插入策略）。
fn optional<T>(value: Option<T>) -> ActiveValue<T>
where
    T: Into<sea_orm::Value>,
{
    value.map_or(ActiveValue::NotSet, Set)
}

/// Spring `StringUtils.hasText`（`LambdaQueryWrapperX#likeIfPresent`）：含有 `Character.isWhitespace` 以外的字符。
pub(super) fn has_text(text: &str) -> bool {
    text.chars().any(|c| !is_java_whitespace(c))
}

/// Java `Character.isWhitespace`：Zs、Zl、Zp 中除不换行空格（U+00A0、U+2007、U+202F）外的字符，加 U+0009–U+000D、U+001C–U+001F。
fn is_java_whitespace(c: char) -> bool {
    matches!(
        c,
        '\t'..='\r'
            | '\u{1c}'..='\u{1f}'
            | ' '
            | '\u{1680}'
            | '\u{2000}'..='\u{2006}'
            | '\u{2008}'..='\u{200a}'
            | '\u{2028}'
            | '\u{2029}'
            | '\u{205f}'
            | '\u{3000}'
    )
}

/// JacksonTypeHandler 写 `List<String>`：紧凑 JSON 数组，null 成员写 `null`。
fn write_string_list(list: &[Option<String>]) -> String {
    serde_json::to_string(list).expect("字符串列表可序列化")
}

/// JacksonTypeHandler 读 `List<String>`：空白或 NULL 为 null；数组里的字符串原样、null 保留，数字与布尔转成文本
/// （Jackson 取原文，`1.50` 这类数字写法这里会规范成 `1.5`）。其它内容（非数组、成员为对象或数组）Java 反序列化失败而整个请求报系统异常，这里记警告后按 null 返回。
pub(super) fn read_string_list(
    id: i64,
    column: &str,
    text: Option<&str>,
) -> Option<Vec<Option<String>>> {
    let text = text.filter(|text| has_text(text))?;
    let parsed = match serde_json::from_str::<serde_json::Value>(text) {
        Ok(serde_json::Value::Array(items)) => items
            .into_iter()
            .map(|item| match item {
                serde_json::Value::Null => Ok(None),
                serde_json::Value::String(value) => Ok(Some(value)),
                serde_json::Value::Number(value) => Ok(Some(value.to_string())),
                serde_json::Value::Bool(value) => Ok(Some(value.to_string())),
                _ => Err(()),
            })
            .collect::<std::result::Result<Vec<_>, ()>>()
            .ok(),
        _ => None,
    };
    if parsed.is_none() {
        tracing::warn!(
            id,
            column,
            "OAuth2 客户端的列表列不是字符串数组，按 null 返回"
        );
    }
    parsed
}

#[cfg(test)]
mod tests {
    use super::{has_text, read_string_list, write_string_list};

    #[test]
    fn string_list_round_trip_keeps_null_members() {
        let list = vec![Some("a".to_owned()), None, Some("中文\"".to_owned())];
        let text = write_string_list(&list);
        assert_eq!(text, r#"["a",null,"中文\""]"#);
        assert_eq!(read_string_list(1, "scopes", Some(&text)), Some(list));
        assert_eq!(write_string_list(&[]), "[]");
    }

    #[test]
    fn string_list_reads_like_jackson() {
        assert_eq!(read_string_list(1, "scopes", None), None);
        assert_eq!(read_string_list(1, "scopes", Some(" ")), None);
        assert_eq!(
            read_string_list(1, "scopes", Some("[1, true, \"x\"]")),
            Some(vec![
                Some("1".into()),
                Some("true".into()),
                Some("x".into())
            ])
        );
        assert_eq!(read_string_list(1, "scopes", Some("{\"a\":1}")), None);
        assert_eq!(read_string_list(1, "scopes", Some("[[1]]")), None);
    }

    /// 状态按当前库的列范围校验：MySQL `tinyint`，PostgreSQL `int2`；越界报系统异常，不截断回绕
    /// （`40000 as i16` 会变成 -25536）。
    #[test]
    fn status_out_of_column_range_is_rejected() {
        use sea_orm::DatabaseBackend::{MySql, Postgres};
        let rejected = |backend, status| {
            matches!(
                super::status_column(backend, status),
                Err(yudao_framework::Error::Internal(_))
            )
        };
        for (status, column) in [(1, 1), (127, 127), (-128, -128)] {
            assert_eq!(super::status_column(MySql, status).unwrap(), column);
        }
        for status in [128, 200, -129, 32_767, 40_000, i32::MIN] {
            assert!(rejected(MySql, status), "{status}");
        }
        for (status, column) in [(200, 200), (32_767, 32_767), (-32_768, -32_768)] {
            assert_eq!(super::status_column(Postgres, status).unwrap(), column);
        }
        for status in [32_768, 40_000, -32_769, i32::MAX] {
            assert!(rejected(Postgres, status), "{status}");
        }
    }

    #[test]
    fn has_text_follows_spring() {
        assert!(!has_text(""));
        assert!(!has_text(" \t\u{3000}"));
        assert!(has_text("\u{a0}"));
        assert!(has_text(" a "));
    }
}
