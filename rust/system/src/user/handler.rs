use axum::Router;
use axum::extract::{DefaultBodyLimit, State};
use axum::routing::{delete, get, post, put};
use yudao_framework::apilog::{operate_type, with_operate_type};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::datapermission::DataScope;
use yudao_framework::excel::{ExcelFile, ExcelSheet};
use yudao_framework::excel_row;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{MAX_REQUEST_BODY_BYTES, RequestParams, ValidatedJson};
use yudao_framework::{Error, Result};

use super::dto::{
    IdName, ProfileDept, UserProfileRespVo, UserProfileUpdatePasswordReqVo, UserProfileUpdateReqVo,
    UserRespVo, UserSaveReqVo, UserSimpleRespVo, UserUpdatePasswordReqVo, UserUpdateStatusReqVo,
};
use super::import;
use super::repo::{self, UserPageQuery};
use super::service::UserService;
use crate::Ctx;
use crate::dict::load_dict_table;
use crate::enums::dict_types;
use crate::permission::service as permission;
use crate::support::{Actor, parse_long_set};
use crate::{dept, post};

pub(crate) fn admin_router() -> Router<Ctx> {
    Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/system/user/create",
                post(permission(create_user, "system:user:create")),
            )
            .route(
                "/system/user/update",
                put(permission(update_user, "system:user:update")),
            )
            .route("/system/user/delete", delete(delete_user))
            .route("/system/user/delete-list", delete(delete_user_list))
            .route(
                "/system/user/update-password",
                put(permission(
                    update_user_password,
                    "system:user:update-password",
                )),
            )
            .route(
                "/system/user/update-status",
                put(permission(update_user_status, "system:user:update")),
            )
            .route("/system/user/page", get(get_user_page))
            .route(
                "/system/user/export-excel",
                with_operate_type(get(export_user), operate_type::EXPORT),
            )
            .route("/system/user/get-import-template", get(import_template))
            .route(
                "/system/user/import",
                post(import::import_users).layer(DefaultBodyLimit::max(MAX_REQUEST_BODY_BYTES)),
            )
            .route("/system/user/list", get(get_user_list))
            .route("/system/user/list-all-simple", get(get_simple_user_list))
            .route("/system/user/simple-list", get(get_simple_user_list))
            .route("/system/user/get", get(get_user))
            .route("/system/user/get-simple", get(get_simple_user))
            .route(
                "/system/user/list-by-nickname",
                get(get_user_list_by_nickname),
            )
            .route("/system/user/profile/get", get(get_user_profile))
            .route("/system/user/profile/update", put(update_user_profile))
            .route(
                "/system/user/profile/update-password",
                put(update_user_profile_password),
            ),
    )
}

