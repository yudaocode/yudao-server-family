use axum::Router;
use axum::body::Body;
use axum::extract::{DefaultBodyLimit, Path, State};
use axum::http::{HeaderValue, Method, StatusCode, Uri, header};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post, put};
use yudao_framework::common::pojo::{CommonResult, PageResult};
use yudao_framework::common::util::json::JsonLong;
use yudao_framework::common::util::time::JsonDateTime;
use yudao_framework::security::Authorize;
use yudao_framework::security::{Access, Caller, permission};
use yudao_framework::web::{
    FILE_TYPE, MAX_REQUEST_BODY_BYTES, MultipartForm, RequestParams, ValidatedJson,
};
use yudao_framework::{Error, Result};

use super::dto::{
    FileConfigPageQuery, FileConfigRespVo, FileConfigSaveReqVo, FileCreateReqVo, FilePageQuery,
    FilePresignedUrlRespVo, FileRespVo,
};
use super::filetype::Content;
use super::path::{decode_url_path, is_directory_valid};
use super::{file_config, mime, service};
use crate::InfraCtx;
use crate::entity::file_config as file_config_entity;

/// 下载路径只有 GET（HEAD 随 GET）；其它方法与 Spring MVC 一样返回 405 的通用结果（HTTP 200）。
async fn method_not_allowed(method: Method) -> Result<Response> {
    Err(Error::of(
        405,
        format!("请求方法不正确:Request method '{method}' is not supported"),
    ))
}

/// `/{configId}/get`、`/{configId}/get/` 也匹配 Java 的 `/get/**`，路径为空时 `Assert.notEmpty` 抛出（系统异常）。
async fn get_file_without_path(Path(config_id): Path<String>) -> Result<Response> {
    config_id
        .parse::<i64>()
        .map_err(|_| Error::invalid_param("configId 类型不正确"))?;
    Err(Error::internal("结尾的 path 路径必须传递"))
}

pub(crate) fn admin_router() -> Router<InfraCtx> {
    let public = Access::PERMIT_ALL_TENANT_IGNORE.apply(
        Router::new()
            .route(
                "/infra/file/{config_id}/get/{*path}",
                get(get_file_content).fallback(method_not_allowed),
            )
            .route(
                "/infra/file/{config_id}/get",
                get(get_file_without_path).fallback(method_not_allowed),
            )
            .route(
                "/infra/file/{config_id}/get/",
                get(get_file_without_path).fallback(method_not_allowed),
            ),
    );
    let admin = Access::AUTHENTICATED.apply(
        Router::new()
            .route(
                "/infra/file/upload",
                post(upload_file).layer(DefaultBodyLimit::max(MAX_REQUEST_BODY_BYTES)),
            )
            .route("/infra/file/presigned-url", get(get_file_presigned_url))
            .route("/infra/file/create", post(create_file))
            .route("/infra/file/get", get(get_file))
            .route("/infra/file/delete", delete(delete_file))
            .route("/infra/file/delete-list", delete(delete_file_list))
            .route("/infra/file/page", get(get_file_page))
            .route(
                "/infra/file-config/create",
                post(permission(create_file_config, "infra:file-config:create")),
            )
            .route(
                "/infra/file-config/update",
                put(permission(update_file_config, "infra:file-config:update")),
            )
            .route(
                "/infra/file-config/update-master",
                put(update_file_config_master),
            )
            .route("/infra/file-config/delete", delete(delete_file_config))
            .route(
                "/infra/file-config/delete-list",
                delete(delete_file_config_list),
            )
            .route("/infra/file-config/get", get(get_file_config))
            .route("/infra/file-config/page", get(get_file_config_page))
            .route("/infra/file-config/test", get(test_file_config)),
    );
    public.merge(admin)
}

/// 只用于接口文档，字段由 [`MultipartForm`] 读取。
#[derive(utoipa::ToSchema)]
#[allow(dead_code)]
struct FileUploadForm {
    #[schema(value_type = String, format = Binary)]
    file: Vec<u8>,
    directory: Option<String>,
}

