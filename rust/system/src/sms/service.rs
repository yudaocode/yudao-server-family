//! Java `SmsChannelServiceImpl`、`SmsTemplateServiceImpl`、`SmsLogServiceImpl`、`SmsSendServiceImpl`
//! 与对应 Mapper。三张表都忽略租户（`@TenantIgnore`，表没有 `tenant_id`）。
//!
//! 与 Java 的差异：
//! - 不实现 `sms_template:{code}` 缓存，每次查库；渠道客户端每次按库里的配置新建（Java 进程内缓存，按
//!   `equals` 刷新配置但不会因渠道编码变化而换实现类）；
//! - 回调更新接收结果时，除日志编号外还要求渠道编码与发送时记录的流水号一致，早于发送结果回写的回执
//!   暂存到 Redis、回写后再应用，见 [`receive_sms_status`]；发送用写日志时读到的渠道配置；
//! - 渠道业务失败时 `api_send_msg` 存按错误码生成的固定文案、不存厂商原文，见 [`persisted_send_result`]；
//! - 写入日志的接口文本按列宽截断，避免超长的错误信息使回写失败、日志停在初始化状态；
//! - 认证验证码短信的日志正文与参数遮蔽验证码（[`MASKED_VALUE`]），日志的渠道编码取实际发送的渠道。

use std::collections::BTreeMap;

use chrono::NaiveDateTime;
use redis::AsyncCommands;
use sea_orm::sea_query::{Expr, ExprTrait};
use sea_orm::{
    ActiveValue::Set, ColumnTrait, Condition, ConnectionTrait, DatabaseConnection, EntityTrait,
    Order, PaginatorTrait, QueryFilter, QueryOrder,
};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use yudao_framework::common::enums::common_status;
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::db::{mark_deleted_by, not_deleted, select_one};
use yudao_framework::redis::RedisConnection;
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::client::{SmsClient, SmsHttp, SmsParam, SmsSendResp, parse_receive_status};
use super::dto::{
    ChannelPageQuery, LogPageQuery, SmsChannelSaveReqVo, SmsTemplateSaveReqVo, TemplatePageQuery,
};
use crate::Ctx;
use crate::dict::dict_type::repo::between;
use crate::entity::{sms_channel, sms_log, sms_template};
use crate::enums::error_code::{
    SMS_CHANNEL_DISABLE, SMS_CHANNEL_HAS_CHILDREN, SMS_CHANNEL_NOT_EXISTS,
    SMS_SEND_MOBILE_NOT_EXISTS, SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS, SMS_SEND_TEMPLATE_NOT_EXISTS,
    SMS_TEMPLATE_API_AUDIT_CHECKING, SMS_TEMPLATE_API_AUDIT_FAIL, SMS_TEMPLATE_API_ERROR,
    SMS_TEMPLATE_API_NOT_FOUND, SMS_TEMPLATE_CODE_DUPLICATE, SMS_TEMPLATE_NOT_EXISTS,
};
use crate::enums::sms_receive_status;
use crate::enums::sms_send_status;
use crate::enums::sms_template_audit_status;
use crate::notify::{format_template_content, parse_template_content_params};

/// 短信日志里代替认证验证码的文字。
pub(crate) const MASKED_VALUE: &str = "******";

/// Java `likeIfPresent`：只含空白的条件不生效。
fn like_text(value: Option<String>) -> Option<String> {
    value.filter(|value| has_text(value))
}

/// `tinyint` 列：Java 写入超出范围的值时数据库报错（系统异常），这里同样报系统异常。
fn tinyint(value: Option<i32>, name: &str) -> Result<i16> {
    i16::try_from(value.unwrap_or_default())
        .map_err(|_| Error::internal(format!("{name} 超出 tinyint 范围")))
}

/// 按列宽截断（字符数）。
fn clip(value: Option<String>, max_chars: usize) -> Option<String> {
    value.map(|value| {
        if value.chars().count() > max_chars {
            value.chars().take(max_chars).collect()
        } else {
            value
        }
    })
}

// ========== 短信渠道 ==========

fn channels() -> sea_orm::Select<sms_channel::Entity> {
    sms_channel::Entity::find().filter(not_deleted(sms_channel::Entity))
}

pub(crate) async fn get_sms_channel<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<sms_channel::Model>> {
    Ok(channels()
        .filter(sms_channel::Column::Id.eq(id))
        .one(db)
        .await?)
}

async fn validate_sms_channel_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<i64> {
    let Some(id) = id else {
        return Err(Error::service(SMS_CHANNEL_NOT_EXISTS));
    };
    get_sms_channel(db, id)
        .await?
        .map(|_| id)
        .ok_or_else(|| Error::service(SMS_CHANNEL_NOT_EXISTS))
}

/// 渠道编码不校验是否属于枚举（同 Java）：不支持的编码在创建客户端时报错。
pub(super) async fn create_sms_channel<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: SmsChannelSaveReqVo,
) -> Result<i64> {
    let now = yudao_framework::common::util::time::now();
    let model = sms_channel::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        signature: Set(req.signature.unwrap_or_default()),
        code: Set(req.code.unwrap_or_default()),
        status: Set(tinyint(req.status, "status")?),
        remark: Set(req.remark),
        api_key: Set(req.api_key.unwrap_or_default()),
        api_secret: Set(req.api_secret),
        callback_url: Set(req.callback_url),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    yudao_framework::db::insert_get_id(db, model).await
}

