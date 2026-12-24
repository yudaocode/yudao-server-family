//! Java `MailAccountServiceImpl`、`MailTemplateServiceImpl`、`MailLogServiceImpl`、`MailSendServiceImpl`
//! 与对应 Mapper。三张表都忽略租户（`@TenantIgnore`）。

use std::collections::BTreeMap;
use std::sync::Arc;

use sea_orm::sea_query::Expr;
use sea_orm::{
    ActiveValue::Set, ColumnTrait, ConnectionTrait, DatabaseConnection, EntityTrait,
    PaginatorTrait, QueryFilter, QueryOrder,
};
use serde_json::Value;
use yudao_framework::common::enums::{common_status, user_type};
use yudao_framework::common::pojo::{PageParam, PageResult};
use yudao_framework::common::util::str::has_text;
use yudao_framework::common::util::str::is_hutool_blank;
use yudao_framework::db::{find_in_set, mark_deleted_by, not_deleted, select_one};
use yudao_framework::mq::LocalEvent;
use yudao_framework::tenant::TenantCtx;
use yudao_framework::web::paginate;
use yudao_framework::{Error, Result};

use super::dto::{
    AccountPageQuery, LogPageQuery, MailAccountSaveReqVo, MailTemplateSaveReqVo,
    MailTemplateSendReqVo, TemplatePageQuery,
};
use super::format::{
    format_mail_template_content, format_mail_title, is_email, parse_title_and_content_params,
};
use super::sender::{self, MailSendMessage};
use crate::dict::dict_type::repo::between;
use crate::entity::{mail_account, mail_log, mail_template};
use crate::enums::error_code::{
    MAIL_ACCOUNT_NOT_EXISTS, MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS, MAIL_SEND_MAIL_NOT_EXISTS,
    MAIL_SEND_TEMPLATE_PARAM_MISS, MAIL_TEMPLATE_CODE_EXISTS, MAIL_TEMPLATE_NOT_EXISTS,
};
use crate::enums::mail_send_status;
use crate::user::repo as user_repo;

/// `send_exception` 列为 `varchar(4096)`。
const SEND_EXCEPTION_MAX_CHARS: usize = 4096;

/// Java `likeIfPresent`：只含空白的条件不生效。
fn like_text(value: Option<String>) -> Option<String> {
    value.filter(|value| has_text(value))
}

// ========== 邮箱账号 ==========

fn accounts() -> sea_orm::Select<mail_account::Entity> {
    mail_account::Entity::find().filter(not_deleted(mail_account::Entity))
}

pub(super) async fn get_mail_account<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<mail_account::Model>> {
    Ok(accounts()
        .filter(mail_account::Column::Id.eq(id))
        .one(db)
        .await?)
}

async fn validate_mail_account_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<i64> {
    let Some(id) = id else {
        return Err(Error::service(MAIL_ACCOUNT_NOT_EXISTS));
    };
    get_mail_account(db, id)
        .await?
        .map(|_| id)
        .ok_or_else(|| Error::service(MAIL_ACCOUNT_NOT_EXISTS))
}

pub(super) async fn create_mail_account<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: MailAccountSaveReqVo,
) -> Result<i64> {
    let now = yudao_framework::common::util::time::now();
    let model = mail_account::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        mail: Set(req.mail.unwrap_or_default()),
        username: Set(req.username.unwrap_or_default()),
        password: Set(req.password.unwrap_or_default()),
        host: Set(req.host.unwrap_or_default()),
        port: Set(req.port.unwrap_or_default()),
        ssl_enable: Set(req.ssl_enable.unwrap_or_default()),
        starttls_enable: Set(req.starttls_enable.unwrap_or_default()),
        timeout: Set(req.timeout.unwrap_or_default()),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    yudao_framework::db::insert_get_id(db, model).await
}

/// 字段都已校验非 null，整行更新。
pub(super) async fn update_mail_account<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: MailAccountSaveReqVo,
) -> Result<()> {
    let id = validate_mail_account_exists(db, req.id).await?;
    use mail_account::Column;
    mail_account::Entity::update_many()
        .col_expr(Column::Mail, Expr::value(req.mail.unwrap_or_default()))
        .col_expr(
            Column::Username,
            Expr::value(req.username.unwrap_or_default()),
        )
        .col_expr(
            Column::Password,
            Expr::value(req.password.unwrap_or_default()),
        )
        .col_expr(Column::Host, Expr::value(req.host.unwrap_or_default()))
        .col_expr(Column::Port, Expr::value(req.port.unwrap_or_default()))
        .col_expr(
            Column::SslEnable,
            Expr::value(req.ssl_enable.unwrap_or_default()),
        )
        .col_expr(
            Column::StarttlsEnable,
            Expr::value(req.starttls_enable.unwrap_or_default()),
        )
        .col_expr(
            Column::Timeout,
            Expr::value(req.timeout.unwrap_or_default()),
        )
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        )
        .filter(Column::Id.eq(id))
        .filter(not_deleted(mail_account::Entity))
        .exec(db)
        .await?;
    Ok(())
}