/// `FileUploadReqVO`：`file` 必填，`directory` 可选，也可以放在查询串。`file` 有多个时取第一个，`directory` 有多个时用
/// `,` 连接；`file` 传成文本或 `directory` 传成文件时是类型错误，与 Spring 绑定一致。`directory` 同时有文本和文件部件时，先报 directory。
#[utoipa::path(
    post,
    path = "/admin-api/infra/file/upload",
    tag = "管理后台 - 文件存储",
    summary = "上传文件",
    request_body(content_type = "multipart/form-data", content = FileUploadForm),
    responses((status = 200, body = CommonResult<String>))
)]
async fn upload_file(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    mut form: MultipartForm,
) -> Result<CommonResult<String>> {
    let file = form.take_file("file");
    let texts = form.params.all("file").len();
    let directory_texts = form.params.all("directory").len();
    if directory_texts > 0 {
        match form.file_type("directory") {
            None => {}
            Some(FILE_TYPE) => {
                return Err(inconvertible("directory", FILE_TYPE, "java.lang.String"));
            }
            Some(source) => {
                return Err(Error::invalid_param(&format!(
                    "Failed to convert property value of type '{source}' to required type 'java.lang.String' for property 'directory'; Failed to convert from type [{source}<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]"
                )));
            }
        }
    }
    if file.is_none() && texts > 0 {
        let source = if texts > 1 {
            "java.lang.String[]"
        } else {
            "java.lang.String"
        };
        let target = "org.springframework.web.multipart.MultipartFile";
        return Err(inconvertible("file", source, target));
    }
    match form.file_type("directory") {
        None => {}
        Some(FILE_TYPE) => return Err(inconvertible("directory", FILE_TYPE, "java.lang.String")),
        Some(source) => {
            return Err(Error::invalid_param(&format!(
                "Failed to convert property value of type '{source}' to required type 'java.lang.String' for property 'directory'; Failed to convert from type [{source}<?>] to type [@io.swagger.v3.oas.annotations.media.Schema java.lang.String] for value [[...]]"
            )));
        }
    }
    let file = file.ok_or_else(|| Error::invalid_param("文件附件不能为空"))?;
    let directory = form.params.optional("directory");
    if !is_directory_valid(directory.as_deref()) {
        return Err(Error::invalid_param("文件目录不正确"));
    }
    let url = service::create_file(
        &ctx.db,
        &ctx.file_clients,
        caller.operator(),
        file.content.into(),
        file.filename,
        directory.as_deref(),
    )
    .await?;
    Ok(CommonResult::success(Some(url)))
}

/// Spring 绑定对象时没有可用转换器的提示。
fn inconvertible(property: &str, source: &str, target: &str) -> Error {
    Error::invalid_param(&format!(
        "Failed to convert property value of type '{source}' to required type '{target}' for property '{property}'; Cannot convert value of type '{source}' to required type '{target}' for property '{property}': no matching editors or conversion strategy found"
    ))
}

