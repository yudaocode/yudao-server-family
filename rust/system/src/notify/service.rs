//! Java `NotifyTemplateServiceImpl`、`NotifySendServiceImpl`、`NotifyMessageServiceImpl` 与对应 Mapper。

use std::collections::BTreeMap;
use std::sync::LazyLock;

use regex::Regex;
use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, EntityTrait, PaginatorTrait, QueryFilter,
    QueryOrder, QuerySelect,
};
use serde_json::Value;
use yudao_framework::common::enums::{common_status, user_type};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::dto::{MessagePageQuery, NotifyTemplateSaveReqVo, TemplatePageQuery};
use super::params::{Param, ParamMap, decode_params_column};
use crate::dict::dict_type::repo::between;
use crate::entity::{notify_message, notify_template};
use crate::enums::error_code::{
    NOTIFY_SEND_TEMPLATE_PARAM_MISS, NOTIFY_TEMPLATE_CODE_DUPLICATE, NOTIFY_TEMPLATE_NOT_EXISTS,
};
use crate::support::small_int;

// ========== 模板 ==========

fn templates() -> sea_orm::Select<notify_template::Entity> {
    notify_template::Entity::find().filter(not_deleted(notify_template::Entity))
}

/// Java `PATTERN_PARAMS = \{(.*?)}` 配合 `ReUtil.findAllGroup1`：按出现顺序，保留重复。
pub(crate) fn parse_template_content_params(content: &str) -> Vec<String> {
    static PATTERN: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"\{(.*?)\}").expect("合法的正则"));
    PATTERN
        .captures_iter(content)
        .map(|caps| caps[1].to_string())
        .collect()
}

/// Hutool `StrUtil.format(content, map)`：逐个参数把 `{key}` 替换为值，值为 null 的跳过（保留原文）。
/// 字符串原样、数字与布尔取字面量；对象、数组用 JSON 文本（Java 是 `Map#toString`，格式不同）。
pub(crate) fn format_template_content(content: &str, params: &BTreeMap<String, Value>) -> String {
    let mut result = content.to_string();
    for (key, value) in params {
        let text = match value {
            Value::Null => continue,
            Value::String(text) => text.clone(),
            other => other.to_string(),
        };
        result = result.replace(&format!("{{{key}}}"), &text);
    }
    result
}

/// MyBatis 读模板行时 `params` 列经 `JacksonTypeHandler` 转成 `List<String>`，格式不对时整行读取失败（系统异常），
/// 所有读到这一行的接口（查询、分页、编码查重、发送）都一样。
fn checked_row(template: notify_template::Model) -> Result<notify_template::Model> {
    decode_params_column(template.params.as_deref())?;
    Ok(template)
}

pub(super) async fn get_template<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<notify_template::Model>> {
    templates()
        .filter(notify_template::Column::Id.eq(id))
        .one(db)
        .await?
        .map(checked_row)
        .transpose()
}

async fn validate_template_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<()> {
    let Some(id) = id else {
        return Err(Error::service(NOTIFY_TEMPLATE_NOT_EXISTS));
    };
    get_template(db, id)
        .await?
        .map(|_| ())
        .ok_or_else(|| Error::service(NOTIFY_TEMPLATE_NOT_EXISTS))
}

async fn validate_code_duplicate<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    code: &str,
) -> Result<()> {
    let Some(existing) = select_one(
        templates().filter(notify_template::Column::Code.eq(code)),
        db,
    )
    .await?
    .map(checked_row)
    .transpose()?
    else {
        return Ok(());
    };
    if id != Some(existing.id) {
        return Err(Error::service_args(
            NOTIFY_TEMPLATE_CODE_DUPLICATE,
            &[&code],
        ));
    }
    Ok(())
}

fn params_json(content: &str) -> Result<String> {
    serde_json::to_string(&parse_template_content_params(content)).map_err(Error::internal)
}

