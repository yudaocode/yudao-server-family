//! 用户导入，对应 Java `UserController#importExcel`、`UserImportExcelVO`、`UserImportRespVO`
//! 与 `AdminUserServiceImpl#importUserList`（业务流程在 [`super::service`]）。

use axum::extract::multipart::MultipartError;
use axum::extract::{FromRequest, Multipart, Request, State};
use sea_orm::ActiveValue;
use serde::Serialize;
use serde::ser::SerializeMap;
use utoipa::ToSchema;
use validator::{ValidationErrors, ValidationErrorsKind};
use yudao_framework::common::pojo::CommonResult;
use yudao_framework::excel::{ExcelRow, read_excel_blocking};
use yudao_framework::security::{Authorize, Caller};
use yudao_framework::web::{RequestParams, multipart_error};
use yudao_framework::{Error, Result};

use super::dto::UserSaveReqVo;
use super::service::UserService;
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::entity::user::{self, Column};
use crate::enums::dict_types;
use crate::support::{Actor, to_json_ids};

/// `UserImportExcelVO` 的 `@ExcelProperty`，按字段声明顺序；导入模板用同一表头。
pub(super) const HEADERS: [&str; 7] = [
    "登录名称",
    "用户名称",
    "部门编号",
    "用户邮箱",
    "手机号码",
    "用户性别",
    "账号状态",
];

/// Java `UserServiceImpl.USER_INIT_PASSWORD_KEY`。
pub(super) const USER_INIT_PASSWORD_KEY: &str = "system.user.init-password";

/// `UserSaveReqVO` 字段的声明顺序，用于拼接校验失败信息。
const SAVE_REQ_FIELDS: [&str; 12] = [
    "id",
    "username",
    "nickname",
    "remark",
    "deptId",
    "postIds",
    "email",
    "mobile",
    "sex",
    "avatar",
    "password",
    "passwordValid",
];

/// Java `UserImportExcelVO`：Excel 的一行。
pub(crate) struct UserImportRow {
    pub username: Option<String>,
    pub nickname: Option<String>,
    pub dept_id: Option<i64>,
    pub email: Option<String>,
    pub mobile: Option<String>,
    pub sex: Option<i32>,
    pub status: Option<i32>,
}

impl UserImportRow {
    /// `BeanUtils.toBean(importUser, UserSaveReqVO.class)`。
    pub(super) fn to_save_req(&self) -> UserSaveReqVo {
        UserSaveReqVo {
            id: None,
            username: self.username.clone(),
            nickname: self.nickname.clone(),
            remark: None,
            dept_id: self.dept_id,
            post_ids: None,
            email: self.email.clone(),
            mobile: self.mobile.clone(),
            sex: self.sex,
            avatar: None,
            password: None,
        }
    }

    /// `BeanUtils.toBean(importUser, AdminUserDO.class)` 加初始密码与空岗位数组；空字段不写（MyBatis
    /// Plus 插入跳过 null，取列默认值）。
    pub(super) fn to_insert_model(&self, password: String) -> Result<user::ActiveModel> {
        let text = |value: &Option<String>| {
            value
                .clone()
                .map_or(ActiveValue::NotSet, |value| ActiveValue::Set(Some(value)))
        };
        Ok(user::ActiveModel {
            username: ActiveValue::Set(self.username.clone().unwrap_or_default()),
            password: ActiveValue::Set(password),
            nickname: self
                .nickname
                .clone()
                .map_or(ActiveValue::NotSet, ActiveValue::Set),
            dept_id: self
                .dept_id
                .map_or(ActiveValue::NotSet, |id| ActiveValue::Set(Some(id))),
            post_ids: ActiveValue::Set(Some(to_json_ids(&[]))),
            email: text(&self.email),
            mobile: text(&self.mobile),
            sex: match self.sex {
                Some(sex) => ActiveValue::Set(Some(small_int(sex)?)),
                None => ActiveValue::NotSet,
            },
            status: match self.status {
                Some(status) => ActiveValue::Set(small_int(status)?),
                None => ActiveValue::NotSet,
            },
            ..Default::default()
        })
    }