#[utoipa::path(get, path = "/admin-api/infra/file/presigned-url", tag = "管理后台 - 文件存储", summary = "获取文件预签名地址（上传）", params(("name" = String, Query), ("directory" = Option<String>, Query)), responses((status = 200, body = CommonResult<FilePresignedUrlRespVo>)))]
async fn get_file_presigned_url(
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<FilePresignedUrlRespVo>> {
    let name = params.required("name")?;
    let directory = params.optional("directory");
    let (config_id, upload_url, url, path) =
        service::presign_put_url(&ctx.db, &ctx.file_clients, &name, directory.as_deref()).await?;
    Ok(CommonResult::success(Some(FilePresignedUrlRespVo {
        config_id: JsonLong(config_id),
        upload_url,
        url,
        path,
    })))
}

#[utoipa::path(post, path = "/admin-api/infra/file/create", tag = "管理后台 - 文件存储", summary = "创建文件", request_body = FileCreateReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_file(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<FileCreateReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = service::create_file_record(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(get, path = "/admin-api/infra/file/get", tag = "管理后台 - 文件存储", summary = "获得文件", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<FileRespVo>)))]
async fn get_file(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<FileRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:file:query").await?;
    let file = service::get_file(&ctx.db, id).await?;
    Ok(CommonResult::success(Some(file.into())))
}

#[utoipa::path(delete, path = "/admin-api/infra/file/delete", tag = "管理后台 - 文件存储", summary = "删除文件", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_file(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:file:delete").await?;
    service::delete_file(&ctx.db, &ctx.file_clients, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/file/delete-list", tag = "管理后台 - 文件存储", summary = "批量删除文件", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_file_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("infra:file:delete").await?;
    let ids = yudao_framework::db::select_ids(&ids)?;
    service::delete_file_list(&ctx.db, &ctx.file_clients, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/file/page",
    tag = "管理后台 - 文件存储",
    summary = "获得文件分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("path" = Option<String>, Query),
        ("type" = Option<String>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<FileRespVo>>))
)]
async fn get_file_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<FileRespVo>>> {
    let page = params.page_param()?;
    let query = FilePageQuery {
        path: params.prop_string("path"),
        r#type: params.prop_string("type"),
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("infra:file:query").await?;
    let result = service::get_file_page(&ctx.db, page, query).await?;
    Ok(CommonResult::success(Some(result.map(Into::into))))
}

/// 下载：路径取原始 URI 中第一个 `/get/` 之后的部分再解码；不存在时 404 空响应体。
#[utoipa::path(get, path = "/admin-api/infra/file/{configId}/get/{path}", tag = "管理后台 - 文件存储", summary = "下载文件", params(("configId" = i64, Path), ("path" = String, Path)), security(()))]
async fn get_file_content(
    State(ctx): State<InfraCtx>,
    Path((config_id, _)): Path<(String, String)>,
    uri: Uri,
) -> Result<Response> {
    let config_id: i64 = config_id
        .parse()
        .map_err(|_| Error::invalid_param("configId 类型不正确"))?;
    let raw = uri
        .path()
        .split_once("/get/")
        .map(|(_, path)| path)
        .unwrap_or_default();
    if raw.is_empty() {
        return Err(Error::internal("结尾的 path 路径必须传递"));
    }
    // Tomcat/Spring 在进入控制器前拒绝编码斜杠、不完整的 `%` 转义与 `.`、`..` 路径段，直接 HTTP 400（无响应体）
    let rejected = raw.to_ascii_lowercase().contains("%2f")
        || raw
            .split('/')
            .any(|segment| segment == "." || segment == "..");
    let Some(path) = decode_url_path(raw).ok().filter(|_| !rejected) else {
        return Ok(StatusCode::BAD_REQUEST.into_response());
    };
    let Some((filename, content)) =
        service::get_file_content(&ctx.db, &ctx.file_clients, config_id, &path).await?
    else {
        tracing::warn!("[getFileContent][configId({config_id}) path({path}) 文件不存在]");
        return Ok(StatusCode::NOT_FOUND.into_response());
    };
    let (mime, disposition, sandbox) = mime::attachment_headers(&Content::new(&content), &filename);
    let mut response = Response::new(Body::from(content));
    let headers = response.headers_mut();
    let value = |text: &str| HeaderValue::from_str(text).map_err(Error::internal);
    // Java 开启了 server.servlet.encoding.force，Tomcat 给所有类型补上字符集
    headers.insert(
        header::CONTENT_TYPE,
        value(&mime::response_content_type(mime))?,
    );
    headers.insert(
        header::X_CONTENT_TYPE_OPTIONS,
        HeaderValue::from_static("nosniff"),
    );
    headers.insert(header::CONTENT_DISPOSITION, value(&disposition)?);
    if sandbox {
        headers.insert(
            header::CONTENT_SECURITY_POLICY,
            HeaderValue::from_static("sandbox"),
        );
    }
    Ok(response)
}

fn file_config_resp(model: file_config_entity::Model) -> Result<FileConfigRespVo> {
    Ok(FileConfigRespVo {
        id: JsonLong(model.id),
        config: file_config::config_value(&model)?,
        name: model.name,
        storage: model.storage.into(),
        master: model.master,
        remark: model.remark,
        create_time: JsonDateTime(model.create_time),
    })
}

#[utoipa::path(post, path = "/admin-api/infra/file-config/create", tag = "管理后台 - 文件配置", summary = "创建文件配置", request_body = FileConfigSaveReqVo, responses((status = 200, body = CommonResult<JsonLong>)))]
async fn create_file_config(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<FileConfigSaveReqVo>,
) -> Result<CommonResult<JsonLong>> {
    let id = file_config::create_file_config(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(JsonLong(id))))
}