pub(super) async fn create_template<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: NotifyTemplateSaveReqVo,
) -> Result<i64> {
    let code = req.code.unwrap_or_default();
    validate_code_duplicate(db, None, &code).await?;
    let content = req.content.unwrap_or_default();
    let now = yudao_framework::common::util::time::now();
    let model = notify_template::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        name: Set(req.name.unwrap_or_default()),
        code: Set(code),
        nickname: Set(req.nickname.unwrap_or_default()),
        params: Set(Some(params_json(&content)?)),
        content: Set(content),
        r#type: Set(small_int(req.r#type.unwrap_or_default())?),
        status: Set(req.status.unwrap_or_default() as i16),
        remark: Set(req.remark),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
    };
    yudao_framework::db::insert_get_id(db, model).await
}

/// 必填字段都已校验非空；`remark` 为 null 时不更新（MyBatis-Plus `updateById` 跳过 null）。
pub(super) async fn update_template<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: NotifyTemplateSaveReqVo,
) -> Result<()> {
    validate_template_exists(db, req.id).await?;
    let id = req.id.unwrap_or_default();
    let code = req.code.unwrap_or_default();
    validate_code_duplicate(db, Some(id), &code).await?;
    let content = req.content.unwrap_or_default();
    use notify_template::Column;
    let mut update = notify_template::Entity::update_many()
        .col_expr(Column::Name, Expr::value(req.name.unwrap_or_default()))
        .col_expr(Column::Code, Expr::value(code))
        .col_expr(
            Column::Nickname,
            Expr::value(req.nickname.unwrap_or_default()),
        )
        .col_expr(Column::Params, Expr::value(params_json(&content)?))
        .col_expr(Column::Content, Expr::value(content))
        .col_expr(
            Column::Type,
            Expr::value(small_int(req.r#type.unwrap_or_default())?),
        )
        .col_expr(
            Column::Status,
            Expr::value(req.status.unwrap_or_default() as i16),
        )
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    if let Some(remark) = req.remark {
        update = update.col_expr(Column::Remark, Expr::value(remark));
    }
    update
        .filter(Column::Id.eq(id))
        .filter(not_deleted(notify_template::Entity))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn delete_template<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    validate_template_exists(db, Some(id)).await?;
    delete_template_list(db, operator, &[id]).await
}

/// Java `deleteById`/`deleteByIds` 带更新填充：`updater`、`update_time`。
pub(super) async fn delete_template_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(notify_template::Entity::update_many(), operator)
        .filter(notify_template::Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_template_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: TemplatePageQuery,
) -> Result<PageResult<notify_template::Model>> {
    use notify_template::Column;
    let mut select = templates();
    if let Some(code) = query.code.filter(|value| has_text(value)) {
        select = select.filter(Column::Code.contains(code));
    }
    if let Some(name) = query.name.filter(|value| has_text(value)) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    let result = paginate(select.order_by_desc(Column::Id), db, page).await?;
    result
        .list
        .iter()
        .try_for_each(|row| decode_params_column(row.params.as_deref()).map(drop))?;
    Ok(result)
}

pub(super) async fn get_enabled_templates<C: ConnectionTrait>(
    db: &C,
) -> Result<Vec<notify_template::Model>> {
    templates()
        .filter(notify_template::Column::Status.eq(common_status::ENABLE))
        .all(db)
        .await?
        .into_iter()
        .map(checked_row)
        .collect()
}

// ========== 发送 ==========

/// Java `NotifySendServiceImpl#sendSingleNotify`。模板关闭时返回 `None`（不发送）。
/// `templateParams` 为 null 时 Java 在校验参数（NPE）或插入非空列时失败，都是系统异常。
pub(super) async fn send_single_notify<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    user_type: i16,
    template_code: &str,
    template_params: Option<ParamMap>,
) -> Result<Option<i64>> {
    let template = select_one(
        templates().filter(notify_template::Column::Code.eq(template_code)),
        db,
    )
    .await?
    .map(checked_row)
    .transpose()?
    .ok_or_else(|| Error::service(NOTIFY_TEMPLATE_NOT_EXISTS))?;
    if template.status == common_status::DISABLE {
        tracing::info!(
            template_code,
            user_id,
            user_type,
            "[sendSingleNotify] 模版已经关闭，不发送"
        );
        return Ok(None);
    }
    // 模板的 params 列读成 null 时 Java 遍历参数名空指针（系统异常）；成员为 null 时 `Map#get(null)` 取不到值
    let Some(keys) = decode_params_column(template.params.as_deref())? else {
        return Err(Error::internal("模板的参数列表为空"));
    };
    let Some(params) = template_params else {
        return Err(Error::internal("templateParams 不能为空"));
    };
    for key in keys {
        let value = key.as_deref().and_then(|name| params.get(name));
        if value.is_none_or(|value| matches!(value, Param::Null)) {
            return Err(Error::service_args(
                NOTIFY_SEND_TEMPLATE_PARAM_MISS,
                &[&key.as_deref().unwrap_or("null")],
            ));
        }
    }
    let content = params.format_content(&template.content);
    let now = yudao_framework::common::util::time::now();
    let model = notify_message::ActiveModel {
        user_id: Set(user_id),
        user_type: Set(user_type),
        template_id: Set(template.id),
        template_code: Set(template.code),
        template_nickname: Set(template.nickname),
        template_content: Set(content),
        template_type: Set(template.r#type.into()),
        template_params: Set(params.to_json()),
        read_status: Set(false),
        read_time: Set(None),
        creator: Set(None),
        updater: Set(None),
        create_time: Set(now),
        update_time: Set(now),
        tenant_id: Set(tenant.insert_id()?),
        ..Default::default()
    };
    Ok(Some(
        yudao_framework::db::insert(db, model)
            .await?
            .exec_with_returning(db)
            .await?
            .id,
    ))
}

// ========== 消息 ==========

fn messages(tenant: &TenantCtx) -> sea_orm::Select<notify_message::Entity> {
    notify_message::Entity::find()
        .filter(tenant.condition(notify_message::Column::TenantId))
        .filter(not_deleted(notify_message::Entity))
}

fn mine(tenant: &TenantCtx, user_id: i64) -> sea_orm::Select<notify_message::Entity> {
    use notify_message::Column;
    messages(tenant)
        .filter(Column::UserId.eq(user_id))
        // 与管理端分页的 userType 同为 i32，PostgreSQL 会按 SQL 复用预处理语句。
        .filter(Column::UserType.eq(i32::from(user_type::ADMIN)))
}

pub(super) async fn get_message<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    id: i64,
) -> Result<Option<notify_message::Model>> {
    Ok(messages(tenant)
        .filter(notify_message::Column::Id.eq(id))
        .one(db)
        .await?)
}

pub(super) async fn get_message_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    page: PageParam,
    query: MessagePageQuery,
) -> Result<PageResult<notify_message::Model>> {
    use notify_message::Column;
    let mut select = messages(tenant);
    if let Some(user_id) = query.user_id {
        select = select.filter(Column::UserId.eq(user_id));
    }
    if let Some(user_type) = query.user_type {
        select = select.filter(Column::UserType.eq(user_type));
    }
    if let Some(code) = query.template_code.filter(|value| has_text(value)) {
        select = select.filter(Column::TemplateCode.contains(code));
    }
    if let Some(template_type) = query.template_type {
        select = select.filter(Column::TemplateType.eq(template_type));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// 当前管理员的站内信：`readStatus =`、`createTime BETWEEN`。
pub(super) async fn get_my_message_page<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    page: PageParam,
    read_status: Option<bool>,
    create_time: [Option<chrono::NaiveDateTime>; 2],
) -> Result<PageResult<notify_message::Model>> {
    use notify_message::Column;
    let mut select = mine(tenant, user_id);
    if let Some(read_status) = read_status {
        select = select.filter(Column::ReadStatus.eq(read_status));
    }
    select = select.filter(between(Column::CreateTime, create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// 只把本人未读的标记为已读；`ids` 为 `None` 表示全部。
pub(super) async fn update_read<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    ids: Option<&[i64]>,
) -> Result<u64> {
    use notify_message::Column;
    if ids.is_some_and(<[i64]>::is_empty) {
        return Ok(0);
    }
    let now = yudao_framework::common::util::time::now();
    let mut update = notify_message::Entity::update_many()
        .col_expr(Column::ReadStatus, Expr::value(true))
        .col_expr(Column::ReadTime, Expr::value(now))
        .col_expr(Column::Updater, Expr::value(user_id.to_string()))
        .col_expr(Column::UpdateTime, Expr::value(now))
        .filter(tenant.condition(Column::TenantId))
        .filter(not_deleted(notify_message::Entity))
        .filter(Column::UserId.eq(user_id))
        .filter(Column::UserType.eq(user_type::ADMIN))
        .filter(Column::ReadStatus.eq(false));
    if let Some(ids) = ids {
        update = update.filter(Column::Id.is_in(ids.iter().copied()));
    }
    Ok(update.exec(db).await?.rows_affected)
}

pub(super) async fn get_unread_list<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
    size: u64,
) -> Result<Vec<notify_message::Model>> {
    use notify_message::Column;
    Ok(mine(tenant, user_id)
        .filter(Column::ReadStatus.eq(false))
        .order_by_desc(Column::Id)
        .limit(size)
        .all(db)
        .await?)
}

pub(super) async fn get_unread_count<C: ConnectionTrait>(
    db: &C,
    tenant: &TenantCtx,
    user_id: i64,
) -> Result<u64> {
    Ok(mine(tenant, user_id)
        .filter(notify_message::Column::ReadStatus.eq(false))
        .count(db)
        .await?)
}

#[cfg(test)]
mod tests {
    use super::*;

    // 两种分页生成相同 SQL。事务固定同一连接，覆盖 PostgreSQL 复用预处理语句时的参数类型。
    #[tokio::test]
    #[ignore = "需要 YUDAO_TEST_DATABASE_URL 指向已初始化的专用库"]
    async fn message_pages_share_user_type_binding() {
        use sea_orm::TransactionTrait;

        let url = std::env::var("YUDAO_TEST_DATABASE_URL").unwrap();
        let db = yudao_framework::db::connect(&url).await.unwrap();
        let tx = db.begin().await.unwrap();
        let id = rand::random_range(1..i64::MAX);
        let tenant = TenantCtx::Tenant(id);
        tx.execute_unprepared(&format!(
            "INSERT INTO system_notify_message
             (id, tenant_id, user_id, user_type, template_id, template_code, template_nickname,
              template_content, template_type, template_params, read_status)
             VALUES (-{id}, {id}, {id}, 2, 1, 'test', 'test', 'test', 1, '{{}}', false)"
        ))
        .await
        .unwrap();

        let page = PageParam::default();
        for user_type in [2, 65538] {
            let mine = get_my_message_page(&tx, &tenant, id, page, None, [None; 2])
                .await
                .unwrap();
            assert_eq!(mine.list[0].id, -id);
            let query = MessagePageQuery {
                user_id: Some(id),
                user_type: Some(user_type),
                template_code: None,
                template_type: None,
                create_time: [None; 2],
            };
            let messages = get_message_page(&tx, &tenant, page, query).await.unwrap();
            // 65538 截成 i16 会误匹配管理员类型 2。
            assert_eq!(messages.list.len(), usize::from(user_type == 2));
        }
        tx.rollback().await.unwrap();
    }

    #[test]
    fn params_and_format() {
        assert_eq!(
            parse_template_content_params("{a}x{b}{a}{}"),
            vec!["a", "b", "a", ""]
        );
        let params = BTreeMap::from([
            ("name".to_string(), Value::from("芋艿")),
            ("n".to_string(), Value::from(3)),
            ("skip".to_string(), Value::Null),
        ]);
        assert_eq!(
            format_template_content("{name} 有 {n} 条 {skip} {other}", &params),
            "芋艿 有 3 条 {skip} {other}"
        );
    }
}
