//! 上传请求的参数与文件，上限以及缺少部件与格式错误的区分同 Tomcat 与 Spring
//! `StandardServletMultipartResolver`。正文的切分见 [`super::multipart_stream`]。

use axum::body::Bytes;
use axum::extract::{FromRequest, Request};
use axum::http::header::CONTENT_TYPE;

use super::disposition;
use super::form::{MAX_FORM_SIZE, upload_too_large};
use super::multipart_stream::{Failure, split};
use super::params::{RequestParams, ServletParams, type_mismatch};
use crate::common::exception::{Error, Result};
use crate::common::util::str::decode_utf8;
use crate::web::multipart_error;

/// 表单部件。
pub struct Part {
    pub name: String,
    /// 文件名，可以为空串；`None` 时是文本字段。
    pub filename: Option<String>,
    pub content: Bytes,
}

impl Part {
    /// 文本字段的值。同 Tomcat，不看部件自己声明的字符集，一律按 UTF-8 解码。
    pub fn text(&self) -> String {
        decode_utf8(&self.content)
    }
}

/// 上传接口的参数与文件。
///
/// 参数是查询串（在前）加上文本部件，不是 `multipart/*` 时同 [`ServletParams`]。部件头、部件数、单个部件、文本字段合计
/// 超过上限时报「上传文件过大」；格式错误（部件截断、缺少 boundary、`Content-Disposition` 不合法）按系统异常返回，对应
/// Java `MultipartException`；正文里没有边界时没有部件，由调用方按缺少文件处理。
pub struct MultipartForm {
    pub params: RequestParams,
    files: Vec<Part>,
}

impl MultipartForm {
    /// 取出第一个该名称的文件。
    pub fn take_file(&mut self, name: &str) -> Option<Part> {
        let index = self.files.iter().position(|file| file.name == name)?;
        Some(self.files.swap_remove(index))
    }

    /// 该名称有文件时，Spring 转换参数的来源类型；同名文本参数不再使用。
    pub fn file_type(&self, name: &str) -> Option<&'static str> {
        match self.files.iter().filter(|file| file.name == name).count() {
            0 => None,
            1 => Some(FILE_TYPE),
            _ => Some(FILE_LIST_TYPE),
        }
    }

    /// `@RequestParam Boolean`，传成文件时类型转换失败。
    pub fn optional_bool(&self, name: &str) -> Result<Option<bool>> {
        let target = "java.lang.Boolean";
        let Some(source) = self.file_type(name) else {
            return self.params.optional_bool(name);
        };
        let cause = if source == FILE_TYPE {
            format!(
                "Cannot convert value of type '{source}' to required type '{target}' for property '{name}': PropertyEditor [org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type '{source}'"
            )
        } else {
            format!(
                "Failed to convert from type [{source}<?>] to type [@org.springframework.web.bind.annotation.RequestParam {target}] for value [[...]]"
            )
        };
        Err(type_mismatch(name, source, target, &cause))
    }
}

pub const FILE_TYPE: &str = "org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile";
const FILE_LIST_TYPE: &str = "java.util.ArrayList";

impl<S: Send + Sync> FromRequest<S> for MultipartForm {
    type Rejection = Error;

    async fn from_request(request: Request, state: &S) -> Result<Self> {
        if !is_multipart(&request) {
            let ServletParams(params) = ServletParams::from_request(request, state).await?;
            return Ok(Self {
                params,
                files: Vec::new(),
            });
        }
        let mut params = RequestParams::from_query(request.uri().query().unwrap_or_default());
        let mut files = Vec::new();
        for part in read_parts(request).await? {
            if part.filename.is_some() {
                files.push(part);
            } else {
                let value = part.text();
                params.append(part.name, value);
            }
        }
        Ok(Self { params, files })
    }
}

fn is_multipart(request: &Request) -> bool {
    let content_type = request.headers().get(CONTENT_TYPE);
    content_type
        .and_then(|value| value.as_bytes().get(..10))
        .is_some_and(|prefix| prefix.eq_ignore_ascii_case(b"multipart/"))
}

async fn read_parts(request: Request) -> Result<Vec<Part>> {
    let content_type = request.headers()[CONTENT_TYPE].clone();
    let body = Bytes::from_request(request, &())
        .await
        .map_err(|error| multipart_error(error.status(), error))?;
    parse_parts(content_type.as_bytes(), &body)
}