    /// `updateById(BeanUtils.toBean(importUser, AdminUserDO.class))`：只更新非空字段。
    pub(super) fn update_columns(&self) -> Result<Vec<(Column, sea_orm::Value)>> {
        let mut columns: Vec<(Column, sea_orm::Value)> = Vec::new();
        for (column, value) in [
            (Column::Username, &self.username),
            (Column::Nickname, &self.nickname),
            (Column::Email, &self.email),
            (Column::Mobile, &self.mobile),
        ] {
            if let Some(value) = value {
                columns.push((column, value.clone().into()));
            }
        }
        if let Some(dept_id) = self.dept_id {
            columns.push((Column::DeptId, dept_id.into()));
        }
        if let Some(sex) = self.sex {
            columns.push((Column::Sex, small_int(sex)?.into()));
        }
        if let Some(status) = self.status {
            columns.push((Column::Status, small_int(status)?.into()));
        }
        Ok(columns)
    }
}

/// 字典值写入 `tinyint` 列；超出范围时与 Java 写库失败一样报系统异常。
fn small_int(value: i32) -> Result<i16> {
    i16::try_from(value).map_err(Error::internal)
}

/// Java `UserImportRespVO`。`failureUsernames` 是 `LinkedHashMap`：按首次出现的顺序输出，
/// 同名再次失败时覆盖原因、位置不变。
#[derive(Debug, Default, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserImportResult {
    pub create_usernames: Vec<String>,
    pub update_usernames: Vec<String>,
    #[schema(value_type = std::collections::HashMap<String, String>)]
    pub failure_usernames: FailureMap,
}

impl UserImportResult {
    pub(super) fn fail(&mut self, username: String, reason: String) {
        let entries = &mut self.failure_usernames.0;
        match entries.iter_mut().find(|(name, _)| *name == username) {
            Some(entry) => entry.1 = reason,
            None => entries.push((username, reason)),
        }
    }
}

#[derive(Debug, Default)]
pub(crate) struct FailureMap(Vec<(String, String)>);

impl Serialize for FailureMap {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.0.len()))?;
        for (name, reason) in &self.0 {
            map.serialize_entry(name, reason)?;
        }
        map.end()
    }
}

/// Hibernate `ConstraintViolationException#getMessage`：每条违规 `字段: 信息`，用 `, ` 连接，包含全部违规。
/// 字段按 `UserSaveReqVO` 声明顺序、同字段按注解声明顺序（Java 为 `HashSet` 顺序，不确定）。
pub(super) fn constraint_violation_message(errors: &ValidationErrors) -> String {
    let all = errors.errors();
    let mut fields: Vec<&str> = all.keys().map(|key| key.as_ref()).collect();
    fields.sort_by_key(|field| {
        SAVE_REQ_FIELDS
            .iter()
            .position(|known| known == field)
            .unwrap_or(SAVE_REQ_FIELDS.len())
    });
    fields
        .into_iter()
        .flat_map(|field| match all.get(field) {
            Some(ValidationErrorsKind::Field(list)) => list
                .iter()
                .filter_map(|error| error.message.as_ref())
                .map(|message| format!("{field}: {message}"))
                .collect::<Vec<_>>(),
            _ => Vec::new(),
        })
        .collect::<Vec<_>>()
        .join(", ")
}

/// 只把业务异常（Java `ServiceException`）转为失败原因，其它错误照常抛出。
pub(super) fn service_message<T>(result: Result<T>) -> Result<Option<String>> {
    match result {
        Ok(_) => Ok(None),
        Err(Error::Service { msg, .. }) => Ok(Some(msg.into_owned())),
        Err(other) => Err(other),
    }
}

/// `ExcelUtils.read(file, UserImportExcelVO.class)`：性别、状态按字典 label 转 value（只认文本单元格）。
/// 全部工作表解析成功后才返回，任何一个解析失败都整体报错，业务写库在这之后。
async fn read_rows(ctx: &Ctx, content: Vec<u8>) -> Result<Vec<UserImportRow>> {
    let rows = read_excel_blocking(content).await?;
    if rows.is_empty() {
        return Ok(Vec::new());
    }
    let dict = load_dict_table(&ctx.db, &[dict_types::USER_SEX, dict_types::COMMON_STATUS]).await?;
    rows.iter()
        .map(|row: &ExcelRow| {
            Ok(UserImportRow {
                username: row.string(HEADERS[0]),
                nickname: row.string(HEADERS[1]),
                dept_id: row.long(HEADERS[2])?,
                email: row.string(HEADERS[3]),
                mobile: row.string(HEADERS[4]),
                sex: dict.parse_i32(dict_types::USER_SEX, row.text(HEADERS[5])),
                status: dict.parse_i32(dict_types::COMMON_STATUS, row.text(HEADERS[6])),
            })
        })
        .collect()
}

