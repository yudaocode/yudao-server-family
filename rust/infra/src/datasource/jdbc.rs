//! 连接串：本服务主库的展示、JDBC 地址转成驱动连接串，以及对应 Java `JdbcUtils.isConnectionOK` 的连接校验。

use std::time::Duration;

use percent_encoding::{NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use sea_orm::{ConnectOptions, Database};
use yudao_framework::common::util::json::JsonLong;

use super::dto::DataSourceConfigRespVo;

/// 主库的编号，对应 Java `DataSourceConfigDO.ID_MASTER`。
pub(crate) const ID_MASTER: i64 = 0;
/// 主库名，对应 Java `spring.datasource.dynamic.primary` 的默认值。
const MASTER_NAME: &str = "master";
/// 连接校验的超时。
const CONNECT_TIMEOUT: Duration = Duration::from_secs(5);

/// 主库展示时保留的连接参数（非敏感项）；其它参数（证书与密钥路径、`password`、`options` 等）一律不展示。
const MASTER_PARAM_ALLOWLIST: &[&str] = &[
    "ssl-mode",
    "sslmode",
    "charset",
    "collation",
    "timezone",
    "application_name",
];

/// 本服务的连接串（`mysql://user:pass@host:port/db?...`）转成 Java 风格的主库配置：JDBC 地址与用户名。
///
/// 按 URL 结构解析，只拼出 `jdbc:{类型}://{主机}[:{端口}]/{库名}` 与白名单参数，密码与其它参数不出现在响应里；
/// 解析失败或不是 MySQL / PostgreSQL 时不展示主库。
pub(super) fn master_config(url: &str) -> Option<DataSourceConfigRespVo> {
    let parsed = url::Url::parse(url).ok()?;
    let jdbc_scheme = match parsed.scheme() {
        "mysql" => "mysql",
        "postgres" | "postgresql" => "postgresql",
        _ => return None,
    };
    let mut address = parsed.host_str().unwrap_or_default().to_owned();
    if let Some(port) = parsed.port() {
        address.push_str(&format!(":{port}"));
    }
    let params: Vec<String> = parsed
        .query_pairs()
        .filter(|(key, _)| MASTER_PARAM_ALLOWLIST.contains(&key.as_ref()))
        .map(|(key, value)| format!("{key}={}", utf8_percent_encode(&value, NON_ALPHANUMERIC)))
        .collect();
    let mut jdbc = format!("jdbc:{jdbc_scheme}://{address}{}", parsed.path());
    if !params.is_empty() {
        jdbc.push('?');
        jdbc.push_str(&params.join("&"));
    }
    Some(DataSourceConfigRespVo {
        id: JsonLong(ID_MASTER),
        name: MASTER_NAME.into(),
        url: jdbc,
        username: percent_decode_str(parsed.username())
            .decode_utf8_lossy()
            .into_owned(),
        create_time: None,
    })
}

/// JDBC 地址转成驱动可用的连接串，只支持编入了驱动的 MySQL（`jdbc:mysql://host:port/db?参数`）与
/// PostgreSQL（`jdbc:postgresql://host:port/db?参数`，以及同协议的 `jdbc:opengauss://`、
/// `jdbc:kingbase8://`，后者默认端口 54321）；其它地址返回 `None`。
///
/// JDBC 参数驱动大多不识别：MySQL 的参数（`useSSL` 等）全部丢弃；PostgreSQL 保留 `sslmode`，`currentSchema`
/// 换成 `options=-c search_path=…`（pgjdbc 同样以它作为连接的当前 schema），其余丢弃。
fn jdbc_to_driver_url(jdbc: &str, username: &str, password: &str) -> Option<String> {
    let jdbc = jdbc.trim();
    let (kind, rest) = jdbc.strip_prefix("jdbc:")?.split_once("://")?;
    let scheme = match kind {
        "mysql" => "mysql",
        "postgresql" | "opengauss" | "kingbase8" => "postgres",
        _ => return None,
    };
    let (address, query) = rest.split_once('?').unwrap_or((rest, ""));
    if address.is_empty() {
        return None;
    }
    let user = utf8_percent_encode(username, NON_ALPHANUMERIC);
    let password = utf8_percent_encode(password, NON_ALPHANUMERIC);
    let mut url = format!("{scheme}://{user}:{password}@{address}");
    if kind == "kingbase8" {
        let mut parsed = url::Url::parse(&url).ok()?;
        if parsed.port().is_none() {
            parsed.set_port(Some(54321)).ok()?;
        }
        url = parsed.into();
    }
    if scheme == "postgres" {
        let params: Vec<String> = url::form_urlencoded::parse(query.as_bytes())
            .filter_map(|(key, value)| match key.as_ref() {
                "sslmode" => Some(format!(
                    "sslmode={}",
                    utf8_percent_encode(&value, NON_ALPHANUMERIC)
                )),
                "currentSchema" => {
                    // options 按空白切分参数：空白与反斜杠前加反斜杠，整个值只作为 search_path 一项设置
                    let mut escaped = String::new();
                    for c in value.chars() {
                        if c == '\\' || c.is_ascii_whitespace() {
                            escaped.push('\\');
                        }
                        escaped.push(c);
                    }
                    Some(format!(
                        "options={}",
                        utf8_percent_encode(&format!("-c search_path={escaped}"), NON_ALPHANUMERIC)
                    ))
                }
                _ => None,
            })
            .collect();
        if !params.is_empty() {
            url.push('?');
            url.push_str(&params.join("&"));
        }
    }
    Some(url)
}

/// 数据源校验与代码生成都使用单连接的临时池。
pub(crate) fn jdbc_options(jdbc: &str, username: &str, password: &str) -> Option<ConnectOptions> {
    let url = jdbc_to_driver_url(jdbc, username, password)?;
    let mut options = yudao_framework::db::connect_options(&url);
    options
        .connect_timeout(CONNECT_TIMEOUT)
        .acquire_timeout(CONNECT_TIMEOUT)
        .max_connections(1);
    Some(options)
}

/// 对应 Java `JdbcUtils.isConnectionOK`：能建立连接即为成功。
pub(super) async fn is_connection_ok(url: &str, username: &str, password: &str) -> bool {
    let Some(options) = jdbc_options(url, username, password) else {
        return false;
    };
    match Database::connect(options).await {
        Ok(db) => {
            let ok = db.ping().await.is_ok();
            let _ = db.close().await;
            ok
        }
        Err(_) => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn url_conversion() {
        let master =
            master_config("mysql://root:p%40ss@127.0.0.1:3306/yudao?ssl-mode=disabled").unwrap();
        assert_eq!(
            master.url,
            "jdbc:mysql://127.0.0.1:3306/yudao?ssl-mode=disabled"
        );
        assert_eq!(master.username, "root");
        // 密码、证书与未知参数都不展示；用户名解码；IPv6 主机保留方括号
        let master = master_config(
            "postgres://ro%20ot:secret-pw@[::1]:5432/yudao?sslmode=require&sslkey=/k/client.key&password=leak&application_name=yd",
        )
        .unwrap();
        assert_eq!(
            master.url,
            "jdbc:postgresql://[::1]:5432/yudao?sslmode=require&application_name=yd"
        );
        assert_eq!(master.username, "ro ot");
        let json = serde_json::to_string(&master).unwrap();
        assert!(
            !json.contains("secret-pw") && !json.contains("leak") && !json.contains("client.key"),
            "{json}"
        );
        assert_eq!(
            master_config("mysql://u:p@h").unwrap().url,
            "jdbc:mysql://h"
        );
        assert!(master_config("sqlite://x.db").is_none());
        assert!(master_config("not a url").is_none());
        assert_eq!(
            jdbc_to_driver_url(
                "jdbc:mysql://127.0.0.1:3306/yudao?useSSL=false&serverTimezone=Asia/Shanghai",
                "ro ot",
                "p@ss"
            )
            .as_deref(),
            Some("mysql://ro%20ot:p%40ss@127.0.0.1:3306/yudao")
        );
        assert_eq!(
            jdbc_to_driver_url("jdbc:postgresql://127.0.0.1:5432/yudao", "a", "b").as_deref(),
            Some("postgres://a:b@127.0.0.1:5432/yudao")
        );
        assert_eq!(
            jdbc_to_driver_url(
                "jdbc:postgresql://[::1]:5432/yudao?sslmode=require&currentSchema=my schema&ApplicationName=x",
                "a",
                "b"
            )
            .as_deref(),
            Some(
                "postgres://a:b@[::1]:5432/yudao?sslmode=require&options=%2Dc%20search%5Fpath%3Dmy%5C%20schema"
            )
        );
        for (jdbc, expected) in [
            (
                "jdbc:opengauss://h:15400/yudao",
                "postgres://a:p%40b@h:15400/yudao",
            ),
            (
                "jdbc:kingbase8://h/yudao",
                "postgres://a:p%40b@h:54321/yudao",
            ),
            (
                "jdbc:kingbase8://[::1]:5432/yudao",
                "postgres://a:p%40b@[::1]:5432/yudao",
            ),
        ] {
            assert_eq!(
                jdbc_to_driver_url(jdbc, "a", "p@b").as_deref(),
                Some(expected)
            );
        }
        assert_eq!(jdbc_to_driver_url("jdbc:dm://h/x", "a", "b"), None);
        assert_eq!(
            jdbc_to_driver_url("jdbc:oracle:thin:@127.0.0.1:1521/x", "a", "b"),
            None
        );
        assert_eq!(jdbc_to_driver_url("jdbc:postgresql://", "a", "b"), None);
    }
}