#[utoipa::path(put, path = "/admin-api/infra/file-config/update", tag = "管理后台 - 文件配置", summary = "更新文件配置", request_body = FileConfigSaveReqVo, responses((status = 200, body = CommonResult<bool>)))]
async fn update_file_config(
    State(ctx): State<InfraCtx>,
    caller: Caller,
    ValidatedJson(req): ValidatedJson<FileConfigSaveReqVo>,
) -> Result<CommonResult<bool>> {
    file_config::update_file_config(&ctx.db, caller.operator(), req).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(put, path = "/admin-api/infra/file-config/update-master", tag = "管理后台 - 文件配置", summary = "更新文件配置为 Master", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn update_file_config_master(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:file-config:update").await?;
    file_config::update_file_config_master(&ctx.db, caller.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/file-config/delete", tag = "管理后台 - 文件配置", summary = "删除文件配置", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_file_config(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:file-config:delete").await?;
    file_config::delete_file_config(&ctx.db, auth.operator(), id).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(delete, path = "/admin-api/infra/file-config/delete-list", tag = "管理后台 - 文件配置", summary = "批量删除文件配置", params(("ids" = Vec<i64>, Query)), responses((status = 200, body = CommonResult<bool>)))]
async fn delete_file_config_list(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<bool>> {
    let ids = params.required_long_list("ids")?;
    auth.has_permission("infra:file-config:delete").await?;
    let ids = yudao_framework::db::select_ids(&ids)?;
    file_config::delete_file_config_list(&ctx.db, auth.operator(), &ids).await?;
    Ok(CommonResult::success(Some(true)))
}

#[utoipa::path(get, path = "/admin-api/infra/file-config/get", tag = "管理后台 - 文件配置", summary = "获得文件配置", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<FileConfigRespVo>)))]
async fn get_file_config(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<FileConfigRespVo>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:file-config:query").await?;
    let config = file_config::select_by_id(&ctx.db, id).await?;
    Ok(CommonResult::success(
        config.map(file_config_resp).transpose()?,
    ))
}

#[utoipa::path(
    get,
    path = "/admin-api/infra/file-config/page",
    tag = "管理后台 - 文件配置",
    summary = "获得文件配置分页",
    params(
        ("pageNo" = Option<i32>, Query),
        ("pageSize" = Option<i32>, Query),
        ("name" = Option<String>, Query),
        ("storage" = Option<i32>, Query),
        ("createTime" = Option<Vec<String>>, Query)
    ),
    responses((status = 200, body = CommonResult<PageResult<FileConfigRespVo>>))
)]
async fn get_file_config_page(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    params: RequestParams,
) -> Result<CommonResult<PageResult<FileConfigRespVo>>> {
    let page = params.page_param()?;
    let query = FileConfigPageQuery {
        name: params.prop_string("name"),
        storage: params.prop_i32("storage")?,
        create_time: params.prop_datetime_range("createTime")?,
    };
    auth.has_permission("infra:file-config:query").await?;
    let result = file_config::get_file_config_page(&ctx.db, page, query).await?;
    let list = result
        .list
        .into_iter()
        .map(file_config_resp)
        .collect::<Result<Vec<_>>>()?;
    Ok(CommonResult::success(Some(PageResult {
        total: result.total,
        list,
    })))
}

#[utoipa::path(get, path = "/admin-api/infra/file-config/test", tag = "管理后台 - 文件配置", summary = "测试文件配置是否正确", params(("id" = i64, Query)), responses((status = 200, body = CommonResult<String>)))]
async fn test_file_config(
    auth: Authorize,
    State(ctx): State<InfraCtx>,
    caller: Caller,
    params: RequestParams,
) -> Result<CommonResult<String>> {
    let id = params.required_long("id")?;
    auth.has_permission("infra:file-config:query").await?;
    let url =
        file_config::test_file_config(&ctx.db, &ctx.file_clients, caller.operator(), id).await?;
    Ok(CommonResult::success(Some(url)))
}
