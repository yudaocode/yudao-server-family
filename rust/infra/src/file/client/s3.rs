//! S3 存储器，对应 Java `S3FileClient`（AWS SDK v2 的 `S3Client` + `S3Presigner`）。
//!
//! 用 rusty-s3 做 SigV4 签名、reqwest 发请求。domain、region、节点地址、预签名节点的推导
//! 逐条对齐 Java（见各函数注释）。与 Java 的差异：
//! - 服务端上传、删除、下载也用查询串签名（有效期 15 分钟，`UNSIGNED-PAYLOAD`），
//!   Java SDK 用请求头签名；对 S3 兼容服务效果相同；
//! - 连接超时 3s，单次请求整体 300s。

use std::time::Duration;

use reqwest::header::{CONTENT_DISPOSITION, CONTENT_TYPE};
use rusty_s3::{Bucket, Credentials, S3Action, UrlStyle};
use url::Url;
use yudao_framework::{Error, Result};

use super::config::ClientConfig;
use crate::file::mime;
use crate::file::path::{decode_url_path, encode_url_path};

const ENDPOINT_QINIU: &str = "qiniucs.com";
const ENDPOINT_ALIYUN: &str = "aliyuncs.com";
const ENDPOINT_TENCENT: &str = "myqcloud.com";
const DEFAULT_REGION: &str = "us-east-1";
/// Java `EXPIRATION_DEFAULT`：预签名 24 小时。
const EXPIRATION_DEFAULT: Duration = Duration::from_secs(24 * 60 * 60);
const REQUEST_SIGN: Duration = Duration::from_secs(15 * 60);
const CONNECT_TIMEOUT: Duration = Duration::from_secs(3);
const REQUEST_TIMEOUT: Duration = Duration::from_secs(300);

pub(super) struct S3Client {
    bucket: Bucket,
    presigner: Bucket,
    credentials: Credentials,
    domain: String,
    presign_domain: String,
    public: bool,
}

fn has_scheme(endpoint: &str) -> bool {
    endpoint.starts_with("http://") || endpoint.starts_with("https://")
}

/// `buildEndpoint`：带协议头原样使用，否则补 `https://`。
fn build_endpoint(endpoint: &str) -> String {
    if has_scheme(endpoint) {
        endpoint.to_owned()
    } else {
        format!("https://{endpoint}")
    }
}

/// `buildDomain`：MinIO 等带协议头时 `{endpoint}/{bucket}`，否则 `https://{bucket}.{endpoint}`。
fn build_domain(endpoint: &str, bucket: &str) -> String {
    if has_scheme(endpoint) {
        format!("{endpoint}/{bucket}")
    } else {
        format!("https://{bucket}.{endpoint}")
    }
}

/// `resolveRegion`：配置值 > 从 endpoint 解析（AWS、阿里云、腾讯云）> `us-east-1`。
fn resolve_region(region: Option<&str>, endpoint: &str) -> String {
    if let Some(region) = region.filter(|region| !region.is_empty()) {
        return region.to_owned();
    }
    let host = if has_scheme(endpoint) {
        match Url::parse(endpoint)
            .ok()
            .and_then(|url| url.host_str().map(str::to_owned))
        {
            Some(host) if !host.is_empty() => host,
            _ => return DEFAULT_REGION.to_owned(),
        }
    } else {
        endpoint.to_owned()
    };
    let labels = |suffix: &str| -> Option<Vec<String>> {
        host.strip_suffix(suffix)
            .map(|rest| rest.split('.').map(str::to_owned).collect())
    };
    // s3.{region}.amazonaws.com（也允许 {bucket}.s3.{region}），accelerate 除外
    if let Some(labels) = labels(".amazonaws.com") {
        if let [.., s3, region] = labels.as_slice()
            && s3 == "s3"
            && region != "accelerate"
        {
            return region.clone();
        }
        return DEFAULT_REGION.to_owned();
    }
    // oss-{region}.aliyuncs.com
    if let Some(labels) = labels(&format!(".{ENDPOINT_ALIYUN}"))
        && let Some(region) = labels.last().and_then(|label| label.strip_prefix("oss-"))
        && !region.is_empty()
    {
        return region.to_owned();
    }
    // cos.{region}.myqcloud.com
    if let Some(labels) = labels(&format!(".{ENDPOINT_TENCENT}"))
        && let [.., cos, region] = labels.as_slice()
        && cos == "cos"
    {
        return region.clone();
    }
    DEFAULT_REGION.to_owned()
}