/// `remark`、`apiSecret`、`callbackUrl` 为 null 时不更新（MyBatis-Plus `updateById` 跳过 null）。
pub(super) async fn update_sms_channel<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: SmsChannelSaveReqVo,
) -> Result<()> {
    let id = validate_sms_channel_exists(db, req.id).await?;
    use sms_channel::Column;
    let mut update = sms_channel::Entity::update_many()
        .col_expr(
            Column::Signature,
            Expr::value(req.signature.unwrap_or_default()),
        )
        .col_expr(Column::Code, Expr::value(req.code.unwrap_or_default()))
        .col_expr(Column::Status, Expr::value(tinyint(req.status, "status")?))
        .col_expr(Column::ApiKey, Expr::value(req.api_key.unwrap_or_default()))
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    if let Some(remark) = req.remark {
        update = update.col_expr(Column::Remark, Expr::value(remark));
    }
    if let Some(api_secret) = req.api_secret {
        update = update.col_expr(Column::ApiSecret, Expr::value(api_secret));
    }
    if let Some(callback_url) = req.callback_url {
        update = update.col_expr(Column::CallbackUrl, Expr::value(callback_url));
    }
    update
        .filter(Column::Id.eq(id))
        .filter(not_deleted(sms_channel::Entity))
        .exec(db)
        .await?;
    Ok(())
}

async fn validate_no_template<C: ConnectionTrait>(db: &C, channel_id: i64) -> Result<()> {
    let count = templates()
        .filter(sms_template::Column::ChannelId.eq(channel_id))
        .count(db)
        .await?;
    if count > 0 {
        return Err(Error::service(SMS_CHANNEL_HAS_CHILDREN));
    }
    Ok(())
}

pub(super) async fn delete_sms_channel<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    validate_sms_channel_exists(db, Some(id)).await?;
    validate_no_template(db, id).await?;
    mark_channels_deleted(db, operator, &[id]).await
}

/// 逐个校验模板引用，不校验是否存在（同 Java）。
pub(super) async fn delete_sms_channel_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    for id in ids {
        validate_no_template(db, *id).await?;
    }
    mark_channels_deleted(db, operator, ids).await
}

/// Java `deleteById`/`deleteByIds` 带更新填充：`updater`、`update_time`。
async fn mark_channels_deleted<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(sms_channel::Entity::update_many(), operator)
        .filter(sms_channel::Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_sms_channel_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: ChannelPageQuery,
) -> Result<PageResult<sms_channel::Model>> {
    use sms_channel::Column;
    let mut select = channels();
    if let Some(signature) = like_text(query.signature) {
        select = select.filter(Column::Signature.contains(signature));
    }
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// 全部渠道（含关闭的），按编号升序（Java 控制器里排序）。
pub(super) async fn get_sms_channel_list<C: ConnectionTrait>(
    db: &C,
) -> Result<Vec<sms_channel::Model>> {
    Ok(channels()
        .order_by_asc(sms_channel::Column::Id)
        .all(db)
        .await?)
}

/// Java `SmsChannelServiceImpl#getSmsClient(Long)`：每次按库里的渠道配置创建客户端。
/// 渠道不存在或配置不合法（Java 在构造函数里断言）时返回系统异常。
pub(crate) async fn get_sms_client<C: ConnectionTrait>(
    db: &C,
    http: &SmsHttp,
    channel_id: i64,
) -> Result<SmsClient> {
    let channel = get_sms_channel(db, channel_id)
        .await?
        .ok_or_else(|| Error::internal(format!("短信渠道({channel_id}) 不存在")))?;
    SmsClient::new((&channel).into(), http.clone()).map_err(Error::internal)
}

// ========== 短信模板 ==========

fn templates() -> sea_orm::Select<sms_template::Entity> {
    sms_template::Entity::find().filter(not_deleted(sms_template::Entity))
}

pub(super) async fn get_sms_template<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<sms_template::Model>> {
    Ok(templates()
        .filter(sms_template::Column::Id.eq(id))
        .one(db)
        .await?)
}

/// Java `selectByCode`（`selectOne`，多条时报错）。
async fn get_sms_template_by_code<C: ConnectionTrait>(
    db: &C,
    code: &str,
) -> Result<Option<sms_template::Model>> {
    select_one(templates().filter(sms_template::Column::Code.eq(code)), db).await
}

async fn validate_sms_template_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<i64> {
    let Some(id) = id else {
        return Err(Error::service(SMS_TEMPLATE_NOT_EXISTS));
    };
    get_sms_template(db, id)
        .await?
        .map(|_| id)
        .ok_or_else(|| Error::service(SMS_TEMPLATE_NOT_EXISTS))
}

/// Java `validateSmsChannel`：渠道存在且未关闭（`CommonStatusEnum.isDisable`，只有 1 算关闭）。
async fn validate_sms_channel<C: ConnectionTrait>(
    db: &C,
    channel_id: i64,
) -> Result<sms_channel::Model> {
    let channel = get_sms_channel(db, channel_id)
        .await?
        .ok_or_else(|| Error::service(SMS_CHANNEL_NOT_EXISTS))?;
    if channel.status == common_status::DISABLE {
        return Err(Error::service(SMS_CHANNEL_DISABLE));
    }
    Ok(channel)
}

/// Java `validateSmsTemplateCodeDuplicate`。
async fn validate_code_duplicate<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    code: &str,
) -> Result<()> {
    let Some(existing) = get_sms_template_by_code(db, code).await? else {
        return Ok(());
    };
    if id != Some(existing.id) {
        return Err(Error::service_args(SMS_TEMPLATE_CODE_DUPLICATE, &[&code]));
    }
    Ok(())
}

