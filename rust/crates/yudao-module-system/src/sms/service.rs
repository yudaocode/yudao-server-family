//! Java `SmsChannelServiceImpl`、`SmsTemplateServiceImpl`、`SmsLogServiceImpl`、`SmsSendServiceImpl`
//! 与对应 Mapper。三张表都忽略租户（`@TenantIgnore`，表没有 `tenant_id`）。
//!
//! 与 Java 的差异：
//! - 不实现 `sms_template:{code}` 缓存，每次查库；渠道客户端每次按库里的配置新建（Java 进程内缓存，按
//!   `equals` 刷新配置但不会因渠道编码变化而换实现类）；
//! - 回调更新接收结果时，除日志编号外还要求渠道编码与发送时记录的流水号一致，见 [`receive_sms_status`]；
//! - 写入日志的接口文本按列宽截断，避免超长的错误信息使回写失败、日志停在初始化状态；
//! - 认证验证码短信的日志正文与参数遮蔽验证码（[`MASKED_VALUE`]），日志的渠道编码取实际发送的渠道。

use std::collections::BTreeMap;

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, DatabaseConnection, EntityTrait,
    PaginatorTrait, QueryFilter, QueryOrder,
};
use serde_json::Value;
use yudao_framework::db::{mark_deleted, not_deleted, select_one};
use yudao_framework::error::global;
use yudao_framework::web::{PageParam, PageResult, paginate};
use yudao_framework::{Error, Result};

use super::client::{
    SmsClient, SmsHttp, SmsParam, SmsSendResp, audit_status, parse_receive_status,
};
use super::dto::{
    ChannelPageQuery, LogPageQuery, SmsChannelSaveReqVo, SmsTemplateSaveReqVo, TemplatePageQuery,
};
use crate::dict::dict_type::repo::between;
use crate::entity::{sms_channel, sms_log, sms_template};
use crate::enums::common_status;
use crate::error_code::{
    SMS_CHANNEL_DISABLE, SMS_CHANNEL_HAS_CHILDREN, SMS_CHANNEL_NOT_EXISTS,
    SMS_SEND_MOBILE_NOT_EXISTS, SMS_SEND_MOBILE_TEMPLATE_PARAM_MISS, SMS_SEND_TEMPLATE_NOT_EXISTS,
    SMS_TEMPLATE_API_AUDIT_CHECKING, SMS_TEMPLATE_API_AUDIT_FAIL, SMS_TEMPLATE_API_ERROR,
    SMS_TEMPLATE_API_NOT_FOUND, SMS_TEMPLATE_CODE_DUPLICATE, SMS_TEMPLATE_NOT_EXISTS,
};
use crate::notify::{format_template_content, parse_template_content_params};

/// Java `SmsSendStatusEnum`。
pub(crate) mod send_status {
    pub(crate) const INIT: i16 = 0;
    pub(crate) const SUCCESS: i16 = 10;
    pub(crate) const FAILURE: i16 = 20;
    pub(crate) const IGNORE: i16 = 30;
}

/// Java `SmsReceiveStatusEnum`。
pub(crate) mod receive_status {
    pub(crate) const INIT: i16 = 0;
    pub(crate) const SUCCESS: i16 = 10;
    pub(crate) const FAILURE: i16 = 20;
}

/// 短信日志里代替认证验证码的文字。
pub(crate) const MASKED_VALUE: &str = "******";

