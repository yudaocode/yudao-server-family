use std::sync::LazyLock;

use regex::Regex;
use serde::{Deserialize, Serialize};
use utoipa::ToSchema;
use validator::{Validate, ValidationErrors};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::long_set::LongSet;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::common::validation::{
    Violations, email, in_enum_message, length, mobile, not_blank, not_empty, pattern, url,
};

use crate::entity::user;
use crate::support::json_long_set;

static USERNAME: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^[a-zA-Z0-9]{4,30}$").expect("合法的正则"));

/// Java `UserSaveReqVO`。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Clone, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserSaveReqVo {
    pub id: Option<i64>,
    #[schema(required = true)]
    pub username: Option<String>,
    pub nickname: Option<String>,
    pub remark: Option<String>,
    pub dept_id: Option<i64>,
    /// `Set<Long>`：`HashSet` 的成员与遍历顺序，`null` 成员在岗位校验时报不存在。
    pub post_ids: Option<LongSet>,
    pub email: Option<String>,
    pub mobile: Option<String>,
    pub sex: Option<i32>,
    pub avatar: Option<String>,
    pub password: Option<String>,
}

impl Validate for UserSaveReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let username = self.username.as_deref();
        let mut v = Violations::new();
        v.check("username", not_blank(username), "用户账号不能为空")
            .check(
                "username",
                pattern(username, &USERNAME),
                "用户账号由 数字、字母 组成",
            )
            .check(
                "username",
                length(username, 4, 30),
                "用户账号长度为 4-30 个字符",
            )
            .check(
                "nickname",
                length(self.nickname.as_deref(), 0, 30),
                "用户昵称长度不能超过30个字符",
            )
            .check("email", email(self.email.as_deref()), "邮箱格式不正确")
            .check(
                "email",
                length(self.email.as_deref(), 0, 50),
                "邮箱长度不能超过 50 个字符",
            )
            .check("mobile", mobile(self.mobile.as_deref()), "手机号格式不正确")
            .check(
                "password",
                length(self.password.as_deref(), 4, 16),
                "密码长度为 4-16 位",
            )
            .check(
                "passwordValid",
                self.id.is_some() || not_empty(self.password.as_deref()),
                "密码不能为空",
            );
        v.finish()
    }
}

/// Java `UserUpdatePasswordReqVO`。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserUpdatePasswordReqVo {
    #[schema(required = true)]
    pub id: Option<i64>,
    #[schema(required = true)]
    pub password: Option<String>,
}

impl Validate for UserUpdatePasswordReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("id", self.id.is_some(), "用户编号不能为空")
            .check(
                "password",
                not_empty(self.password.as_deref()),
                "密码不能为空",
            )
            .check(
                "password",
                length(self.password.as_deref(), 4, 16),
                "密码长度为 4-16 位",
            );
        v.finish()
    }
}

/// Java `UserUpdateStatusReqVO`（`id` 的文案原文就是「角色编号不能为空」）。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserUpdateStatusReqVo {
    #[schema(required = true)]
    pub id: Option<i64>,
    #[schema(required = true)]
    pub status: Option<i32>,
}

impl Validate for UserUpdateStatusReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check("id", self.id.is_some(), "角色编号不能为空").check(
            "status",
            self.status.is_some(),
            "状态不能为空",
        );
        if let Err(message) = in_enum_message(self.status, &[0, 1], "修改状态必须是 {value}")
        {
            v.check("status", false, message);
        }
        v.finish()
    }
}

/// Java `UserRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserRespVo {
    pub id: JsonLong,
    pub username: String,
    pub nickname: String,
    pub remark: Option<String>,
    pub dept_id: Option<JsonLong>,
    pub dept_name: Option<String>,
    pub post_ids: Option<Vec<Option<JsonLong>>>,
    pub email: Option<String>,
    pub mobile: Option<String>,
    pub sex: Option<i32>,
    pub avatar: Option<String>,
    pub status: i32,
    pub login_ip: Option<String>,
    pub login_date: Option<JsonDateTime>,
    pub create_time: JsonDateTime,
}