pub(super) fn parse_parts(content_type: &[u8], body: &Bytes) -> Result<Vec<Part>> {
    let raw = split(content_type, body).map_err(|failure| match failure {
        Failure::TooLarge => upload_too_large(),
        Failure::Malformed(reason) => Error::internal(reason),
    })?;
    // 名称、值与各一个分隔符，算法同 Tomcat `Request#parseParts`
    let text_size: usize = raw
        .iter()
        .filter(|part| !part.has_filename)
        .map(|part| part.name.len() + part.content.len() + 2)
        .sum();
    if text_size > MAX_FORM_SIZE {
        return Err(upload_too_large());
    }
    let mut parts = Vec::with_capacity(raw.len());
    for part in raw {
        let filename = disposition::filename(&part.disposition)?;
        // Tomcat 与 Spring 判断不一致（如 `filename =a`）：既不是文件，也不是请求参数
        if filename.is_some() == part.has_filename {
            parts.push(Part {
                name: part.name,
                filename,
                content: body.slice(part.content),
            });
        }
    }
    Ok(parts)
}

#[cfg(test)]
mod tests {
    use axum::Router;
    use axum::body::Body;
    use axum::extract::DefaultBodyLimit;
    use axum::routing::post;
    use tower::ServiceExt;

    use super::*;

    const FILE: &str =
        "--x\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.txt\"\r\n\r\nabc";

    /// 读完全部部件：返回部件数，或错误码。
    async fn read(request: Request) -> std::result::Result<usize, i32> {
        if !is_multipart(&request) {
            return Ok(0);
        }
        let parts = read_parts(request).await.map_err(|e| e.code())?;
        Ok(parts.len())
    }

    fn request(content_type: &str, body: impl Into<Body>) -> Request {
        Request::post("/")
            .header(CONTENT_TYPE, content_type)
            .body(body.into())
            .unwrap()
    }

    /// 期望值取自固定 Java 9be291b8 的真实控制器与内嵌 Tomcat 10.1.55 对同样请求的返回。
    #[tokio::test]
    async fn broken_body_is_a_system_error() {
        const FORM: &str = "multipart/form-data; boundary=x";
        let text = "--x\r\nContent-Disposition: form-data; name=\"directory\"\r\n\r\na";
        for (body, expected) in [
            (format!("{FILE}\r\n--x--\r\n"), Ok(1)),
            (format!("{FILE}\r\n--x--"), Ok(1)),
            (format!("preamble\r\n{FILE}\r\n--x--\r\nepilogue"), Ok(1)),
            (format!("{text}\r\n{FILE}\r\n--x--\r\n"), Ok(2)),
            // 没有部件
            (String::new(), Ok(0)),
            ("hello world".to_owned(), Ok(0)),
            ("--x--\r\n".to_owned(), Ok(0)),
            (FILE.replace("--x", "--y") + "\r\n--y--\r\n", Ok(0)),
            // 边界之后不是换行就算结束
            (format!("{FILE}\r\n--x"), Ok(1)),
            (format!("{FILE}\r\n--x?"), Ok(1)),
            (format!("{FILE}\r\n--xyz\r\n{FILE}"), Ok(1)),
            // 没有冒号的部件头行忽略，折行接在上一行之后
            (
                format!("{FILE}\r\n--x--\r\n").replace("--x\r\nC", "--x\r\nbroken header\r\nC"),
                Ok(1),
            ),
            (
                format!("{FILE}\r\n--x--\r\n").replace("; name", ";\r\n name"),
                Ok(1),
            ),
            // multipart/mixed 的部件是一组同名文件
            (
                "--x\r\nContent-Disposition: form-data; name=\"file\"\r\nContent-Type: multipart/mixed; boundary=y\r\n\r\n\
                 --y\r\nContent-Disposition: attachment; filename=\"1\"\r\n\r\na\r\n\
                 --y\r\nContent-Disposition: attachment; filename=\"2\"\r\n\r\nb\r\n--y--\r\n--x--\r\n"
                    .to_owned(),
                Ok(2),
            ),
            // 格式错误
            (FILE.to_owned(), Err(500)),
            (format!("{FILE}\r\n"), Err(500)),
            (format!("{FILE}\r\n--x\r\n"), Err(500)),
            (FILE[..40].to_owned(), Err(500)),
            (text.to_owned(), Err(500)),
            (format!("{FILE}\r\n{text}"), Err(500)),
            (
                format!("{}\r\n--x--\r\n", FILE.replace("=\"a.txt\"", "")),
                Err(500),
            ),
            (
                format!("{FILE}\r\n--x--\r\n").replace("\r\n", "\n"),
                Err(500),
            ),
        ] {
            assert_eq!(
                read(request(FORM, body.clone())).await,
                expected,
                "{body:?}"
            );
        }
        let body = format!("{FILE}\r\n--x--\r\n");
        for (content_type, expected) in [
            ("Multipart/Form-Data; Boundary=\"x\"", Ok(1)),
            ("multipart/form-data", Err(500)),
            ("multipart/form-data; boundary=", Err(500)),
            ("Multipart/Mixed; charset=utf-8; boundary=\"x\"", Ok(1)),
            ("multipart/mixed", Err(500)),
            ("application/json", Ok(0)),
        ] {
            assert_eq!(
                read(request(content_type, body.clone())).await,
                expected,
                "{content_type}"
            );
        }
    }