/// Java `@Mapper` 的 `LIKE '%x%'` 条件只在非空串时生效。
fn non_empty(value: Option<String>) -> Option<String> {
    value.filter(|value| !value.is_empty())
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
    let now = yudao_framework::time::now();
    let model = sms_channel::ActiveModel {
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
    Ok(sms_channel::Entity::insert(model)
        .exec_with_returning(db)
        .await?
        .id)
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
            Expr::value(yudao_framework::time::now()),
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

pub(super) async fn delete_sms_channel<C: ConnectionTrait>(db: &C, id: i64) -> Result<()> {
    validate_sms_channel_exists(db, Some(id)).await?;
    validate_no_template(db, id).await?;
    mark_channels_deleted(db, &[id]).await
}

/// 逐个校验模板引用，不校验是否存在（同 Java）。
pub(super) async fn delete_sms_channel_list<C: ConnectionTrait>(db: &C, ids: &[i64]) -> Result<()> {
    for id in ids {
        validate_no_template(db, *id).await?;
    }
    mark_channels_deleted(db, ids).await
}

async fn mark_channels_deleted<C: ConnectionTrait>(db: &C, ids: &[i64]) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted(sms_channel::Entity::update_many())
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
    if let Some(signature) = non_empty(query.signature) {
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
        audit_status::SUCCESS => Ok(()),
        audit_status::CHECKING => Err(Error::service(SMS_TEMPLATE_API_AUDIT_CHECKING)),
        audit_status::FAIL => Err(Error::service_args(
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
    let now = yudao_framework::time::now();
    let model = sms_template::ActiveModel {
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
    Ok(sms_template::Entity::insert(model)
        .exec_with_returning(db)
        .await?
        .id)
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
            Expr::value(yudao_framework::time::now()),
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

pub(super) async fn delete_sms_template<C: ConnectionTrait>(db: &C, id: i64) -> Result<()> {
    validate_sms_template_exists(db, Some(id)).await?;
    delete_sms_template_list(db, &[id]).await
}

/// 不校验是否存在（同 Java）。
pub(super) async fn delete_sms_template_list<C: ConnectionTrait>(
    db: &C,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted(sms_template::Entity::update_many())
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
    if let Some(code) = non_empty(query.code) {
        select = select.filter(Column::Code.contains(code));
    }
    if let Some(content) = non_empty(query.content) {
        select = select.filter(Column::Content.contains(content));
    }
    if let Some(api_template_id) = non_empty(query.api_template_id) {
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
    Ok(logs().filter(sms_log::Column::Id.eq(id)).one(db).await?)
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
    if let Some(mobile) = non_empty(query.mobile) {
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
    paginate(select.order_by_desc(Column::Id), db, page).await
}

// ========== 发送 ==========

/// 异步发送的任务（Java `SmsSendMessage`）。
struct SmsSendMessage {
    log_id: i64,
    mobile: String,
    channel_id: i64,
    api_template_id: String,
    params: Vec<SmsParam>,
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
    db: &DatabaseConnection,
    http: &SmsHttp,
    operator: Option<String>,
    mobile: Option<&str>,
    user_id: Option<i64>,
    user_type: Option<i16>,
    template_code: &str,
    template_params: Option<&BTreeMap<String, Value>>,
    log_masked_key: Option<&str>,
) -> Result<i64> {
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
            channel_id: template.channel_id,
            api_template_id: template.api_template_id.clone(),
            params,
        };
        tokio::spawn(do_send_sms(db.clone(), http.clone(), message));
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
    let now = yudao_framework::time::now();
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
            send_status::INIT
        } else {
            send_status::IGNORE
        }),
        send_time: Set(None),
        api_send_code: Set(None),
        api_send_msg: Set(None),
        api_request_id: Set(None),
        api_serial_no: Set(None),
        receive_status: Set(receive_status::INIT),
        receive_time: Set(None),
        api_receive_code: Set(None),
        api_receive_msg: Set(None),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    Ok(sms_log::Entity::insert(model)
        .exec_with_returning(db)
        .await?
        .id)
}

/// Java `SmsSendServiceImpl#doSendSms`：创建客户端失败（渠道已删除、配置不合法）时只记日志，发送日志停在
/// INIT（与 Java 在 try 之外抛异常一致）；发送异常记为失败，编码 `EXCEPTION`。
async fn do_send_sms(db: DatabaseConnection, http: SmsHttp, message: SmsSendMessage) {
    let client = match get_sms_client(&db, &http, message.channel_id).await {
        Ok(client) => client,
        Err(error) => {
            tracing::warn!(
                log_id = message.log_id,
                channel_id = message.channel_id,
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
        Ok(response) => response,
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
    if let Err(error) = update_sms_send_result(&db, message.log_id, response).await {
        tracing::warn!(log_id = message.log_id, %error, "[doSendSms] 回写发送结果失败");
    }
}

/// Java `SmsLogServiceImpl#updateSmsSendResult`：null 字段不更新。
async fn update_sms_send_result<C: ConnectionTrait>(
    db: &C,
    log_id: i64,
    response: SmsSendResp,
) -> Result<()> {
    use sms_log::Column;
    let now = yudao_framework::time::now();
    let status = if response.success {
        send_status::SUCCESS
    } else {
        send_status::FAILURE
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

/// Java `SmsSendServiceImpl#receiveSmsStatus`：解析渠道回调并逐条更新接收结果。报文不合法时返回系统异常。
///
/// 回调不验签（同 Java）。作为补充约束，每条结果要满足：日志的渠道编码与回调渠道一致，且回调里的流水号
/// 与发送时记录的 `api_serial_no` 相同；有日志编号的按编号与流水号共同定位（Java 只按编号），没有日志编号的
/// （腾讯云）按流水号定位。流水号缺失或对不上的结果跳过，不更新任何日志。
///
/// 回执早于发送结果回写时（按日志编号与渠道找到日志，但仍是 INIT 且没有流水号），其余结果照常更新，
/// 整体返回 423「请求失败，请稍后重试」，让渠道按自己的策略重推，不当作成功丢弃；重推时已更新的结果
/// 重复写入同样的值。没有日志编号的腾讯云回执无法区分「早到」与「对不上」，仍跳过。
pub(super) async fn receive_sms_status<C: ConnectionTrait>(
    db: &C,
    channel_code: &str,
    text: &str,
) -> Result<()> {
    let results = parse_receive_status(channel_code, text).map_err(Error::internal)?;
    let mut pending = false;
    for result in results {
        let Some(serial_no) = result.serial_no.filter(|serial| !serial.is_empty()) else {
            tracing::warn!(channel_code, log_id = ?result.log_id, "[receiveSmsStatus] 回调缺少流水号，跳过");
            continue;
        };
        use sms_log::Column;
        let mut select = logs()
            .filter(Column::ChannelCode.eq(channel_code))
            .filter(Column::ApiSerialNo.eq(serial_no.as_str()));
        if let Some(log_id) = result.log_id.filter(|id| *id != 0) {
            select = select.filter(Column::Id.eq(log_id));
        }
        let Some(log) = select_one(select, db).await? else {
            if let Some(log_id) = result.log_id.filter(|id| *id != 0)
                && is_awaiting_send_result(db, channel_code, log_id).await?
            {
                tracing::info!(
                    channel_code,
                    log_id,
                    serial_no,
                    "[receiveSmsStatus] 回执早于发送结果回写，请渠道稍后重推"
                );
                pending = true;
                continue;
            }
            tracing::warn!(
                channel_code,
                log_id = ?result.log_id,
                serial_no,
                "[receiveSmsStatus] 找不到渠道与流水号都匹配的短信日志，跳过"
            );
            continue;
        };
        let status = if result.success {
            receive_status::SUCCESS
        } else {
            receive_status::FAILURE
        };
        let mut update = sms_log::Entity::update_many()
            .col_expr(Column::ReceiveStatus, Expr::value(status))
            .col_expr(
                Column::UpdateTime,
                Expr::value(yudao_framework::time::now()),
            );
        if let Some(receive_time) = result.receive_time {
            update = update.col_expr(Column::ReceiveTime, Expr::value(receive_time));
        }
        if let Some(code) = clip(result.error_code, 63) {
            update = update.col_expr(Column::ApiReceiveCode, Expr::value(code));
        }
        if let Some(message) = clip(result.error_msg, 255) {
            update = update.col_expr(Column::ApiReceiveMsg, Expr::value(message));
        }
        update
            .filter(Column::Id.eq(log.id))
            .filter(not_deleted(sms_log::Entity))
            .exec(db)
            .await?;
    }
    if pending {
        return Err(Error::service(global::LOCKED));
    }
    Ok(())
}

/// 日志属于该渠道、仍在等待发送结果（INIT 且还没有流水号）。
async fn is_awaiting_send_result<C: ConnectionTrait>(
    db: &C,
    channel_code: &str,
    log_id: i64,
) -> Result<bool> {
    use sms_log::Column;
    let count = logs()
        .filter(Column::Id.eq(log_id))
        .filter(Column::ChannelCode.eq(channel_code))
        .filter(Column::SendStatus.eq(send_status::INIT))
        .filter(Column::ApiSerialNo.is_null())
        .count(db)
        .await?;
    Ok(count > 0)
}

#[cfg(test)]
mod tests {
    use super::clip;

    #[test]
    fn clip_counts_chars() {
        assert_eq!(clip(Some("短信超长".into()), 2).as_deref(), Some("短信"));
        assert_eq!(clip(Some("ok".into()), 2).as_deref(), Some("ok"));
        assert_eq!(clip(None, 2), None);
    }
}