/// Java `validateApiTemplate`：向渠道查询 API 模板，必须审核通过。
async fn validate_api_template<C: ConnectionTrait>(
    db: &C,
    http: &SmsHttp,
    channel_id: i64,
    api_template_id: &str,
) -> Result<()> {
    let client = get_sms_client(db, http, channel_id).await?;
    let template = client
        .get_sms_template(api_template_id)
        .await
        .map_err(|error| Error::service_args(SMS_TEMPLATE_API_ERROR, &[&error.0]))?
        .ok_or_else(|| Error::service(SMS_TEMPLATE_API_NOT_FOUND))?;
    match template.audit_status {
        sms_template_audit_status::SUCCESS => Ok(()),
        sms_template_audit_status::CHECKING => Err(Error::service(SMS_TEMPLATE_API_AUDIT_CHECKING)),
        sms_template_audit_status::FAIL => Err(Error::service_args(
            SMS_TEMPLATE_API_AUDIT_FAIL,
            &[&template.audit_reason.unwrap_or_default()],
        )),
        other => Err(Error::internal(format!("未知审核状态({other})"))),
    }
}

fn params_json(content: &str) -> Result<String> {
    serde_json::to_string(&parse_template_content_params(content)).map_err(Error::internal)
}

pub(super) async fn create_sms_template(
    db: &DatabaseConnection,
    http: &SmsHttp,
    operator: Option<String>,
    req: SmsTemplateSaveReqVo,
) -> Result<i64> {
    let channel_id = req.channel_id.unwrap_or_default();
    let channel = validate_sms_channel(db, channel_id).await?;
    let code = req.code.unwrap_or_default();
    validate_code_duplicate(db, None, &code).await?;
    let api_template_id = req.api_template_id.unwrap_or_default();
    validate_api_template(db, http, channel_id, &api_template_id).await?;
    let content = req.content.unwrap_or_default();
    let now = yudao_framework::common::util::time::now();
    let model = sms_template::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        r#type: Set(tinyint(req.r#type, "type")?),
        status: Set(tinyint(req.status, "status")?),
        code: Set(code),
        name: Set(req.name.unwrap_or_default()),
        params: Set(params_json(&content)?),
        content: Set(content),
        remark: Set(req.remark),
        api_template_id: Set(api_template_id),
        channel_id: Set(channel_id),
        channel_code: Set(channel.code),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    yudao_framework::db::insert_get_id(db, model).await
}