    /// 各项上限的边界值，取自固定 Java 9be291b8 的真实控制器与内嵌 Tomcat 10.1.55（两个上传入口相同）。
    #[tokio::test]
    async fn limits_match_tomcat() {
        const FILE: &str = "form-data; name=\"file\"; filename=\"a.txt\"";
        const TEXT: &str = "form-data; name=\"t\"";
        const MB: usize = 1024 * 1024;
        let part = |disposition: &str, size: usize| {
            format!(
                "--x\r\nContent-Disposition: {disposition}\r\n\r\n{}\r\n",
                "a".repeat(size)
            )
        };
        // 部件头补到 total 字节，含结尾的空行
        let header = |disposition: &str, total: usize| {
            let used = format!("Content-Disposition: {disposition}\r\nX-Pad: \r\n\r\n").len();
            let pad = "p".repeat(total - used);
            format!("--x\r\nContent-Disposition: {disposition}\r\nX-Pad: {pad}\r\n\r\nabc\r\n")
        };
        // 冒号后没有空格，原始字节数少一
        let compact = |total: usize| header(FILE, total + 1).replace("X-Pad: ", "X-Pad:");
        let app = Router::new()
            .route(
                "/",
                post(async |request: Request| format!("{:?}", read(request).await)),
            )
            .layer(DefaultBodyLimit::disable());
        for (name, body, expected) in [
            ("部件头 512", header(FILE, 512), Ok::<usize, i32>(1)),
            ("部件头 513", header(FILE, 513), Err(400)),
            ("部件头 512，冒号后没有空格", compact(512), Ok(1)),
            ("部件头 513，冒号后没有空格", compact(513), Err(400)),
            ("无 name 部件头 513", header("form-data", 513), Err(400)),
            ("部件 50", part(TEXT, 1).repeat(50), Ok(50)),
            ("部件 51", part(TEXT, 1).repeat(51), Err(400)),
            (
                "没有 name、不是 form-data 的部件不计数",
                part("form-data", 1).repeat(5)
                    + &part("attachment; name=\"t\"", 1).repeat(5)
                    + &part(TEXT, 1).repeat(50),
                Ok(50),
            ),
            (
                "先报上限、后报参数没有等号",
                part("form-data; name=\"t\"; filename", 1) + &part(TEXT, 1).repeat(50),
                Err(400),
            ),
            ("文件 16 MiB", part(FILE, 16 * MB), Ok(1)),
            ("文件 16 MiB + 1", part(FILE, 16 * MB + 1), Err(400)),
            (
                "无 name 部件 16 MiB + 1",
                part("form-data", 16 * MB + 1),
                Ok(0),
            ),
            ("文本合计 2 MiB", part(TEXT, MB - 3).repeat(2), Ok(2)),
            (
                "文本合计 2 MiB + 1",
                part(TEXT, MB - 3) + &part(TEXT, MB - 2),
                Err(400),
            ),
        ] {
            let request = request("multipart/form-data; boundary=x", body + "--x--\r\n");
            let response = app.clone().oneshot(request).await.unwrap();
            let text = axum::body::to_bytes(response.into_body(), 64)
                .await
                .unwrap();
            assert_eq!(text, format!("{expected:?}"), "{name}");
        }
    }