/// Java `MailTemplateMapper#selectCountByAccountId`。
async fn count_templates_by_account<C: ConnectionTrait>(db: &C, account_id: i64) -> Result<u64> {
    Ok(templates()
        .filter(mail_template::Column::AccountId.eq(account_id))
        .count(db)
        .await?)
}

async fn validate_no_template<C: ConnectionTrait>(db: &C, account_id: i64) -> Result<()> {
    if count_templates_by_account(db, account_id).await? > 0 {
        return Err(Error::service(MAIL_ACCOUNT_RELATE_TEMPLATE_EXISTS));
    }
    Ok(())
}

pub(super) async fn delete_mail_account<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    validate_mail_account_exists(db, Some(id)).await?;
    validate_no_template(db, id).await?;
    mark_accounts_deleted(db, operator, &[id]).await
}

/// 逐个校验模板引用，不校验是否存在（同 Java）。
pub(super) async fn delete_mail_account_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    for id in ids {
        validate_no_template(db, *id).await?;
    }
    mark_accounts_deleted(db, operator, ids).await
}

/// Java `deleteById`/`deleteByIds` 带更新填充：`updater`、`update_time`。
async fn mark_accounts_deleted<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(mail_account::Entity::update_many(), operator)
        .filter(mail_account::Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_mail_account_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: AccountPageQuery,
) -> Result<PageResult<mail_account::Model>> {
    use mail_account::Column;
    let mut select = accounts();
    if let Some(mail) = like_text(query.mail) {
        select = select.filter(Column::Mail.contains(mail));
    }
    if let Some(username) = like_text(query.username) {
        select = select.filter(Column::Username.contains(username));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// Java `selectList()`，不排序。
pub(super) async fn get_mail_account_list<C: ConnectionTrait>(
    db: &C,
) -> Result<Vec<mail_account::Model>> {
    Ok(accounts().all(db).await?)
}

// ========== 邮件模板 ==========

fn templates() -> sea_orm::Select<mail_template::Entity> {
    mail_template::Entity::find().filter(not_deleted(mail_template::Entity))
}

pub(super) async fn get_mail_template<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<mail_template::Model>> {
    Ok(templates()
        .filter(mail_template::Column::Id.eq(id))
        .one(db)
        .await?)
}

async fn get_mail_template_by_code<C: ConnectionTrait>(
    db: &C,
    code: &str,
) -> Result<Option<mail_template::Model>> {
    select_one(templates().filter(mail_template::Column::Code.eq(code)), db).await
}

async fn validate_mail_template_exists<C: ConnectionTrait>(db: &C, id: Option<i64>) -> Result<i64> {
    let Some(id) = id else {
        return Err(Error::service(MAIL_TEMPLATE_NOT_EXISTS));
    };
    get_mail_template(db, id)
        .await?
        .map(|_| id)
        .ok_or_else(|| Error::service(MAIL_TEMPLATE_NOT_EXISTS))
}

/// Java `validateCodeUnique`：同编码的模板存在，且是新增或编号不同时报错。
async fn validate_code_unique<C: ConnectionTrait>(
    db: &C,
    id: Option<i64>,
    code: &str,
) -> Result<()> {
    let Some(existing) = get_mail_template_by_code(db, code).await? else {
        return Ok(());
    };
    if id != Some(existing.id) {
        return Err(Error::service_args(MAIL_TEMPLATE_CODE_EXISTS, &[&code]));
    }
    Ok(())
}

fn params_json(title: &str, content: &str) -> Result<String> {
    serde_json::to_string(&parse_title_and_content_params(title, content)).map_err(Error::internal)
}

pub(super) async fn create_mail_template<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: MailTemplateSaveReqVo,
) -> Result<i64> {
    let code = req.code.unwrap_or_default();
    validate_code_unique(db, None, &code).await?;
    let title = req.title.unwrap_or_default();
    let content = req.content.unwrap_or_default();
    let now = yudao_framework::common::util::time::now();
    let model = mail_template::ActiveModel {
        id: yudao_framework::db::request_id(db.get_database_backend(), req.id),
        name: Set(req.name.unwrap_or_default()),
        code: Set(code),
        account_id: Set(req.account_id.unwrap_or_default()),
        nickname: Set(req.nickname),
        params: Set(params_json(&title, &content)?),
        title: Set(title),
        content: Set(content),
        status: Set(status_column(req.status)?),
        remark: Set(req.remark),
        creator: Set(operator.clone()),
        updater: Set(operator),
        create_time: Set(now),
        update_time: Set(now),
        ..Default::default()
    };
    yudao_framework::db::insert_get_id(db, model).await
}

/// `status` 是 `tinyint`：Java 写入超出范围的值时数据库报错（系统异常），这里同样报系统异常。
fn status_column(status: Option<i32>) -> Result<i16> {
    i16::try_from(status.unwrap_or_default())
        .map_err(|_| Error::internal("status 超出 tinyint 范围"))
}

/// `nickname`、`remark` 为 null 时不更新（MyBatis-Plus `updateById` 跳过 null）。
pub(super) async fn update_mail_template<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    req: MailTemplateSaveReqVo,
) -> Result<()> {
    let id = validate_mail_template_exists(db, req.id).await?;
    let code = req.code.unwrap_or_default();
    validate_code_unique(db, Some(id), &code).await?;
    let title = req.title.unwrap_or_default();
    let content = req.content.unwrap_or_default();
    use mail_template::Column;
    let mut update = mail_template::Entity::update_many()
        .col_expr(Column::Name, Expr::value(req.name.unwrap_or_default()))
        .col_expr(Column::Code, Expr::value(code))
        .col_expr(
            Column::AccountId,
            Expr::value(req.account_id.unwrap_or_default()),
        )
        .col_expr(Column::Params, Expr::value(params_json(&title, &content)?))
        .col_expr(Column::Title, Expr::value(title))
        .col_expr(Column::Content, Expr::value(content))
        .col_expr(Column::Status, Expr::value(status_column(req.status)?))
        .col_expr(Column::Updater, Expr::value(operator))
        .col_expr(
            Column::UpdateTime,
            Expr::value(yudao_framework::common::util::time::now()),
        );
    if let Some(nickname) = req.nickname {
        update = update.col_expr(Column::Nickname, Expr::value(nickname));
    }
    if let Some(remark) = req.remark {
        update = update.col_expr(Column::Remark, Expr::value(remark));
    }
    update
        .filter(Column::Id.eq(id))
        .filter(not_deleted(mail_template::Entity))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn delete_mail_template<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    id: i64,
) -> Result<()> {
    validate_mail_template_exists(db, Some(id)).await?;
    delete_mail_template_list(db, operator, &[id]).await
}