/// `buildPresignerEndpoint`：阿里云、七牛用节点地址；否则用 domain 反推。
fn build_presigner_endpoint(
    endpoint: &str,
    domain: &str,
    bucket: &str,
    path_style: bool,
) -> String {
    if endpoint.contains(ENDPOINT_ALIYUN) || endpoint.contains(ENDPOINT_QINIU) {
        return build_endpoint(endpoint);
    }
    if path_style {
        domain
            .strip_suffix(&format!("/{bucket}"))
            .unwrap_or(domain)
            .to_owned()
    } else {
        domain.replace(&format!("://{bucket}."), "://")
    }
}

fn parse_url(value: &str) -> Result<Url> {
    Url::parse(value).map_err(|error| Error::internal(format!("S3 节点地址不正确：{error}")))
}

fn new_bucket(endpoint: &str, style: UrlStyle, bucket: &str, region: &str) -> Result<Bucket> {
    Bucket::new(
        parse_url(endpoint)?,
        style,
        bucket.to_owned(),
        region.to_owned(),
    )
    .map_err(|error| Error::internal(format!("S3 配置不正确：{error}")))
}

fn http_client() -> Result<reqwest::Client> {
    reqwest::Client::builder()
        .connect_timeout(CONNECT_TIMEOUT)
        .timeout(REQUEST_TIMEOUT)
        .build()
        .map_err(Error::internal)
}

/// 去掉 `?`、`#` 之后的部分。
fn cut_query(url: &str) -> &str {
    &url[..url.find(['?', '#']).unwrap_or(url.len())]
}

impl S3Client {
    pub(super) fn new(config: &ClientConfig) -> Result<Self> {
        let endpoint = config.endpoint.as_deref().unwrap_or_default();
        let bucket = config.bucket.as_deref().unwrap_or_default();
        let path_style = config.enable_path_style_access == Some(true);
        let domain = match config.domain.as_deref() {
            Some(domain) if !domain.is_empty() => domain.to_owned(),
            _ => build_domain(endpoint, bucket),
        };
        let region = resolve_region(config.region.as_deref(), endpoint);
        let style = if path_style {
            UrlStyle::Path
        } else {
            UrlStyle::VirtualHost
        };
        let client_bucket = new_bucket(&build_endpoint(endpoint), style, bucket, &region)?;
        let presigner = new_bucket(
            &build_presigner_endpoint(endpoint, &domain, bucket, path_style),
            style,
            bucket,
            &region,
        )?;
        // `presignDomain`：签名 URL 去掉 key 之后的前缀
        let presign_domain = presigner
            .base_url()
            .as_str()
            .trim_end_matches('/')
            .to_owned();
        Ok(Self {
            bucket: client_bucket,
            presigner,
            credentials: Credentials::new(
                config.access_key.as_deref().unwrap_or_default(),
                config.access_secret.as_deref().unwrap_or_default(),
            ),
            domain,
            presign_domain,
            public: config.enable_public_access != Some(false),
        })
    }

    async fn send(
        &self,
        action: &str,
        request: reqwest::RequestBuilder,
    ) -> Result<reqwest::Response> {
        // 错误信息里不带 URL：签名参数含 AccessKey 与签名
        let response = request.send().await.map_err(|error| {
            Error::internal(format!("S3 {action}失败：{}", error.without_url()))
        })?;
        Ok(response)
    }

    async fn failed(action: &str, response: reqwest::Response) -> Error {
        let status = response.status();
        let body = response.text().await.unwrap_or_default();
        let body: String = body.chars().take(512).collect();
        Error::internal(format!("S3 {action}失败：HTTP {status} {body}"))
    }

