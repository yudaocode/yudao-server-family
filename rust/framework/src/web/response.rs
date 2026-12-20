use axum::Json;
use axum::response::{IntoResponse, Response};
use serde::Serialize;

use crate::apilog::ResultMeta;
use crate::common::pojo::CommonResult;

/// 统一结果（[`CommonResult`]）成功与错误都返回 HTTP 200，错误写在 `code` 与 `msg` 里。
impl<T: Serialize> IntoResponse for CommonResult<T> {
    fn into_response(self) -> Response {
        let meta = ResultMeta {
            code: self.code,
            msg: self.msg.clone(),
        };
        let mut response = Json(self).into_response();
        response.extensions_mut().insert(meta);
        response
    }
}

#[cfg(test)]
mod tests {
    use axum::http::StatusCode;
    use axum::response::IntoResponse;
    use http_body_util::BodyExt;
    use serde_json::{Value, json};

    use crate::common::pojo::CommonResult;
    use crate::common::util::json::JsonLong;

    async fn body_of(response: axum::response::Response) -> (StatusCode, Value) {
        let status = response.status();
        let bytes = response.into_body().collect().await.unwrap().to_bytes();
        (status, serde_json::from_slice(&bytes).unwrap())
    }

    #[tokio::test]
    async fn success_with_data() {
        let response = CommonResult::success(Some(JsonLong(1))).into_response();
        let (status, body) = body_of(response).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(body, json!({"code": 0, "msg": "", "data": 1}));
    }

    #[tokio::test]
    async fn success_without_data_outputs_null() {
        let response = CommonResult::<JsonLong>::success(None).into_response();
        let (_, body) = body_of(response).await;
        assert_eq!(body, json!({"code": 0, "msg": "", "data": null}));
    }
}