/// 不校验是否存在（同 Java）。`deleteById`/`deleteByIds` 带更新填充。
pub(super) async fn delete_mail_template_list<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    ids: &[i64],
) -> Result<()> {
    if ids.is_empty() {
        return Ok(());
    }
    mark_deleted_by(mail_template::Entity::update_many(), operator)
        .filter(mail_template::Column::Id.is_in(ids.iter().copied()))
        .exec(db)
        .await?;
    Ok(())
}

pub(super) async fn get_mail_template_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: TemplatePageQuery,
) -> Result<PageResult<mail_template::Model>> {
    use mail_template::Column;
    let mut select = templates();
    if let Some(status) = query.status {
        select = select.filter(Column::Status.eq(status));
    }
    if let Some(code) = like_text(query.code) {
        select = select.filter(Column::Code.contains(code));
    }
    if let Some(name) = like_text(query.name) {
        select = select.filter(Column::Name.contains(name));
    }
    if let Some(account_id) = query.account_id {
        select = select.filter(Column::AccountId.eq(account_id));
    }
    select = select.filter(between(Column::CreateTime, query.create_time));
    paginate(select.order_by_desc(Column::Id), db, page).await
}

/// Java `getMailTemplateListByStatus(ENABLE)`。
pub(super) async fn get_enabled_mail_templates<C: ConnectionTrait>(
    db: &C,
) -> Result<Vec<mail_template::Model>> {
    Ok(templates()
        .filter(mail_template::Column::Status.eq(common_status::ENABLE))
        .all(db)
        .await?)
}

// ========== 邮件日志 ==========

fn logs() -> sea_orm::Select<mail_log::Entity> {
    mail_log::Entity::find().filter(not_deleted(mail_log::Entity))
}

pub(super) async fn get_mail_log<C: ConnectionTrait>(
    db: &C,
    id: i64,
) -> Result<Option<mail_log::Model>> {
    Ok(logs().filter(mail_log::Column::Id.eq(id)).one(db).await?)
}