    /// 查询串在文本字段之前；同名的文件优先于文本，转布尔值时报类型错误。提示取自固定 Java 9be291b8 的真实返回。
    #[tokio::test]
    async fn form_merges_query_and_text() {
        let part = |disposition: &str, value: &str| {
            format!("--x\r\nContent-Disposition: form-data; {disposition}\r\n\r\n{value}\r\n")
        };
        let form = async |body: String| {
            let request = Request::post("/?flag=1&dir=q")
                .header(CONTENT_TYPE, "multipart/form-data; boundary=x")
                .body(Body::from(body + "--x--\r\n"))
                .unwrap();
            MultipartForm::from_request(request, &()).await.unwrap()
        };
        let text = part("name=dir", "t") + &part("name=flag", "0");
        let file = part("name=flag; filename=a", "0");
        let mut merged = form(
            text.clone() + &part("name=f; filename=1", "a") + &part("name=f; filename=2", "b"),
        )
        .await;
        assert_eq!(merged.params.optional("dir").as_deref(), Some("q,t"));
        assert_eq!(merged.optional_bool("flag").unwrap(), Some(true));
        assert_eq!(merged.file_type("f"), Some("java.util.ArrayList"));
        assert_eq!(
            merged.take_file("f").unwrap().filename.as_deref(),
            Some("1")
        );
        assert!(merged.take_file("dir").is_none());
        for (body, message) in [
            (
                text.clone() + &file,
                "请求参数类型错误:Method parameter 'flag': Failed to convert value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile' to required type 'java.lang.Boolean'; Cannot convert value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile' to required type 'java.lang.Boolean' for property 'flag': PropertyEditor [org.springframework.beans.propertyeditors.CustomBooleanEditor] returned inappropriate value of type 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile'",
            ),
            (
                file.repeat(2),
                "请求参数类型错误:Method parameter 'flag': Failed to convert value of type 'java.util.ArrayList' to required type 'java.lang.Boolean'; Failed to convert from type [java.util.ArrayList<?>] to type [@org.springframework.web.bind.annotation.RequestParam java.lang.Boolean] for value [[...]]",
            ),
        ] {
            let error = form(body).await.optional_bool("flag").unwrap_err();
            assert_eq!(error.to_string(), format!("[400] {message}"));
        }
    }

    /// 浏览器生成的边界：以一串 `-` 开头，文件内容里也可以有整行的 `-` 或边界的前半段。
    #[tokio::test]
    async fn browser_boundaries() {
        for boundary in [
            "----WebKitFormBoundary7MA4YWxkTrZu0gW",
            "---------------------------735323031399963166993862150",
        ] {
            let content = format!(
                "标题\r\n{}\r\n--{}\r\n正文\r\n",
                "-".repeat(80),
                &boundary[..30]
            );
            let body = format!(
                "--{boundary}\r\nContent-Disposition: form-data; name=\"directory\"\r\n\r\n文档\r\n\
                 --{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.md\"\r\nContent-Type: text/markdown\r\n\r\n{content}\r\n\
                 --{boundary}--\r\n"
            );
            let request = request(&format!("multipart/form-data; boundary={boundary}"), body);
            let parts = read_parts(request).await.unwrap();
            assert_eq!(parts.len(), 2, "{boundary}");
            assert_eq!(parts[0].text(), "文档");
            assert_eq!(parts[1].filename.as_deref(), Some("a.md"));
            assert_eq!(parts[1].text(), content);
        }
    }

    /// 部件声明的字符集不影响解码，字节顺序标记保留。
    #[tokio::test]
    async fn text_is_utf8() {
        for (extra, value) in [
            ("Content-Type: text/plain; charset=GBK\r\n", "目录"),
            ("", "\u{feff}ab"),
        ] {
            let body = format!(
                "--x\r\nContent-Disposition: form-data; name=\"a\"\r\n{extra}\r\n{value}\r\n--x--\r\n"
            );
            let request = request("multipart/form-data; boundary=x", body);
            let parts = read_parts(request).await.unwrap();
            assert_eq!(
                (parts[0].text().as_str(), &parts[0].filename),
                (value, &None)
            );
        }
    }

    /// 超过请求体上限仍是「上传文件过大」，不算格式错误，也不算没有部件。
    #[tokio::test]
    async fn body_limit_is_a_bad_request() {
        let app = Router::new()
            .route(
                "/",
                post(async |request: Request| format!("{:?}", read(request).await)),
            )
            .layer(DefaultBodyLimit::max(64));
        for body in [
            "a".repeat(100),
            format!("{FILE}{}\r\n--x--\r\n", "a".repeat(100)),
        ] {
            let request = request("multipart/form-data; boundary=x", body);
            let response = app.clone().oneshot(request).await.unwrap();
            let text = axum::body::to_bytes(response.into_body(), 64)
                .await
                .unwrap();
            assert_eq!(text, "Err(400)");
        }
    }
}