#[utoipa::path(post, path = "/admin-api/system/user/create", tag = "管理后台 - 用户", summary = "新增用户", request_body = UserSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_user(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<UserSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let actor = Actor::load(&ctx, caller).await?;
    let id = UserService::new(&ctx, &actor).create_user(req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/system/user/update", tag = "管理后台 - 用户", summary = "修改用户", request_body = UserSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_user(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<UserSaveReqVo>,
) -> Result<CommonResult<bool>> {
    let actor = Actor::load(&ctx, caller).await?;
    UserService::new(&ctx, &actor).update_user(req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/user/delete", tag = "管理后台 - 用户", summary = "删除用户", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_user(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:user:delete").await?;
    let actor = Actor::load(&ctx, caller).await?;
    UserService::new(&ctx, &actor).delete_user(id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/system/user/delete-list", tag = "管理后台 - 用户", summary = "批量删除用户", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_user_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("system:user:delete").await?;
    let actor = Actor::load(&ctx, caller).await?;
    UserService::new(&ctx, &actor)
        .delete_user_list(&ids)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(put, path = "/admin-api/system/user/update-password", tag = "管理后台 - 用户", summary = "重置用户密码", request_body = UserUpdatePasswordReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_user_password(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<UserUpdatePasswordReqVo>,
) -> Result<CommonResult<bool>> {
    let actor = Actor::load(&ctx, caller).await?;
    UserService::new(&ctx, &actor)
        .update_user_password(
            req.id.unwrap_or_default(),
            req.password.as_deref().unwrap_or_default(),
        )
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(put, path = "/admin-api/system/user/update-status", tag = "管理后台 - 用户", summary = "修改用户状态", request_body = UserUpdateStatusReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_user_status(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<UserUpdateStatusReqVo>,
) -> Result<CommonResult<bool>> {
    let actor = Actor::load(&ctx, caller).await?;
    UserService::new(&ctx, &actor)
        .update_user_status(
            req.id.unwrap_or_default(),
            req.status.unwrap_or_default() as i16,
        )
        .await?;
    Ok(CommonResult::success(Some(true)))
}

async fn to_resp_list(
    service: &UserService<'_>,
    users: Vec<crate::entity::user::Model>,
) -> Result<Vec<UserRespVo>> {
    let names = service.dept_names(&users).await?;
    Ok(users
        .into_iter()
        .map(|user| {
            let name = user.dept_id.and_then(|id| names.get(&id).cloned());
            UserRespVo::new(user, name)
        })
        .collect())
}

async fn to_simple_list(
    service: &UserService<'_>,
    users: Vec<crate::entity::user::Model>,
) -> Result<Vec<UserSimpleRespVo>> {
    let names = service.dept_names(&users).await?;
    Ok(users
        .into_iter()
        .map(|user| {
            let name = user.dept_id.and_then(|id| names.get(&id).cloned());
            UserSimpleRespVo::new(user, name)
        })
        .collect())
}

#[utoipa::path(
    get,
    path = "/admin-api/system/user/page",
    tag = "管理后台 - 用户",
    summary = "获得用户分页列表",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("username" = Option<String>, Query),
        ("mobile" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query),
        ("deptId" = Option<i64>, Query),
        ("roleId" = Option<i64>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<UserRespVo>>))
)]
async fn get_user_page(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<PageResult<UserRespVo>>> {
    let actor = Actor::load(&ctx, caller).await?;
    let service = UserService::new(&ctx, &actor);
    let result = query_user_page(&service, &params, &auth, "system:user:query", false).await?;
    let total = result.total;
    let list = to_resp_list(&service, result.list).await?;
    Ok(CommonResult::success(Some(PageResult { total, list })))
}

/// 分页与导出共用的查询（受数据权限约束）；导出在参数校验之后不分页。
async fn query_user_page(
    service: &UserService<'_>,
    params: &RequestParams,
    auth: &Authorize,
    permission_code: &str,
    export: bool,
) -> Result<PageResult<crate::entity::user::Model>> {
    let mut page = params.page_param()?;
    let query = UserPageQuery {
        username: params.prop_string("username"),
        mobile: params.prop_string("mobile"),
        status: params.prop_i32("status")?,
        create_time: params.prop_datetime_range("createTime")?,
        dept_ids: None,
        user_ids: None,
    };
    let dept_id = params.prop_i64("deptId")?;
    let role_id = params.prop_i64("roleId")?;
    if export {
        page = page.without_paging();
    }
    auth.has_permission(permission_code).await?;
    service.get_user_page(page, query, dept_id, role_id).await
}

#[utoipa::path(
    get,
    path = "/admin-api/system/user/export-excel",
    tag = "管理后台 - 用户",
    summary = "导出用户",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("username" = Option<String>, Query),
        ("mobile" = Option<String>, Query),
        ("status" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query),
        ("deptId" = Option<i64>, Query),
        ("roleId" = Option<i64>, Query)
    )
)]
async fn export_user(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<ExcelFile> {
    let actor = Actor::load(&ctx, caller).await?;
    let service = UserService::new(&ctx, &actor);
    let users = query_user_page(&service, &params, &auth, "system:user:export", true)
        .await?
        .list;
    let names = service.dept_names(&users).await?;
    let dict = load_dict_table(&ctx.db, &[dict_types::USER_SEX, dict_types::COMMON_STATUS]).await?;
    let mut sheet = ExcelSheet::new(
        "数据",
        &[
            "用户编号",
            "用户名称",
            "用户昵称",
            "部门名称",
            "用户邮箱",
            "手机号码",
            "用户性别",
            "帐号状态",
            "最后登录IP",
            "最后登录时间",
        ],
    );
    for user in users {
        let dept_name = user.dept_id.and_then(|id| names.get(&id).cloned());
        sheet.push(excel_row![
            user.id,
            user.username,
            user.nickname,
            dept_name,
            user.email,
            user.mobile,
            dict.cell(dict_types::USER_SEX, user.sex),
            dict.cell(dict_types::COMMON_STATUS, Some(user.status)),
            user.login_ip,
            user.login_date,
        ]);
    }
    ExcelFile::write("用户数据.xls", sheet).await
}

/// 用户导入模板：两行示例，性别、状态写字典 label。Java 没有权限注解，只需登录。
#[utoipa::path(
    get,
    path = "/admin-api/system/user/get-import-template",
    tag = "管理后台 - 用户",
    summary = "获得导入用户模板"
)]
async fn import_template(State(ctx): State<Ctx>) -> Result<ExcelFile> {
    let dict = load_dict_table(&ctx.db, &[dict_types::USER_SEX, dict_types::COMMON_STATUS]).await?;
    let mut sheet = ExcelSheet::new("用户列表", &import::HEADERS);
    for (username, nickname, dept_id, email, mobile, sex, status) in [
        (
            "yunai",
            "芋道",
            1_i64,
            "yunai@iocoder.cn",
            "15601691300",
            1,
            0,
        ),
        (
            "yuanma",
            "源码",
            2_i64,
            "yuanma@iocoder.cn",
            "15601701300",
            2,
            1,
        ),
    ] {
        sheet.push(excel_row![
            username,
            nickname,
            dept_id,
            email,
            mobile,
            dict.cell(dict_types::USER_SEX, Some(sex)),
            dict.cell(dict_types::COMMON_STATUS, Some(status)),
        ]);
    }
    ExcelFile::write("用户导入模板.xls", sheet).await
}

