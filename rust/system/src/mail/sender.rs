//! SMTP 发送，对应 Java `MailSendServiceImpl#buildMailAccount` 与 Hutool `MailUtil.send`。
//!
//! - `sslEnable`：连接建立即进入 TLS（隐式 TLS，常用于 465 端口），端口取账号配置。
//! - 只开 `starttlsEnable`：服务器支持时升级到 STARTTLS，不支持时明文继续（JavaMail 默认不强制）。
//! - 证书按系统信任库校验（`rustls-native-certs`，可用 `SSL_CERT_FILE` 指定），并校验主机名。
//! - 用户名密码认证（Java `auth=true`）：服务端声明了 PLAIN 或 LOGIN 时认证，没有 AUTH 扩展时直接投递（JavaMail 同）。
//! - `timeout > 0` 作为连接与每个 SMTP 步骤的超时（毫秒）；0 时用 60 秒兜底，避免异步任务永久挂起（Java 不限制）。
//! - 失败原因只含本地阶段、SMTP 数值应答码与归一化原因（[`SendFailure`]），不写入、不记录服务端回复原文
//!   与底层错误链：回复文本由对端控制，可能带内部主机名、账号或任意内容。

use std::time::Duration;

use lettre::message::header::{ContentTransferEncoding, ContentType, HeaderName, HeaderValue};
use lettre::message::{Mailbox, MessageBuilder};
use lettre::transport::smtp::authentication::{Credentials, Mechanism};
use lettre::transport::smtp::client::{AsyncSmtpConnection, TlsParameters};
use lettre::transport::smtp::extension::ClientId;
use lettre::{Address, Message};

use yudao_framework::common::util::str::is_hutool_blank;

use crate::entity::mail_account;

/// 异步发送一封邮件需要的内容，对应 Java `MailSendMessage`（不含附件：HTTP 接口不支持附件）。
pub(super) struct MailSendMessage {
    pub log_id: i64,
    pub to_mails: Vec<String>,
    pub cc_mails: Vec<String>,
    pub bcc_mails: Vec<String>,
    pub account_id: i64,
    pub nickname: Option<String>,
    pub title: String,
    pub content: String,
}

const DEFAULT_TIMEOUT: Duration = Duration::from_secs(60);

/// 发送失败的原因，文案写入 `send_exception` 与运行日志：形如「SMTP 投递失败：服务器永久拒绝，应答码 550」，
/// 只由本地阶段、应答码（三位数字）与固定的原因分类拼成。
#[derive(Debug)]
pub(super) struct SendFailure(pub String);

/// 发送并返回 `Message-ID`（含尖括号）。
///
/// lettre 的异步传输只给 TCP 连接设超时，读写没有超时；这里直接驱动 SMTP 连接，
/// 「连接 + 问候 + EHLO」「STARTTLS」「AUTH」「投递」每一步各自限时，近似 JavaMail 的读超时，
/// 服务端不响应时任务不会永久挂起。
pub(super) async fn send(
    account: &mail_account::Model,
    message: &MailSendMessage,
) -> Result<String, SendFailure> {
    let (email, message_id) = build_message(account, message)?;
    let port = u16::try_from(account.port)
        .map_err(|_| SendFailure(format!("SMTP 服务器端口不合法: {}", account.port)))?;
    let step = u64::try_from(account.timeout)
        .ok()
        .filter(|millis| *millis > 0)
        .map_or(DEFAULT_TIMEOUT, Duration::from_millis);
    let tls = if account.ssl_enable || account.starttls_enable {
        Some(
            TlsParameters::new(account.host.clone())
                .map_err(|_| SendFailure("TLS 参数不合法（SMTP 服务器域名）".to_string()))?,
        )
    } else {
        None
    };
    let hello = ClientId::default();
    let wrapper = tls.clone().filter(|_| account.ssl_enable);
    let mut connection = within(
        step,
        "连接",
        AsyncSmtpConnection::connect_tokio1(
            (account.host.as_str(), port),
            Some(step),
            &hello,
            wrapper,
            None,
        ),
    )
    .await?;
    if let Some(parameters) = tls.filter(|_| !account.ssl_enable)
        && connection.can_starttls()
    {
        within(step, "STARTTLS", connection.starttls(parameters, &hello)).await?;
    }
    // JavaMail `auth=true`：服务端声明了可用的 AUTH 机制才认证，没有 AUTH 扩展时直接投递
    let mechanisms = [Mechanism::Plain, Mechanism::Login];
    if connection
        .server_info()
        .get_auth_mechanism(&mechanisms)
        .is_some()
    {
        // Hutool MailAccount#defaultIfEmpty：用户名 StrUtil.isBlank 时用发件邮箱认证
        let username = if account.username.chars().all(is_hutool_blank) {
            account.mail.clone()
        } else {
            account.username.clone()
        };
        let credentials = Credentials::new(username, account.password.clone());
        within(step, "认证", connection.auth(&mechanisms, &credentials)).await?;
    }
    within(
        step,
        "投递",
        connection.send(email.envelope(), &email.formatted()),
    )
    .await?;
    // 邮件已被接受；QUIT 失败不影响结果（JavaMail 关闭连接时同样忽略）
    if let Err(error) = within(step, "QUIT", connection.quit()).await {
        tracing::debug!(reason = %error.0, "SMTP QUIT 失败");
    }
    Ok(message_id)
}

async fn within<T>(
    limit: Duration,
    step: &str,
    future: impl Future<Output = Result<T, lettre::transport::smtp::Error>>,
) -> Result<T, SendFailure> {
    match tokio::time::timeout(limit, future).await {
        Ok(result) => result.map_err(|error| classify(step, &error)),
        Err(_) => Err(SendFailure(format!(
            "SMTP {step}超时（{} 毫秒）",
            limit.as_millis()
        ))),
    }
}