/// multipart 请求的字段由处理器按流读取。
#[derive(utoipa::ToSchema)]
#[allow(dead_code)]
struct UserImportForm {
    #[schema(value_type = String, format = Binary)]
    file: Vec<u8>,
    #[schema(rename = "updateSupport")]
    update_support: Option<bool>,
}

/// `@RequestParam("file") MultipartFile file`，`@RequestParam(defaultValue = "false") Boolean updateSupport`：
/// `updateSupport` 取查询串与 multipart 表单字段（查询串在前）。
#[utoipa::path(
    post,
    path = "/admin-api/system/user/import",
    tag = "管理后台 - 用户",
    summary = "导入用户",
    params(("updateSupport" = Option<bool>, Query)),
    request_body(content_type = "multipart/form-data", content = UserImportForm),
    responses((status = 200, body = UserImportResult))
)]
pub(super) async fn import_users(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    request: Request,
) -> Result<CommonResult<UserImportResult>> {
    let mut params = RequestParams::from_query(request.uri().query().unwrap_or_default());
    let mut file: Option<Vec<u8>> = None;
    if let Ok(mut multipart) = Multipart::from_request(request, &()).await {
        let failed = |error: MultipartError| multipart_error(error.status(), &error);
        while let Some(field) = multipart.next_field().await.map_err(failed)? {
            match field.name().map(str::to_owned) {
                Some(name) if name == "file" && field.file_name().is_some() => {
                    if file.is_none() {
                        file = Some(field.bytes().await.map_err(failed)?.to_vec());
                    }
                }
                Some(name) if field.file_name().is_none() => {
                    let value = field.text().await.map_err(failed)?;
                    params.append(name, value);
                }
                _ => {}
            }
        }
    }
    // Java 缺少文件部件时由默认异常处理返回 500；这里按缺少参数报 400（见 rust/DIFF.md）
    let content = file.ok_or_else(|| Error::missing_param("file"))?;
    let update_support = params.optional_bool("updateSupport")?.unwrap_or(false);
    // Spring 先绑定 file、updateSupport，再走 @PreAuthorize
    auth.has_permission("system:user:import").await?;
    let rows = read_rows(&ctx, content).await?;
    let actor = Actor::load(&ctx, caller).await?;
    let result = UserService::new(&ctx, &actor)
        .import_user_list(rows, update_support)
        .await?;
    Ok(CommonResult::success(Some(result)))
}

#[cfg(test)]
mod tests {
    use validator::Validate;

    use super::*;

    #[test]
    fn violation_message_follows_declaration_order() {
        let row = UserImportRow {
            username: Some("a!".into()),
            nickname: None,
            dept_id: None,
            email: Some("bad".into()),
            mobile: Some("123".into()),
            sex: None,
            status: None,
        };
        let mut req = row.to_save_req();
        req.password = Some("123456".into());
        let errors = req.validate().unwrap_err();
        assert_eq!(
            constraint_violation_message(&errors),
            "username: 用户账号由 数字、字母 组成, username: 用户账号长度为 4-30 个字符, \
             email: 邮箱格式不正确, mobile: 手机号格式不正确"
        );
    }

    /// 同一字段多条违规全部列出（Java 返回完整违规组）。
    #[test]
    fn violation_message_lists_every_rule() {
        let mut req = UserImportRow {
            username: Some(" ".into()),
            nickname: None,
            dept_id: None,
            email: None,
            mobile: None,
            sex: None,
            status: None,
        }
        .to_save_req();
        req.password = Some("123".into());
        let errors = req.validate().unwrap_err();
        assert_eq!(
            constraint_violation_message(&errors),
            "username: 用户账号不能为空, username: 用户账号由 数字、字母 组成, \
             username: 用户账号长度为 4-30 个字符, password: 密码长度为 4-16 位"
        );
    }

    #[test]
    fn failure_map_keeps_first_position() {
        let mut result = UserImportResult::default();
        result.fail("a".into(), "1".into());
        result.fail("b".into(), "2".into());
        result.fail("a".into(), "3".into());
        assert_eq!(
            serde_json::to_string(&result.failure_usernames).unwrap(),
            r#"{"a":"3","b":"2"}"#
        );
    }
}