#[utoipa::path(get, path = "/admin-api/system/user/list", tag = "管理后台 - 用户", summary = "获得用户列表", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<Vec<UserRespVo>>)))]
async fn get_user_list(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<UserRespVo>>> {
    // Java getUserList：空集合直接返回空列表，`IN (1, null)` 的 null 匹配不到行
    let ids = yudao_framework::db::present_ids(&params.required_long_list("ids")?);
    auth.has_permission("system:user:query").await?;
    let actor = Actor::load(&ctx, caller).await?;
    let service = UserService::new(&ctx, &actor);
    let users = service.get_user_list(&ids).await?;
    Ok(CommonResult::success(Some(
        to_resp_list(&service, users).await?,
    )))
}

/// 只包含开启的用户。无权限码，只需登录。
#[utoipa::path(get, path = "/admin-api/system/user/simple-list", tag = "管理后台 - 用户", summary = "获取用户精简信息列表", params(("deptId" = Option<i64>, Query)), responses((status = 200, body = CommonResult<Vec<UserSimpleRespVo>>)))]
async fn get_simple_user_list(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<UserSimpleRespVo>>> {
    let dept_id = params.optional_long("deptId")?;
    let actor = Actor::load(&ctx, caller).await?;
    let service = UserService::new(&ctx, &actor);
    let users = service.get_simple_user_list(dept_id).await?;
    Ok(CommonResult::success(Some(
        to_simple_list(&service, users).await?,
    )))
}

#[utoipa::path(get, path = "/admin-api/system/user/get", tag = "管理后台 - 用户", summary = "获得用户详情", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<UserRespVo>)))]
async fn get_user(
    auth: Authorize,
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<UserRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("system:user:query").await?;
    let actor = Actor::load(&ctx, caller).await?;
    let service = UserService::new(&ctx, &actor);
    let Some(user) = service.get_user(id).await? else {
        return Ok(CommonResult::success(None));
    };
    Ok(CommonResult::success(
        to_resp_list(&service, vec![user]).await?.pop(),
    ))
}

#[utoipa::path(get, path = "/admin-api/system/user/get-simple", tag = "管理后台 - 用户", summary = "获得用户精简信息", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<UserSimpleRespVo>)))]
async fn get_simple_user(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<UserSimpleRespVo>> {
    let id = params.required_long("id")?;
    let actor = Actor::load(&ctx, caller).await?;
    let service = UserService::new(&ctx, &actor);
    let Some(user) = service.get_user(id).await? else {
        return Ok(CommonResult::success(None));
    };
    Ok(CommonResult::success(
        to_simple_list(&service, vec![user]).await?.pop(),
    ))
}

#[utoipa::path(get, path = "/admin-api/system/user/list-by-nickname", tag = "管理后台 - 用户", summary = "根据昵称获得用户列表", params(("nickname" = String, Query)), responses((status = 200, body = CommonResult<Vec<UserSimpleRespVo>>)))]
async fn get_user_list_by_nickname(
    State(ctx): State<Ctx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<Vec<UserSimpleRespVo>>> {
    let nickname = params.required("nickname")?;
    let nickname = nickname.trim();
    if nickname.is_empty() {
        return Ok(CommonResult::success(Some(Vec::new())));
    }
    let actor = Actor::load(&ctx, caller).await?;
    let service = UserService::new(&ctx, &actor);
    let users = service.get_user_list_by_nickname(nickname).await?;
    Ok(CommonResult::success(Some(
        to_simple_list(&service, users).await?,
    )))
}

/// Java `UserProfileController#getUserProfile`：`@DataPermission(enable = false)`；角色不过滤状态，岗位取 `post_ids` 列。
#[utoipa::path(
    get,
    path = "/admin-api/system/user/profile/get",
    tag = "管理后台 - 用户个人中心",
    summary = "获得登录用户信息",
    responses((status = 200, body = CommonResult<UserProfileRespVo>))
)]
async fn get_user_profile(
    State(ctx): State<Ctx>,
    caller: Caller,
) -> Result<CommonResult<UserProfileRespVo>> {
    let scope = DataScope::Ignore("Java getUserProfile 标注 @DataPermission(enable = false)");
    let db = &ctx.db;
    let tenant = &caller.tenant;
    // Java 用户不存在时 NPE，返回系统异常
    let user = repo::select_by_id_scoped(db, tenant, &scope, caller.user.id)
        .await?
        .ok_or_else(|| Error::internal(format!("登录用户 {} 不存在", caller.user.id)))?;
    let role_ids = permission::user_role_ids(db, tenant, user.id).await?;
    let roles = permission::roles_by_ids(db, tenant, &role_ids).await?;
    let dept = match user.dept_id {
        Some(dept_id) => dept::service::get_dept(db, tenant, &scope, dept_id).await?,
        None => None,
    };
    let post_ids: Vec<i64> = parse_long_set(user.post_ids.as_deref())
        .into_iter()
        .collect();
    let posts = if post_ids.is_empty() {
        None
    } else {
        Some(
            post::service::get_post_list(db, tenant, &post_ids)
                .await?
                .into_iter()
                .map(|post| IdName {
                    id: JsonLong(post.id),
                    name: post.name,
                })
                .collect(),
        )
    };
    Ok(CommonResult::success(Some(UserProfileRespVo {
        id: JsonLong(user.id),
        username: user.username,
        nickname: user.nickname,
        email: user.email,
        mobile: user.mobile,
        sex: user.sex.map(Into::into),
        avatar: user.avatar,
        login_ip: user.login_ip,
        login_date: user
            .login_date
            .map(yudao_framework::common::util::time::JsonDateTime),
        create_time: yudao_framework::common::util::time::JsonDateTime(user.create_time),
        roles: Some(
            roles
                .into_iter()
                .map(|role| IdName {
                    id: JsonLong(role.id),
                    name: role.name,
                })
                .collect(),
        ),
        dept: dept.map(|dept| ProfileDept {
            id: JsonLong(dept.id),
            name: dept.name,
            parent_id: JsonLong(dept.parent_id),
        }),
        posts,
    })))
}

#[utoipa::path(put, path = "/admin-api/system/user/profile/update", tag = "管理后台 - 用户个人中心", summary = "修改用户个人信息", request_body = UserProfileUpdateReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_user_profile(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<UserProfileUpdateReqVo>,
) -> Result<CommonResult<bool>> {
    let actor = Actor::load(&ctx, caller).await?;
    UserService::new(&ctx, &actor)
        .update_user_profile(req)
        .await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(put, path = "/admin-api/system/user/profile/update-password", tag = "管理后台 - 用户个人中心", summary = "修改用户个人密码", request_body = UserProfileUpdatePasswordReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_user_profile_password(
    State(ctx): State<Ctx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<UserProfileUpdatePasswordReqVo>,
) -> Result<CommonResult<bool>> {
    let actor = Actor::load(&ctx, caller).await?;
    UserService::new(&ctx, &actor)
        .update_user_profile_password(
            req.old_password.as_deref().unwrap_or_default(),
            req.new_password.as_deref().unwrap_or_default(),
        )
        .await?;
    Ok(CommonResult::success(Some(true)))
}
