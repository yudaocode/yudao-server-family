//! System、Infra 的文档由 utoipa 从处理器和 DTO 生成。这里只组合模块、补充路由别名与运行时开关。
use axum::{Router, body::Bytes, http::header, routing::get};
use utoipa::{
    OpenApi,
    openapi::{
        Required, Response,
        path::{HttpMethod, OperationBuilder, ParameterBuilder, ParameterIn},
        schema::{Object, Type},
        security::{
            ApiKey, ApiKeyValue, Http, HttpAuthScheme, SecurityRequirement, SecurityScheme,
        },
    },
};
use yudao_framework::security::Access;

use crate::AppOptions;

pub(super) fn router(options: &AppOptions) -> Router {
    if !options.openapi_enable {
        return Router::new();
    }
    let json = Bytes::from(document(options).to_json().expect("OpenAPI 文档应能序列化"));
    Access::PERMIT_ALL_TENANT_IGNORE.apply(Router::new().route(
        "/v3/api-docs",
        get(move || async move { ([(header::CONTENT_TYPE, "application/json")], json) }),
    ))
}

fn document(options: &AppOptions) -> utoipa::openapi::OpenApi {
    let mut doc = yudao_module_system::ApiDoc::openapi();
    doc.merge(yudao_module_infra::ApiDoc::openapi());
    doc.info.title = "芋道 System + Infra".into();
    let components = doc.components.get_or_insert_default();
    components.add_security_scheme(
        "bearerAuth",
        SecurityScheme::Http(Http::new(HttpAuthScheme::Bearer)),
    );
    components.add_security_scheme(
        "queryToken",
        SecurityScheme::ApiKey(ApiKey::Query(ApiKeyValue::new("token"))),
    );

    // 旧版精简列表与新版共用处理器。文件下载的空路径也由单独的 GET 路由接收。
    for module in [
        "dept",
        "dict-data",
        "dict-type",
        "mail-account",
        "mail-template",
        "menu",
        "notify-template",
        "post",
        "role",
        "sms-channel",
        "sms-template",
        "tenant-package",
        "user",
    ] {
        let base = format!("/admin-api/system/{module}");
        let alias = if module == "tenant-package" {
            "get-simple-list"
        } else {
            "list-all-simple"
        };
        let item = doc.paths.paths[&format!("{base}/simple-list")].clone();
        doc.paths.paths.insert(format!("{base}/{alias}"), item);
    }
    let file = "/admin-api/infra/file/{configId}/get";
    for path in [file.to_owned(), format!("{file}/")] {
        doc.paths.add_path_operation(
            path,
            vec![HttpMethod::Get],
            OperationBuilder::new()
                .summary(Some("下载文件（未指定文件路径）"))
                .parameter(
                    ParameterBuilder::new()
                        .name("configId")
                        .parameter_in(ParameterIn::Path)
                        .required(Required::True)
                        .schema(Some(Object::with_type(Type::Integer))),
                )
                .security(SecurityRequirement::default())
                .response("200", Response::new("未指定路径，返回系统异常")),
        );
    }

    for (path, item) in &mut doc.paths.paths {
        for operation in [
            &mut item.get,
            &mut item.post,
            &mut item.put,
            &mut item.delete,
        ]
        .into_iter()
        .flatten()
        {
            operation.operation_id = Some(
                path.trim_start_matches('/')
                    .replace(['/', '-', '{', '}'], "_"),
            );
            if operation.responses.responses.is_empty() {
                operation
                    .responses
                    .responses
                    .insert("200".into(), Response::new("成功").into());
            }
            // 免登录操作显式声明 security(())；带令牌时 tenant-id 可由当前用户推导。
            if operation.security.as_deref() == Some(&[SecurityRequirement::default()]) {
                operation.security = Some(Vec::new());
            } else if operation.security.is_none() {
                operation.security = Some(vec![bearer(), query_token()]);
                operation.parameters.get_or_insert_default().push(
                    ParameterBuilder::new()
                        .name("tenant-id")
                        .parameter_in(ParameterIn::Header)
                        .required(Required::False)
                        .schema(Some(Object::with_type(Type::Integer)))
                        .build()
                        .into(),
                );
            }
        }
    }
    let push = || {
        OperationBuilder::new()
            .security(bearer())
            .security(query_token())
    };
    if options.websocket.enable {
        doc.paths.add_path_operation(
            &options.websocket.path,
            vec![HttpMethod::Get],
            push()
                .summary(Some("WebSocket 握手"))
                .response("101", Response::new("切换协议")),
        );
    }
    if options.sse.enable {
        for (name, method, param, required) in [
            ("connect", HttpMethod::Get, "clientId", Required::False),
            ("close", HttpMethod::Post, "connectionId", Required::True),
        ] {
            doc.paths.add_path_operation(
                format!("{}/{name}", options.sse.path),
                vec![method],
                push()
                    .summary(Some(format!("SSE {name}")))
                    .parameter(
                        ParameterBuilder::new()
                            .name(param)
                            .parameter_in(ParameterIn::Query)
                            .required(required)
                            .schema(Some(Object::with_type(Type::String))),
                    )
                    .response("200", Response::new("成功")),
            );
        }
    }
    doc
}