impl UserRespVo {
    pub(crate) fn new(user: user::Model, dept_name: Option<String>) -> Self {
        let post_ids = json_long_set(user.post_ids.as_deref());
        Self {
            id: JsonLong(user.id),
            username: user.username,
            nickname: user.nickname,
            remark: user.remark,
            dept_id: user.dept_id.map(JsonLong),
            dept_name,
            post_ids,
            email: user.email,
            mobile: user.mobile,
            sex: user.sex.map(Into::into),
            avatar: user.avatar,
            status: user.status.into(),
            login_ip: user.login_ip,
            login_date: user.login_date.map(JsonDateTime),
            create_time: JsonDateTime(user.create_time),
        }
    }
}

/// Java `UserSimpleRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserSimpleRespVo {
    pub id: JsonLong,
    pub nickname: String,
    pub avatar: Option<String>,
    pub sex: Option<i32>,
    pub dept_id: Option<JsonLong>,
    pub dept_name: Option<String>,
}

impl UserSimpleRespVo {
    pub(crate) fn new(user: user::Model, dept_name: Option<String>) -> Self {
        Self {
            id: JsonLong(user.id),
            nickname: user.nickname,
            avatar: user.avatar,
            sex: user.sex.map(Into::into),
            dept_id: user.dept_id.map(JsonLong),
            dept_name,
        }
    }
}

/// Java `UserProfileUpdateReqVO`。
#[derive(Debug, Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserProfileUpdateReqVo {
    pub nickname: Option<String>,
    pub email: Option<String>,
    pub mobile: Option<String>,
    pub sex: Option<i32>,
    pub avatar: Option<String>,
}

impl Validate for UserProfileUpdateReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check(
            "nickname",
            length(self.nickname.as_deref(), 0, 30),
            "用户昵称长度不能超过 30 个字符",
        )
        .check("email", email(self.email.as_deref()), "邮箱格式不正确")
        .check(
            "email",
            length(self.email.as_deref(), 0, 50),
            "邮箱长度不能超过 50 个字符",
        )
        .check(
            "mobile",
            length(self.mobile.as_deref(), 11, 11),
            "手机号长度必须 11 位",
        )
        .check("avatar", url(self.avatar.as_deref()), "头像地址格式不正确");
        v.finish()
    }
}

/// Java `UserProfileUpdatePasswordReqVO`。
///
/// 含密码或令牌，不派生 `Debug`，避免写进日志。
#[derive(Deserialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserProfileUpdatePasswordReqVo {
    #[schema(required = true)]
    pub old_password: Option<String>,
    #[schema(required = true)]
    pub new_password: Option<String>,
}

impl Validate for UserProfileUpdatePasswordReqVo {
    fn validate(&self) -> Result<(), ValidationErrors> {
        let mut v = Violations::new();
        v.check(
            "oldPassword",
            not_empty(self.old_password.as_deref()),
            "旧密码不能为空",
        )
        .check(
            "oldPassword",
            length(self.old_password.as_deref(), 4, 16),
            "密码长度为 4-16 位",
        )
        .check(
            "newPassword",
            not_empty(self.new_password.as_deref()),
            "新密码不能为空",
        )
        .check(
            "newPassword",
            length(self.new_password.as_deref(), 4, 16),
            "密码长度为 4-16 位",
        );
        v.finish()
    }
}

#[derive(Debug, Serialize, ToSchema)]
pub(crate) struct IdName {
    pub id: JsonLong,
    pub name: String,
}

#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct ProfileDept {
    pub id: JsonLong,
    pub name: String,
    pub parent_id: JsonLong,
}

/// Java `UserProfileRespVO`。
#[derive(Debug, Serialize, ToSchema)]
#[serde(rename_all = "camelCase")]
pub(crate) struct UserProfileRespVo {
    pub id: JsonLong,
    pub username: String,
    pub nickname: String,
    pub email: Option<String>,
    pub mobile: Option<String>,
    pub sex: Option<i32>,
    pub avatar: Option<String>,
    pub login_ip: Option<String>,
    pub login_date: Option<JsonDateTime>,
    pub create_time: JsonDateTime,
    pub roles: Option<Vec<IdName>>,
    pub dept: Option<ProfileDept>,
    pub posts: Option<Vec<IdName>>,
}