    /// `upload(bytes)`：PutObject 带 Content-Type，可执行脚本类型附加 `Content-Disposition: attachment`；
    /// 返回 `presignGetUrl(path)`。
    pub(super) async fn upload(&self, content: Vec<u8>, path: &str, mime: &str) -> Result<String> {
        let url = self
            .bucket
            .put_object(Some(&self.credentials), path)
            .sign(REQUEST_SIGN);
        let mut request = http_client()?
            .put(url)
            .header(CONTENT_TYPE, mime)
            .body(content);
        if mime::is_scriptable(mime) {
            request = request.header(CONTENT_DISPOSITION, "attachment");
        }
        let response = self.send("上传", request).await?;
        if !response.status().is_success() {
            return Err(Self::failed("上传", response).await);
        }
        self.presign_get_url(path)
    }

    /// DeleteObject；对象不存在（404）视为成功。
    pub(super) async fn delete(&self, path: &str) -> Result<()> {
        let url = self
            .bucket
            .delete_object(Some(&self.credentials), path)
            .sign(REQUEST_SIGN);
        let response = self.send("删除", http_client()?.delete(url)).await?;
        if response.status().is_success() || response.status() == reqwest::StatusCode::NOT_FOUND {
            return Ok(());
        }
        Err(Self::failed("删除", response).await)
    }

    /// GetObject；与 Java 一样对象不存在也报错（`NoSuchKeyException` → 500）。
    pub(super) async fn get_content(&self, path: &str) -> Result<Vec<u8>> {
        let url = self
            .bucket
            .get_object(Some(&self.credentials), path)
            .sign(REQUEST_SIGN);
        let response = self.send("下载", http_client()?.get(url)).await?;
        if !response.status().is_success() {
            return Err(Self::failed("下载", response).await);
        }
        let bytes = response
            .bytes()
            .await
            .map_err(|error| Error::internal(format!("S3 下载失败：{}", error.without_url())))?;
        Ok(bytes.to_vec())
    }

    /// `presignPutUrl`：24 小时 PUT 签名，只签 bucket 与 key（不签 Content-Type）。
    pub(super) fn presign_put_url(&self, path: &str) -> String {
        self.presigner
            .put_object(Some(&self.credentials), path)
            .sign(EXPIRATION_DEFAULT)
            .to_string()
    }

    /// `presignGetUrl(url, null)`：公开访问拼 domain；私有访问 24 小时 GET 签名，
    /// 可执行脚本类型附加 `response-content-disposition=attachment`。
    pub(super) fn presign_get_url(&self, url: &str) -> Result<String> {
        let path = self.url_to_path(url)?;
        if self.public {
            return Ok(format!("{}/{}", self.domain, encode_url_path(&path)));
        }
        let mut action = self.presigner.get_object(Some(&self.credentials), &path);
        if mime::is_scriptable(mime::detect_by_name(&path)) {
            action
                .query_mut()
                .insert("response-content-disposition", "attachment");
        }
        Ok(action.sign(EXPIRATION_DEFAULT).to_string())
    }