fn query_token() -> SecurityRequirement {
    SecurityRequirement::new("queryToken", Vec::<String>::new())
}

fn bearer() -> SecurityRequirement {
    SecurityRequirement::new("bearerAuth", Vec::<String>::new())
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::body::Body;
    use axum::http::{Request, StatusCode};
    use http_body_util::BodyExt;
    use tower::ServiceExt;

    fn check_refs(document: &serde_json::Value, value: &serde_json::Value) {
        match value {
            serde_json::Value::Object(fields) => {
                if let Some(reference) = value["$ref"].as_str().and_then(|s| s.strip_prefix('#')) {
                    assert!(
                        document.pointer(reference).is_some(),
                        "未登记的模型 {reference}"
                    );
                }
                for item in fields.values() {
                    check_refs(document, item);
                }
            }
            serde_json::Value::Array(items) => {
                for item in items {
                    check_refs(document, item);
                }
            }
            _ => {}
        }
    }

    #[tokio::test]
    async fn openapi_is_opt_in_and_describes_login() {
        let request = || Request::get("/v3/api-docs").body(Body::empty()).unwrap();
        let mut options = AppOptions::default();
        let disabled = router(&options).oneshot(request()).await.unwrap();
        assert_eq!(disabled.status(), StatusCode::NOT_FOUND);
        options.openapi_enable = true;
        options.sse.enable = true;
        let response = router(&options).oneshot(request()).await.unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(response.headers()["content-type"], "application/json");
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        let doc: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
        check_refs(&doc, &doc);
        let paths = &doc["paths"];
        assert_eq!(paths.as_object().unwrap().len(), 277);
        let login = &paths["/admin-api/system/auth/login"]["post"];
        assert_eq!(login["security"], serde_json::json!([]));
        assert_eq!(login["parameters"][0]["in"], "header");
        assert_eq!(
            login["requestBody"]["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/AuthLoginReqVo"
        );
        assert_eq!(
            doc["components"]["schemas"]["AuthLoginReqVo"]["required"],
            serde_json::json!(["username", "password"])
        );
        assert_eq!(
            paths["/admin-api/system/auth/get-permission-info"]["get"]["security"][0]["bearerAuth"],
            serde_json::json!([])
        );
        assert_eq!(
            paths["/admin-api/system/tenant/get-id-by-name"]["get"]["parameters"][0]["in"],
            "query"
        );
        assert!(paths["/admin-api/system/user/list-all-simple"]["get"].is_object());
        assert!(paths["/admin-api/infra/file/upload"]["post"]["requestBody"]["content"]["multipart/form-data"].is_object());
        assert!(paths["/infra/sse/connect"]["get"].is_object());
        assert!(paths["/infra/ws"]["get"].is_object());
    }
}