/// `toMail` 不是模糊匹配，而是 `to_mails` 逗号列表中的某一项（`FIND_IN_SET`），非空白时生效。
pub(super) async fn get_mail_log_page<C: ConnectionTrait>(
    db: &C,
    page: PageParam,
    query: LogPageQuery,
) -> Result<PageResult<mail_log::Model>> {
    use mail_log::Column;
    let mut select = logs();
    if let Some(user_id) = query.user_id {
        select = select.filter(Column::UserId.eq(user_id));
    }
    if let Some(user_type) = query.user_type {
        select = select.filter(Column::UserType.eq(user_type));
    }
    if let Some(account_id) = query.account_id {
        select = select.filter(Column::AccountId.eq(account_id));
    }
    if let Some(template_id) = query.template_id {
        select = select.filter(Column::TemplateId.eq(template_id));
    }
    if let Some(send_status) = query.send_status {
        select = select.filter(Column::SendStatus.eq(send_status));
    }
    select = select.filter(between(Column::SendTime, query.send_time));
    if let Some(to_mail) = query
        .to_mail
        .filter(|mail| !mail.chars().all(is_hutool_blank))
    {
        select = select.filter(find_in_set(db.get_database_backend(), "to_mails", to_mail));
    }
    paginate(select.order_by_desc(Column::Id), db, page).await
}

// ========== 发送 ==========

/// 按出现顺序去重（Java `LinkedHashSet`），丢弃不合法的邮箱。
fn collect_mails(target: &mut Vec<String>, mails: Option<Vec<Option<String>>>) {
    for mail in mails.into_iter().flatten().flatten() {
        if is_email(Some(&mail)) && !target.contains(&mail) {
            target.push(mail);
        }
    }
}

/// Java `MailTemplateController#sendMail` → `sendSingleMailToAdmin(getLoginUserId(), ...)`：
/// 当前管理员的邮箱（合法时）排在收件人最前。返回日志编号。
///
/// 校验、写日志都在调用线程完成；模板开启时写入 INIT 日志后在后台任务里发送，结果回写日志
/// （Java 用 Spring 事件 + `@Async`）。没有事务：校验失败不写日志。
pub(super) async fn send_single_mail_to_admin(
    db: &DatabaseConnection,
    events: &LocalEvent<MailSendMessage>,
    tenant: &TenantCtx,
    operator: Option<String>,
    user_id: i64,
    req: MailTemplateSendReqVo,
) -> Result<i64> {
    // 1.1 模板
    let template_code = req.template_code.unwrap_or_default();
    let template = get_mail_template_by_code(db, &template_code)
        .await?
        .ok_or_else(|| Error::service(MAIL_TEMPLATE_NOT_EXISTS))?;
    // 1.2 账号
    let account = get_mail_account(db, template.account_id)
        .await?
        .ok_or_else(|| Error::service(MAIL_ACCOUNT_NOT_EXISTS))?;
    // 1.3 参数：Java 在 templateParams 为 null 时 NPE 或插入非空列失败，同为系统异常
    let Some(params) = req.template_params else {
        return Err(Error::internal("templateParams 不能为空"));
    };
    let keys: Vec<String> = serde_json::from_str(&template.params).unwrap_or_default();
    for key in keys {
        if params.get(&key).is_none_or(Value::is_null) {
            return Err(Error::service_args(MAIL_SEND_TEMPLATE_PARAM_MISS, &[&key]));
        }
    }

    // 2. 收件人：管理员本人的邮箱按租户读取（发送人就是本人，不按数据权限过滤）
    let user_mail = user_repo::select_by_id(db, tenant, user_id)
        .await?
        .and_then(|user| user.email);
    let mut to_mails = Vec::new();
    let mut cc_mails = Vec::new();
    let mut bcc_mails = Vec::new();
    collect_mails(&mut to_mails, Some(vec![user_mail]));
    collect_mails(&mut to_mails, req.to_mails);
    collect_mails(&mut cc_mails, req.cc_mails);
    collect_mails(&mut bcc_mails, req.bcc_mails);
    if to_mails.is_empty() {
        return Err(Error::service(MAIL_SEND_MAIL_NOT_EXISTS));
    }

    // 3. 写日志；模板关闭时只记录、不发送
    let is_send = template.status == common_status::ENABLE;
    let title = format_mail_title(&template.title, &params);
    let content = format_mail_template_content(&template.content, &params);
    let log_id = create_mail_log(
        db,
        operator,
        Some(user_id),
        Some(user_type::ADMIN),
        &to_mails,
        &cc_mails,
        &bcc_mails,
        &account,
        &template,
        &content,
        &params,
        is_send,
    )
    .await?;
    if is_send {
        let message = MailSendMessage {
            log_id,
            to_mails,
            cc_mails,
            bcc_mails,
            account_id: account.id,
            nickname: template.nickname,
            title,
            content,
        };
        events.publish(message);
    }
    Ok(log_id)
}