fn build_message(
    account: &mail_account::Model,
    message: &MailSendMessage,
) -> Result<(Message, String), SendFailure> {
    let from_address: Address = account
        .mail
        .parse()
        .map_err(|_| SendFailure("发件邮箱不合法".to_string()))?;
    let nickname = message.nickname.clone().filter(|name| !name.is_empty());
    let message_id = format!(
        "<{}@{}>",
        uuid::Uuid::new_v4().simple(),
        from_address.domain()
    );
    let mut builder: MessageBuilder = Message::builder()
        .from(Mailbox::new(nickname, from_address))
        .subject(message.title.clone())
        .message_id(Some(message_id.clone()))
        .date_now();
    for (kind, list) in [
        ("to", &message.to_mails),
        ("cc", &message.cc_mails),
        ("bcc", &message.bcc_mails),
    ] {
        for mail in list {
            let mailbox: Mailbox = mail
                .parse()
                .map_err(|_| SendFailure(format!("收件邮箱不合法（{mail}）")))?;
            builder = match kind {
                "to" => builder.to(mailbox),
                "cc" => builder.cc(mailbox),
                _ => builder.bcc(mailbox),
            };
        }
    }
    Ok((html_message(builder, &message.content)?, message_id))
}

fn html_message(builder: MessageBuilder, content: &str) -> Result<Message, SendFailure> {
    let mut email = builder
        .header(ContentType::TEXT_HTML)
        // SMTP 在 DATA 末尾补 CRLF，使用 Base64 让它不进入解码后的 HTML 正文。
        .header(ContentTransferEncoding::Base64)
        .body(content.as_bytes().to_vec())
        .map_err(|_| SendFailure("构建邮件失败".to_string()))?;
    fold_addresses(&mut email, "To");
    fold_addresses(&mut email, "Cc");
    Ok(email)
}

/// 按 JavaMail 的 76 列宽度在地址之间折行，续行的制表符按 8 列计。
/// 只处理 lettre 已解析且可直接写入邮件头的可打印 ASCII。其余保留原编码。
fn fold_addresses(email: &mut Message, name: &'static str) {
    let Some(raw) = email.headers().get_raw(name) else {
        return;
    };
    let mut used = name.len() + 2;
    if used + raw.len() <= 76 || !raw.bytes().all(|b| matches!(b, b' '..=b'~')) {
        return;
    }
    let mut folded = String::new();
    for address in raw.split(", ") {
        if !folded.is_empty() {
            if used + 2 + address.len() > 76 {
                folded.push_str(",\r\n\t");
                used = 8;
            } else {
                folded.push_str(", ");
                used += 2;
            }
        }
        folded.push_str(address);
        used += address.len();
    }
    let header = HeaderValue::dangerous_new_pre_encoded(
        HeaderName::new_from_ascii_str(name),
        raw.to_owned(),
        folded,
    );
    email.headers_mut().insert_raw(header);
}

/// 错误链里的 io 错误是 ConnectionRefused（只用于归类，文案不含底层原文）。
fn refused(error: &lettre::transport::smtp::Error) -> bool {
    let mut source: Option<&(dyn std::error::Error + 'static)> = std::error::Error::source(error);
    while let Some(cause) = source {
        if let Some(io) = cause.downcast_ref::<std::io::Error>()
            && io.kind() == std::io::ErrorKind::ConnectionRefused
        {
            return true;
        }
        source = cause.source();
    }
    false
}

/// lettre 错误归一化：只取错误种类与应答码，丢弃回复文本与底层错误链。
fn classify(step: &str, error: &lettre::transport::smtp::Error) -> SendFailure {
    let reason = if error.is_timeout() {
        "超时"
    } else if refused(error) {
        "服务器拒绝连接"
    } else if error.is_tls() {
        "TLS 握手或证书校验失败"
    } else if error.is_permanent() {
        "服务器永久拒绝"
    } else if error.is_transient() {
        "服务器暂时拒绝"
    } else if error.is_response() {
        "服务器应答无法解析"
    } else if error.is_client() {
        "客户端状态错误"
    } else if error.is_transport_shutdown() {
        "连接已关闭"
    } else {
        "连接或网络错误"
    };
    let code = error
        .status()
        .map(|code| format!("，应答码 {code}"))
        .unwrap_or_default();
    SendFailure(format!("SMTP {step}失败：{reason}{code}"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn folded_mail_preserves_recipients_and_html() {
        let mut builder = Message::builder()
            .from("from@example.org".parse().unwrap())
            .subject("这是一封很长的中文主题，用来观察 MIME 编码后的折行方式，包含 ASCII words and 标点！张三");
        for i in 0..6 {
            builder = builder.to(format!("receiver-number-{i}@mail.example.org")
                .parse()
                .unwrap());
        }
        let email = html_message(builder, "<p>test</p>").unwrap();
        let text = String::from_utf8(email.formatted()).unwrap();
        let (head, body) = text.split_once("\r\n\r\n").unwrap();
        assert!(head.contains("To: receiver-number-0@mail.example.org, receiver-number-1@mail.example.org,\r\n\treceiver-number-2@mail.example.org,\r\n\treceiver-number-3@mail.example.org,"));
        assert!(head.lines().all(|line| line.len() <= 76), "{head}");
        assert_eq!(body.trim_end(), "PHA+dGVzdDwvcD4=");
        assert_eq!(email.envelope().to().len(), 6);
    }
}