    /// URL 还原为 path：以 domain 或 presignDomain 开头时去前缀、去查询串再解码，否则视为裸 path。
    fn url_to_path(&self, url: &str) -> Result<String> {
        for prefix in [&self.domain, &self.presign_domain] {
            if let Some(rest) = url.strip_prefix(&format!("{prefix}/")) {
                return decode_url_path(cut_query(rest));
            }
        }
        Ok(url.to_owned())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn client(value: serde_json::Value) -> S3Client {
        let config = ClientConfig::from_map(
            super::super::config::Storage::S3,
            value.as_object().unwrap(),
        )
        .unwrap();
        S3Client::new(&config).unwrap()
    }

    #[test]
    fn region_and_domain_rules() {
        assert_eq!(resolve_region(Some("cn-x"), "whatever"), "cn-x");
        assert_eq!(
            resolve_region(None, "s3.us-west-2.amazonaws.com"),
            "us-west-2"
        );
        assert_eq!(
            resolve_region(None, "https://s3.eu-west-1.amazonaws.com"),
            "eu-west-1"
        );
        assert_eq!(resolve_region(None, "s3.amazonaws.com"), DEFAULT_REGION);
        assert_eq!(
            resolve_region(None, "s3-accelerate.amazonaws.com"),
            DEFAULT_REGION
        );
        assert_eq!(
            resolve_region(None, "oss-cn-beijing.aliyuncs.com"),
            "cn-beijing"
        );
        assert_eq!(
            resolve_region(None, "cos.ap-shanghai.myqcloud.com"),
            "ap-shanghai"
        );
        assert_eq!(
            resolve_region(None, "http://127.0.0.1:9000"),
            DEFAULT_REGION
        );
        assert_eq!(
            resolve_region(Some(""), "s3-cn-east-1.qiniucs.com"),
            DEFAULT_REGION
        );
        assert_eq!(
            build_domain("http://127.0.0.1:9000", "b"),
            "http://127.0.0.1:9000/b"
        );
        assert_eq!(
            build_domain("oss-cn-beijing.aliyuncs.com", "b"),
            "https://b.oss-cn-beijing.aliyuncs.com"
        );
        assert_eq!(
            build_endpoint("cos.ap-shanghai.myqcloud.com"),
            "https://cos.ap-shanghai.myqcloud.com"
        );
        assert_eq!(
            build_presigner_endpoint(
                "http://127.0.0.1:9000",
                "http://127.0.0.1:9000/b",
                "b",
                true
            ),
            "http://127.0.0.1:9000"
        );
        assert_eq!(
            build_presigner_endpoint(
                "cos.ap-shanghai.myqcloud.com",
                "https://b.cos.ap-shanghai.myqcloud.com",
                "b",
                false
            ),
            "https://cos.ap-shanghai.myqcloud.com"
        );
        assert_eq!(
            build_presigner_endpoint(
                "oss-cn-beijing.aliyuncs.com",
                "https://cdn.example.com",
                "b",
                false
            ),
            "https://oss-cn-beijing.aliyuncs.com"
        );
    }

    /// HTTPS 节点的 TLS 握手与证书校验（需要外网，默认忽略）。
    #[tokio::test]
    #[ignore = "需要访问公网 https://s3.amazonaws.com"]
    async fn https_endpoint_handshake() {
        let response = http_client()
            .unwrap()
            .get("https://s3.amazonaws.com/")
            .send()
            .await
            .unwrap();
        assert!(response.status().as_u16() < 500, "{}", response.status());
    }

    #[test]
    fn presign_urls() {
        let public = client(json!({
            "endpoint": "http://127.0.0.1:9000", "bucket": "b", "accessKey": "ak", "accessSecret": "sk",
            "enablePathStyleAccess": true, "enablePublicAccess": true
        }));
        assert_eq!(public.presign_domain, "http://127.0.0.1:9000/b");
        assert_eq!(
            public.presign_get_url("a/中 b.png").unwrap(),
            "http://127.0.0.1:9000/b/a/%E4%B8%AD%20b.png"
        );
        // 已是 domain 开头的 URL 先还原 path
        assert_eq!(
            public
                .presign_get_url("http://127.0.0.1:9000/b/a/%E4%B8%AD.png?x=1")
                .unwrap(),
            "http://127.0.0.1:9000/b/a/%E4%B8%AD.png"
        );
        assert!(
            public
                .presign_get_url("http://127.0.0.1:9000/b/a%zz")
                .is_err()
        );
        let put = public.presign_put_url("a/x.png");
        assert!(put.starts_with("http://127.0.0.1:9000/b/a/x.png?"), "{put}");
        assert!(put.contains("X-Amz-Expires=86400"), "{put}");
        assert!(!put.contains("content-type"), "{put}");

        let private = client(json!({
            "endpoint": "cos.ap-shanghai.myqcloud.com", "bucket": "b", "accessKey": "ak", "accessSecret": "sk",
            "enablePathStyleAccess": false, "enablePublicAccess": false
        }));
        assert_eq!(private.domain, "https://b.cos.ap-shanghai.myqcloud.com");
        assert_eq!(
            private.presign_domain,
            "https://b.cos.ap-shanghai.myqcloud.com"
        );
        let get = private
            .presign_get_url("https://b.cos.ap-shanghai.myqcloud.com/x/a.svg")
            .unwrap();
        assert!(
            get.starts_with("https://b.cos.ap-shanghai.myqcloud.com/x/a.svg?"),
            "{get}"
        );
        assert!(get.contains("X-Amz-Credential=ak%2F"), "{get}");
        assert!(get.contains("ap-shanghai"), "{get}");
        assert!(
            get.contains("response-content-disposition=attachment"),
            "{get}"
        );
        let png = private.presign_get_url("x/a.png").unwrap();
        assert!(!png.contains("response-content-disposition"), "{png}");
    }
}