/// `remark` 为 null 时不更新（MyBatis-Plus `updateById` 跳过 null）。
pub(super) async fn update_sms_template(
    db: &DatabaseConnection,
    http: &SmsHttp,
    operator: Option<String>,
    req: SmsTemplateSaveReqVo,
) -> Result<()> {
    let id = validate_sms_template_exists(db, req.id).await?;
    let channel_id = req.channel_id.unwrap_or_default();
    let channel = validate_sms_channel(db, channel_id).await?;
    let code = req.code.unwrap_or_default();
    validate_code_duplicate(db, Some(id), &code).await?;
    let api_template_id = req.api_template_id.unwrap_or_default();
    validate_api_template(db, http, channel_id, &api_template_id).await?;
    let content = req.content.unwrap_or_default();
    use sms_template::Column;
    let mut update = sms_template::Entity::update_many()
        .col_expr(Column::Type, Expr::value(tinyint(req.r#type, "type")?))
        .col_expr(Column::Status, Expr::value(tinyint(req.status, "status")?))
        .col_expr(Column::Code, Expr::value(code))
        .col_expr(Column::Name, Expr::value(req.name.unwrap_or_default()))
        .col_expr(Column::Params, Expr::value(params_json(&content)?))
        .col_expr(Column::Content, Expr::value(content))
        .col_expr(Column::ApiTemplateId, Expr::value(api_template_id))
        .col_expr(Column::ChannelId, Expr::value(channel_id))
        .col_expr(Column::ChannelCode, Expr::value(channel.code))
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
        .filter(not_deleted(sms_template::Entity))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn delete_sms_template<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    validate_sms_template_exists(db, Some(id)).await?;
    delete_sms_template_list(db, operator, &[id]).await
}

/// 不校验是否存在（同 Java）。`deleteById`/`deleteByIds` 带更新填充。
pub(super) async fn delete_sms_template_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(sms_template::Entity::update_many(), operator)
        .filter(sms_template::Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_sms_template_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: TemplatePageQuery,
) -> Result<PageResult<sms_template::Model>> {
    use sms_template::Column;
    let mut select = templates();
    if let Some(kind) = query.r#type {
        select = select.filter(Column::Type.eq(kind));
    }
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    if let Some(code) = like_text(query.code) {
        select = select.filter(Column::Code.contains(code));
    }
    if let Some(content) = like_text(query.content) {
        select = select.filter(Column::Content.contains(content));
    }
    if let Some(api_template_id) = like_text(query.api_template_id) {
        select = select.filter(Column::ApiTemplateId.contains(api_template_id));
    }
    if let Some(channel_id) = query.channel_id {
        select = select.filter(Column::ChannelId.eq(channel_id));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// Java `getSmsTemplateListByStatus(ENABLE)`。
pub(super) async fn get_enabled_sms_templates<C: ConnectionTrait>(
    db: &C,
) -> Result<Vec<sms_template::Model>> {
    Ok(templates()
        .filter(sms_template::Column::Status.eq(common_status::ENABLE))
        .all(db)
        .await?)
}

// ========== 短信日志 ==========

fn logs() -> sea_orm::Select<sms_log::Entity> {
    sms_log::Entity::find().filter(not_deleted(sms_log::Entity))
}

pub(super) async fn get_sms_log<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<sms_log::Model>> {
    let mut log = logs().filter(sms_log::Column::Id.eq(id)).one(db).await?;
    if let Some(log) = log.as_mut() {
        mask_code_log(log);
    }
    Ok(log)
}

pub(super) async fn get_sms_log_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: LogPageQuery,
) -> Result<PageResult<sms_log::Model>> {
    use sms_log::Column;
    let mut select = logs();
    if let Some(channel_id) = query.channel_id {
        select = select.filter(Column::ChannelId.eq(channel_id));
    }
    if let Some(template_id) = query.template_id {
        select = select.filter(Column::TemplateId.eq(template_id));
    }
    if let Some(mobile) = like_text(query.mobile) {
        select = select.filter(Column::Mobile.contains(mobile));
    }
    if let Some(send_status) = query.send_status {
        select = select.filter(Column::SendStatus.eq(send_status));
    }
    select = select.filter(between(Column::SendTime, query.send_time));
    if let Some(receive_status) = query.receive_status {
        select = select.filter(Column::ReceiveStatus.eq(receive_status));
    }
    select = select.filter(between(Column::ReceiveTime, query.receive_time));
    let mut result = paginate(select.order_by_desc(Column::Id), db, page).await?;
    result.list.iter_mut().for_each(mask_code_log);
    Ok(result)
}

// ========== 发送 ==========

/// 异步发送的任务（Java `SmsSendMessage`）。带上写日志时读到的渠道：发送用它的配置建客户端，
/// 日志记的渠道编码也取自它，回执按这个编码匹配（Java 在后台任务里按渠道编号重新读配置）。
struct SmsSendMessage {
    log_id: i64,
    mobile: String,
    channel: sms_channel::Model,
    api_template_id: String,
    params: Vec<SmsParam>,
}

/// 读出短信日志时遮蔽验证码：模板编码是验证码场景的模板（[`sms_scene`]）时，参数 `code` 一律读成
/// [`MASKED_VALUE`]，正文里的验证码明文（Java 或旧版写入的行）同样换成 [`MASKED_VALUE`]。其它模板原样返回。
pub(crate) fn mask_code_log(log: &mut sms_log::Model) {
    let is_code_template = crate::enums::sms_scene::ALL
        .iter()
        .filter_map(|scene| crate::enums::sms_scene::template_code(*scene))
        .any(|code| code == log.template_code);
    if !is_code_template {
        return;
    }
    let Ok(Value::Object(mut params)) = serde_json::from_str::<Value>(&log.template_params) else {
        return;
    };
    let Some(slot) = params.get_mut("code") else {
        return;
    };
    let plain = match &*slot {
        Value::String(text) => Some(text.clone()),
        Value::Null => None,
        other => Some(other.to_string()),
    };
    if let Some(plain) = plain.filter(|plain| !plain.is_empty() && plain != MASKED_VALUE) {
        log.template_content = log.template_content.replace(&plain, MASKED_VALUE);
    }
    if !slot.is_null() {
        *slot = Value::String(MASKED_VALUE.to_string());
        log.template_params = Value::Object(params).to_string();
    }
}

/// Java `SmsSendServiceImpl#sendSingleSms`：返回日志编号。
///
/// 校验、写日志在调用方完成；模板与渠道都开启时写入 INIT 日志后在后台任务里发送并回写结果
/// （Java 用 Spring 事件 + `@Async`），否则日志记为 IGNORE、不发送。没有事务：校验失败不写日志。
///
/// `log_masked_key`：日志里要遮蔽的参数名（认证验证码）。渠道收到原值，日志的正文与参数只存
/// [`MASKED_VALUE`]；Java 原样记录。
#[allow(clippy::too_many_arguments)] // Java sendSingleSms 的参数，另加连接、操作人与日志遮蔽
pub(crate) async fn send_single_sms(
    ctx: &Ctx,
    operator: Option<String>,
    mobile: Option<&str>,
    user_id: Option<i64>,
    user_type: Option<i16>,
    template_code: &str,
    template_params: Option<&BTreeMap<String, Value>>,
    log_masked_key: Option<&str>,
) -> Result<i64> {
    let db = &ctx.db;
    // 1. 模板、渠道、手机号
    let template = get_sms_template_by_code(db, template_code)
        .await?
        .ok_or_else(|| Error::service(SMS_SEND_TEMPLATE_NOT_EXISTS))?;
    let channel = get_sms_channel(db, template.channel_id)
        .await?
        .ok_or_else(|| Error::service(SMS_CHANNEL_NOT_EXISTS))?;
    let Some(mobile) = mobile.filter(|mobile| !mobile.is_empty()) else {
        return Err(Error::service(SMS_SEND_MOBILE_NOT_EXISTS));
    };
    // 2. 参数：按模板参数顺序生成有序列表；Java 在 templateParams 为 null 时 NPE（系统异常）
    let Some(template_params) = template_params else {
        return Err(Error::internal("templateParams 不能为空"));
    };
    // 库里的参数列表损坏时 Java 反序列化得 null 后 NPE；这里同样报系统异常，不按空参数发送
    let keys: Vec<String> = serde_json::from_str(&template.params)
        .map_err(|_| Error::internal(format!("短信模板({})的参数列表不合法", template.id)))?;
    let mut params = Vec::with_capacity(keys.len());
    for key in keys {
        match template_params.get(&key) {
            Some(value) if !value.is_null() => params.push(SmsParam {
                key,
                value: value.clone(),
            }),
            _ => {
                return Err(Error::service_args(
                    SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS,
                    &[&key],
                ));
            }
        }
    }

    // 3. 写日志；模板或渠道关闭时只记录、不发送
    let is_send =
        template.status == common_status::ENABLE && channel.status == common_status::ENABLE;
    let mut log_params = template_params.clone();
    if let Some(value) = log_masked_key.and_then(|key| log_params.get_mut(key)) {
        *value = Value::String(MASKED_VALUE.to_string());
    }
    let content = format_template_content(&template.content, &log_params);
    let log_id = create_sms_log(
        db,
        operator,
        mobile,
        user_id,
        user_type,
        is_send,
        &template,
        &channel.code,
        &content,
        &log_params,
    )
    .await?;
    if is_send {
        let message = SmsSendMessage {
            log_id,
            mobile: mobile.to_string(),
            channel,
            api_template_id: template.api_template_id.clone(),
            params,
        };
        tokio::spawn(do_send_sms(
            db.clone(),
            ctx.redis.clone(),
            ctx.sms_http.clone(),
            message,
        ));
    }
    Ok(log_id)
}

/// Java `SmsLogServiceImpl#createSmsLog`。渠道编码取本次实际使用的渠道（Java 取模板冗余的
/// `channel_code`，渠道改编码而模板未重存时与实际发送的渠道不一致，回调按渠道编码匹配会对不上）。
#[allow(clippy::too_many_arguments)] // 与 Java createSmsLog 的参数一一对应，另加操作人与渠道编码
async fn create_sms_log<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    mobile: &str,
    user_id: Option<i64>,
    user_type: Option<i16>,
    is_send: bool,
    template: &sms_template::Model,
    channel_code: &str,
    content: &str,
    params: &BTreeMap<String, Value>,
) -> Result<i64> {
    let now = yudao_framework::common::util::time::now();
    let model = sms_log::ActiveModel {
        channel_id: Set(template.channel_id),
        channel_code: Set(channel_code.to_string()),
        template_id: Set(template.id),
        template_code: Set(template.code.clone()),
        template_type: Set(template.r#type),
        template_content: Set(content.to_string()),
        template_params: Set(serde_json::to_string(params).map_err(Error::internal)?),
        api_template_id: Set(template.api_template_id.clone()),
        mobile: Set(mobile.to_string()),
        user_id: Set(user_id),
        user_type: Set(user_type),
        send_status: Set(if is_send {
            sms_send_status::INIT
        } else {
            sms_send_status::IGNORE
        }),
        send_time: Set(None),
        api_send_code: Set(None),
        api_send_msg: Set(None),
        api_request_id: Set(None),
        api_serial_no: Set(None),
        receive_status: Set(sms_receive_status::INIT),
        receive_time: Set(None),
        api_receive_code: Set(None),
        api_receive_msg: Set(None),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    Ok(yudao_framework::db::insert(db, model)
        .await?
        .exec_with_returning(db)
        .await?
        .id)
}

/// Java `SmsSendServiceImpl#doSendSms`：创建客户端失败（配置不合法）时只记日志，发送日志停在
/// INIT（与 Java 在 try 之外抛异常一致）；发送异常记为失败，编码 `EXCEPTION`。回写流水号后处理
/// 暂存的早到回执，见 [`receive_sms_status`]。
async fn do_send_sms(
    db: DatabaseConnection,
    redis: RedisConnection,
    http: SmsHttp,
    message: SmsSendMessage,
) {
    let channel_code = message.channel.code.clone();
    let client = match SmsClient::new((&message.channel).into(), http) {
        Ok(client) => client,
        Err(error) => {
            tracing::warn!(
                log_id = message.log_id,
                channel_id = message.channel.id,
                %error,
                "[doSendSms] 短信客户端不可用，日志保持初始化状态"
            );
            return;
        }
    };
    let response = match client
        .send_sms(
            message.log_id,
            &message.mobile,
            &message.api_template_id,
            &message.params,
        )
        .await
    {
        Ok(response) => persisted_send_result(response),
        Err(error) => {
            tracing::warn!(log_id = message.log_id, %error, "[doSendSms] 发送短信异常");
            SmsSendResp {
                success: false,
                api_code: Some("EXCEPTION".into()),
                api_msg: Some(error.0),
                ..SmsSendResp::default()
            }
        }
    };
    let serial_no = response
        .serial_no
        .clone()
        .filter(|serial| !serial.is_empty());
    if let Err(error) = update_sms_send_result(&db, message.log_id, response).await {
        tracing::warn!(log_id = message.log_id, %error, "[doSendSms] 回写发送结果失败");
        return;
    }
    if let Some(serial_no) = serial_no
        && let Err(error) =
            apply_pending_receipt(&db, &redis, &channel_code, message.log_id, &serial_no).await
    {
        tracing::warn!(log_id = message.log_id, %error, "[doSendSms] 处理暂存的早到回执失败");
    }
}

/// 渠道业务失败时，日志的 `api_send_msg` 只存按公开错误码生成的固定文案，不存厂商响应里的
/// `Message`、`description`、`errmsg` 等原文（Java 原样存）；错误码照常保存。发送异常（`EXCEPTION`）
/// 不经过这里，文案由客户端归成本地固定文字；成功时的厂商文案照常保存。
fn persisted_send_result(mut response: SmsSendResp) -> SmsSendResp {
    if !response.success {
        response.api_msg = Some(match response.api_code.as_deref() {
            Some(code) if !code.is_empty() => {
                format!("渠道返回失败，错误码 {}", clip_str(code, 63))
            }
            _ => "渠道返回失败".to_string(),
        });
    }
    response
}

fn clip_str(value: &str, max_chars: usize) -> String {
    value.chars().take(max_chars).collect()
}

/// Java `SmsLogServiceImpl#updateSmsSendResult`：null 字段不更新。
async fn update_sms_send_result<C: ConnectionTrait>(
    db: &C,
    log_id: i64,
    response: SmsSendResp,
) -> Result<()> {
    use sms_log::Column;
    let now = yudao_framework::common::util::time::now();
    let status = if response.success {
        sms_send_status::SUCCESS
    } else {
        sms_send_status::FAILURE
    };
    let mut update = sms_log::Entity::update_many()
        .col_expr(Column::SendStatus, Expr::value(status))
        .col_expr(Column::SendTime, Expr::value(now))
        .col_expr(Column::UpdateTime, Expr::value(now));
    for (column, value, max) in [
        (Column::ApiSendCode, response.api_code, 63),
        (Column::ApiSendMsg, response.api_msg, 255),
        (Column::ApiRequestId, response.api_request_id, 255),
        (Column::ApiSerialNo, response.serial_no, 255),
    ] {
        if let Some(value) = clip(value, max) {
            update = update.col_expr(column, Expr::value(value));
        }
    }
    update
        .filter(Column::Id.eq(log_id))
        .filter(not_deleted(sms_log::Entity))
        .exec(db)
        .await?;
    Ok(())
}

/// 早到回执在 Redis 里暂存的时长（秒）。
const PENDING_RECEIPT_TTL_SECONDS: u64 = 600;

fn pending_receipt_key(channel_code: &str, serial_no: &str) -> String {
    format!("sms_receive_pending:{channel_code}:{serial_no}")
}

/// 暂存的早到回执。
#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct PendingReceipt {
    log_id: Option<i64>,
    success: bool,
    error_code: Option<String>,
    error_msg: Option<String>,
    receive_time: Option<NaiveDateTime>,
}

/// 一条回执按渠道与流水号对应到的日志状态。
enum ReceiptTarget {
    /// 渠道与流水号都对上的日志；`serial_no` 为 `None` 表示日志没有流水号、按日志编号对上的。
    Matched { id: i64, serial_no: Option<String> },
    /// 发送结果还没回写（日志 INIT 且没有流水号），回执先暂存。
    AwaitingSend,
    /// 对不上，跳过。
    Unmatched,
}

/// Java `SmsSendServiceImpl#receiveSmsStatus`：解析渠道回调并逐条更新接收结果。报文不合法时返回系统异常，
/// 其余情况都返回成功（同 Java 的 `CommonResult`；腾讯云要求的 `result`/`errmsg` 应答 Java 同样没有实现）。
///
/// 回调不验签（同 Java）。作为补充约束，每条结果要满足：日志的渠道编码（写日志时记录的实际发送渠道）
/// 与回调渠道一致，且回调里的流水号与发送时记录的 `api_serial_no` 相同。有日志编号的按编号一次查出日志
/// 再比对（Java 只按编号），没有日志编号的（腾讯云）按流水号查。更新时再以渠道与流水号为条件，
/// 流水号缺失或对不上的结果跳过。
///
/// 回执早于发送结果回写时不丢弃，也不依赖渠道重推（各家重推策略不一，华为云、七牛云的未核实）：
/// 能确认属于在途发送的（有日志编号时该日志 INIT 且还没有流水号；腾讯云没有日志编号，要求该渠道
/// 存在这样的在途日志）按「渠道 + 流水号」暂存到 Redis（[`PENDING_RECEIPT_TTL_SECONDS`]），
/// 发送任务回写流水号后取出应用（[`apply_pending_receipt`]）。两边都是先写再查：回执暂存后重查一次日志，
/// 发送任务回写后再取暂存，任一顺序都至少有一方看到对方；重复应用写入同样的值。
pub(super) async fn receive_sms_status(
    db: &DatabaseConnection,
    redis: &RedisConnection,
    channel_code: &str,
    text: &str,
) -> Result<()> {
    let results = parse_receive_status(channel_code, text).map_err(Error::internal)?;
    for result in results {
        let serial_no = result.serial_no.clone().filter(|serial| !serial.is_empty());
        let log_id = result.log_id.filter(|id| *id != 0);
        if serial_no.is_none() && log_id.is_none() {
            tracing::warn!(
                channel_code,
                "[receiveSmsStatus] 回调既没有日志编号也没有流水号，跳过"
            );
            continue;
        }
        let receipt = PendingReceipt {
            log_id,
            success: result.success,
            error_code: result.error_code,
            error_msg: result.error_msg,
            receive_time: result.receive_time,
        };
        match find_receipt_target(db, channel_code, log_id, serial_no.as_deref()).await? {
            // 日志没有流水号（模板或渠道关闭只记录的、发送失败的）：按渠道与日志编号更新，同 Java 按日志编号更新
            ReceiptTarget::Matched {
                id,
                serial_no: None,
            } => {
                apply_receipt(db, id, channel_code, None, &receipt, false).await?;
            }
            ReceiptTarget::Matched {
                id,
                serial_no: Some(serial_no),
            } => {
                let serial_no = serial_no.as_str();
                // 之前暂存而发送任务没能应用的（临时失败）：写库前取快照，本次确实写入后按快照比较删除；
                // 期间并发写入的较新暂存值不同，保留到过期（[`PENDING_RECEIPT_TTL_SECONDS`]）。
                // 快照只用于清理：读取失败时照常写库，不清理暂存（留到过期）；写库后清理失败同样只记警告
                let key = pending_receipt_key(channel_code, serial_no);
                let mut conn = redis.clone();
                let snapshot = match conn.get::<_, Option<String>>(&key).await {
                    Ok(snapshot) => snapshot,
                    Err(error) => {
                        tracing::warn!(
                            channel_code,
                            log_id = id,
                            serial_no,
                            kind = ?error.kind(),
                            "[receiveSmsStatus] 读取暂存回执失败，照常写入接收结果，暂存留到过期"
                        );
                        None
                    }
                };
                let applied =
                    apply_receipt(db, id, channel_code, Some(serial_no), &receipt, false).await?;
                if applied && let Some(snapshot) = snapshot {
                    clear_applied_receipt(redis, &key, &snapshot, channel_code, id, serial_no)
                        .await;
                }
            }
            ReceiptTarget::AwaitingSend => {
                let Some(serial_no) = serial_no.as_deref() else {
                    continue;
                };
                let key = pending_receipt_key(channel_code, serial_no);
                let value = serde_json::to_string(&receipt).map_err(Error::internal)?;
                let mut conn = redis.clone();
                let _: () = conn
                    .set_ex(&key, &value, PENDING_RECEIPT_TTL_SECONDS)
                    .await?;
                tracing::info!(
                    channel_code,
                    log_id,
                    serial_no,
                    "[receiveSmsStatus] 回执早于发送结果回写，暂存待发送任务处理"
                );
                // 暂存后重查：发送任务可能在暂存之前已回写流水号并取过暂存
                if let ReceiptTarget::Matched {
                    id,
                    serial_no: Some(_),
                } = find_receipt_target(db, channel_code, log_id, Some(serial_no)).await?
                    && apply_receipt(db, id, channel_code, Some(serial_no), &receipt, false).await?
                {
                    clear_applied_receipt(redis, &key, &value, channel_code, id, serial_no).await;
                }
            }
            ReceiptTarget::Unmatched => {
                tracing::warn!(
                    channel_code,
                    log_id,
                    serial_no = serial_no.as_deref(),
                    "[receiveSmsStatus] 找不到渠道、日志编号或流水号匹配的短信日志，跳过"
                );
            }
        }
    }
    Ok(())
}

/// 一次查询取回执对应日志的当前状态。有日志编号时按编号取；腾讯云没有日志编号，取该渠道流水号相同的日志
/// 或任一在途日志（INIT 且没有流水号），流水号相同的优先。
async fn find_receipt_target<C: ConnectionTrait>(
    db: &C,
    channel_code: &str,
    log_id: Option<i64>,
    serial_no: Option<&str>,
) -> Result<ReceiptTarget> {
    use sms_log::Column;
    let select = logs().filter(Column::ChannelCode.eq(channel_code));
    let log = match (log_id, serial_no) {
        (Some(log_id), _) => select_one(select.filter(Column::Id.eq(log_id)), db).await?,
        (None, None) => None,
        (None, Some(serial_no)) => {
            select
                .filter(
                    Condition::any().add(Column::ApiSerialNo.eq(serial_no)).add(
                        Condition::all()
                            .add(Column::SendStatus.eq(sms_send_status::INIT))
                            .add(Column::ApiSerialNo.is_null()),
                    ),
                )
                .order_by(Expr::col(Column::ApiSerialNo).is_null(), Order::Asc)
                .order_by_desc(Column::Id)
                .one(db)
                .await?
        }
    };
    let Some(log) = log else {
        return Ok(ReceiptTarget::Unmatched);
    };
    Ok(match log.api_serial_no.as_deref() {
        Some(serial) if Some(serial) == serial_no => ReceiptTarget::Matched {
            id: log.id,
            serial_no: Some(serial.to_owned()),
        },
        // 在途的发送：要有流水号才能暂存
        None if log.send_status == sms_send_status::INIT => {
            if serial_no.is_some() {
                ReceiptTarget::AwaitingSend
            } else {
                ReceiptTarget::Unmatched
            }
        }
        // 不会再有流水号的日志（只记录的 IGNORE、发送失败）：按日志编号更新（腾讯云没有日志编号，查不到这样的日志）
        None if log_id.is_some() => ReceiptTarget::Matched {
            id: log.id,
            serial_no: None,
        },
        _ => ReceiptTarget::Unmatched,
    })
}

/// 值未变时才删除（Lua 比较后删除），不删掉期间写入的较新回执。
async fn delete_if_unchanged(
    redis: &RedisConnection,
    key: &str,
    value: &str,
) -> redis::RedisResult<()> {
    let mut conn = redis.clone();
    let _: i64 = redis::Script::new(
        "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end",
    )
    .key(key)
    .arg(value)
    .invoke_async(&mut conn)
    .await?;
    Ok(())
}

/// 回调写库成功后按值清理暂存。接收结果已落库，清理失败只记阶段与错误种类（不带原始错误），暂存留到过期，
/// 同一批的其余回执照常处理。
async fn clear_applied_receipt(
    redis: &RedisConnection,
    key: &str,
    value: &str,
    channel_code: &str,
    log_id: i64,
    serial_no: &str,
) {
    if let Err(error) = delete_if_unchanged(redis, key, value).await {
        tracing::warn!(
            channel_code,
            log_id,
            serial_no,
            kind = ?error.kind(),
            "[receiveSmsStatus] 接收结果已写入，清理暂存回执失败，暂存留到过期"
        );
    }
}

/// 写入接收结果；以渠道与流水号为条件，日志在查询之后被改动时不误更新。`only_unreceived`：只在还没有
/// 接收结果时写入（发送任务应用暂存回执时，不覆盖期间直接写入的回执）。返回是否更新。
async fn apply_receipt<C: ConnectionTrait>(
    db: &C,
    log_id: i64,
    channel_code: &str,
    serial_no: Option<&str>,
    receipt: &PendingReceipt,
    only_unreceived: bool,
) -> Result<bool> {
    use sms_log::Column;
    let status = if receipt.success {
        sms_receive_status::SUCCESS
    } else {
        sms_receive_status::FAILURE
    };
    let mut update = sms_log::Entity::update_many()
        .col_expr(Column::ReceiveStatus, Expr::value(status))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    if let Some(receive_time) = receipt.receive_time {
        update = update.col_expr(Column::ReceiveTime, Expr::value(receive_time));
    }
    if let Some(code) = clip(receipt.error_code.clone(), 63) {
        update = update.col_expr(Column::ApiReceiveCode, Expr::value(code));
    }
    if let Some(message) = clip(receipt.error_msg.clone(), 255) {
        update = update.col_expr(Column::ApiReceiveMsg, Expr::value(message));
    }
    if only_unreceived {
        update = update.filter(Column::ReceiveStatus.eq(sms_receive_status::INIT));
    }
    let rows = update
        .filter(Column::Id.eq(log_id))
        .filter(Column::ChannelCode.eq(channel_code))
        .filter(match serial_no {
            Some(serial_no) => Column::ApiSerialNo.eq(serial_no),
            None => Column::ApiSerialNo.is_null(),
        })
        .filter(not_deleted(sms_log::Entity))
        .exec(db)
        .await?
        .rows_affected;
    if rows == 0 {
        tracing::warn!(
            channel_code,
            log_id,
            serial_no,
            "[receiveSmsStatus] 日志在匹配后已变化或已有接收结果，未更新"
        );
    }
    Ok(rows > 0)
}

/// 发送任务回写流水号后，取出同一渠道、流水号的暂存回执并应用。暂存带日志编号时要与本日志一致。
///
/// 写库成功（或日志已有接收结果）后才按值比较删除暂存；写库失败时暂存保留到过期，渠道重推同一回执时直接
/// 匹配写入并清掉暂存。本地不另外重试。
async fn apply_pending_receipt(
    db: &DatabaseConnection,
    redis: &RedisConnection,
    channel_code: &str,
    log_id: i64,
    serial_no: &str,
) -> Result<()> {
    let key = pending_receipt_key(channel_code, serial_no);
    let mut conn = redis.clone();
    let value: Option<String> = conn.get(&key).await?;
    let Some(value) = value else {
        return Ok(());
    };
    let receipt: PendingReceipt = match serde_json::from_str(&value) {
        Ok(receipt) => receipt,
        Err(_) => {
            tracing::warn!(log_id, "[doSendSms] 暂存的回执格式不正确，丢弃");
            return Ok(delete_if_unchanged(redis, &key, &value).await?);
        }
    };
    if receipt.log_id.is_some_and(|id| id != log_id) {
        tracing::warn!(
            log_id,
            receipt_log_id = ?receipt.log_id,
            "[doSendSms] 暂存回执的日志编号与本次发送不符，丢弃"
        );
        return Ok(delete_if_unchanged(redis, &key, &value).await?);
    }
    tracing::info!(log_id, serial_no, "[doSendSms] 应用暂存的早到回执");
    apply_receipt(db, log_id, channel_code, Some(serial_no), &receipt, true).await?;
    Ok(delete_if_unchanged(redis, &key, &value).await?)
}

#[cfg(test)]
mod tests {
    use super::{SmsSendResp, clip, persisted_send_result};

    #[test]
    fn failure_message_maps_to_code() {
        let failed = |code: Option<&str>| SmsSendResp {
            success: false,
            api_code: code.map(Into::into),
            api_msg: Some("厂商原文 mobile=13800000000".into()),
            ..SmsSendResp::default()
        };
        let persisted = persisted_send_result(failed(Some("isv.BUSINESS_LIMIT_CONTROL")));
        assert_eq!(
            persisted.api_msg.as_deref(),
            Some("渠道返回失败，错误码 isv.BUSINESS_LIMIT_CONTROL")
        );
        assert_eq!(
            persisted.api_code.as_deref(),
            Some("isv.BUSINESS_LIMIT_CONTROL")
        );
        assert_eq!(
            persisted_send_result(failed(None)).api_msg.as_deref(),
            Some("渠道返回失败")
        );
        let ok = SmsSendResp {
            success: true,
            api_msg: Some("OK".into()),
            ..SmsSendResp::default()
        };
        assert_eq!(persisted_send_result(ok).api_msg.as_deref(), Some("OK"));
    }

    #[test]
    fn clip_counts_chars() {
        assert_eq!(clip(Some("短信超长".into()), 2).as_deref(), Some("短信"));
        assert_eq!(clip(Some("ok".into()), 2).as_deref(), Some("ok"));
        assert_eq!(clip(None, 2), None);
    }
}