/// Java `MailLogServiceImpl#createMailLog`。`template_title` 保存模板原始标题（Java 现状）。
#[allow(clippy::too_many_arguments)] // 与 Java createMailLog 的参数一一对应
async fn create_mail_log<C: ConnectionTrait>(
    db: &C,
    operator: Option<String>,
    user_id: Option<i64>,
    user_type: Option<i16>,
    to_mails: &[String],
    cc_mails: &[String],
    bcc_mails: &[String],
    account: &mail_account::Model,
    template: &mail_template::Model,
    content: &str,
    params: &BTreeMap<String, Value>,
    is_send: bool,
) -> Result<i64> {
    let now = yudao_framework::common::util::time::now();
    let model = mail_log::ActiveModel {
        user_id: Set(user_id),
        user_type: Set(user_type),
        to_mails: Set(to_mails.join(",")),
        cc_mails: Set(Some(cc_mails.join(","))),
        bcc_mails: Set(Some(bcc_mails.join(","))),
        account_id: Set(account.id),
        from_mail: Set(account.mail.clone()),
        template_id: Set(template.id),
        template_code: Set(template.code.clone()),
        template_nickname: Set(template.nickname.clone()),
        template_title: Set(template.title.clone()),
        template_content: Set(content.to_string()),
        template_params: Set(serde_json::to_string(params).map_err(Error::internal)?),
        send_status: Set(if is_send {
            mail_send_status::INIT
        } else {
            mail_send_status::IGNORE
        }),
        send_time: Set(None),
        send_message_id: Set(None),
        send_exception: Set(None),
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

/// Java `MailSendServiceImpl#doSendMail`：重新读取账号（读不到或读库失败时只记日志，发送日志停在 INIT，
/// 与 Java 在 try 之外抛异常一致），然后发送并回写结果。
pub(crate) async fn do_send_mail(db: DatabaseConnection, message: Arc<MailSendMessage>) {
    let account = match get_mail_account(&db, message.account_id).await {
        Ok(Some(account)) => account,
        Ok(None) => {
            tracing::warn!(
                log_id = message.log_id,
                account_id = message.account_id,
                "[doSendMail] 邮箱账号不存在，日志保持初始化状态"
            );
            return;
        }
        Err(error) => {
            tracing::warn!(log_id = message.log_id, %error, "[doSendMail] 读取邮箱账号失败");
            return;
        }
    };
    let result = sender::send(&account, &message).await;
    if let Err(error) = update_mail_send_result(&db, message.log_id, result).await {
        tracing::warn!(log_id = message.log_id, %error, "[doSendMail] 回写发送结果失败");
    }
}

/// Java `MailLogServiceImpl#updateMailSendResult`。
async fn update_mail_send_result<C: ConnectionTrait>(
    db: &C,
    log_id: i64,
    result: std::result::Result<String, sender::SendFailure>,
) -> Result<()> {
    use mail_log::Column;
    let now = yudao_framework::common::util::time::now();
    let mut update = mail_log::Entity::update_many()
        .col_expr(Column::SendTime, Expr::value(now))
        .col_expr(Column::UpdateTime, Expr::value(now));
    update = match result {
        Ok(message_id) => update
            .col_expr(Column::SendStatus, Expr::value(mail_send_status::SUCCESS))
            .col_expr(Column::SendMessageId, Expr::value(message_id)),
        Err(sender::SendFailure(reason)) => {
            tracing::info!(log_id, reason = %reason, "[doSendMail] 发送失败");
            let reason: String = reason.chars().take(SEND_EXCEPTION_MAX_CHARS).collect();
            update
                .col_expr(Column::SendStatus, Expr::value(mail_send_status::FAILURE))
                .col_expr(Column::SendException, Expr::value(reason))
        }
    };
    update
        .filter(Column::Id.eq(log_id))
        .filter(not_deleted(mail_log::Entity))
        .exec(db)
        .await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn collect_mails_dedups_and_drops_invalid() {
        let mut to = Vec::new();
        collect_mails(&mut to, Some(vec![Some("me@a.cn".into())]));
        collect_mails(
            &mut to,
            Some(vec![
                Some("x@b.cn".into()),
                None,
                Some("bad".into()),
                Some("me@a.cn".into()),
                Some("x@b.cn".into()),
            ]),
        );
        collect_mails(&mut to, None);
        assert_eq!(to, vec!["me@a.cn", "x@b.cn"]);
    }
}
