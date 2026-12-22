//! 建立数据库连接池。

use sea_orm::{ConnectOptions, Database, DatabaseConnection, DbErr};
use url::Url;

use crate::common::exception::Result;

const STATEMENT_CACHE: &str = "statement-cache-capacity";

/// 主库和代码生成临时数据源共用的连接选项。OceanBase 默认每会话只允许 50 个游标，
/// SQLx 默认缓存 100 条语句会触发 5930。MySQL 协议默认留出余量，显式配置由驱动解析。
pub fn connect_options(url: &str) -> ConnectOptions {
    let mut options = if let Ok(mut parsed) = Url::parse(url)
        && parsed.scheme() == "mysql"
        && !parsed.query_pairs().any(|(key, _)| key == STATEMENT_CACHE)
    {
        parsed.query_pairs_mut().append_pair(STATEMENT_CACHE, "32");
        ConnectOptions::new(parsed)
    } else {
        ConnectOptions::new(url)
    };
    options.sqlx_logging(false);
    options
}

/// 建立连接池。连接串形如 `mysql://user:password@host:3306/database` 或
/// `postgres://user:password@host:5432/database`。
pub async fn connect(url: &str) -> Result<DatabaseConnection, DbErr> {
    Database::connect(connect_options(url)).await
}

#[cfg(test)]
mod tests {
    use super::*;
    use sea_orm::sqlx::{ConnectOptions as _, mysql::MySqlConnectOptions};

    #[test]
    fn mysql_cache_default_reaches_driver_without_changing_credentials() {
        let options = connect_options("mysql://u%40test:p%3F%23@localhost:2881/db?charset=utf8");
        let driver = options.get_url().parse::<MySqlConnectOptions>().unwrap();
        assert_eq!(driver.get_username(), "u@test");
        assert_eq!(driver.get_charset(), "utf8");
        assert_eq!(
            Url::parse(options.get_url()).unwrap().password(),
            Some("p%3F%23")
        );
        assert!(
            driver
                .to_url_lossy()
                .query_pairs()
                .any(|(k, v)| k == STATEMENT_CACHE && v == "32")
        );
    }

    #[test]
    fn explicit_mysql_cache_and_postgres_urls_are_unchanged() {
        for url in [
            "mysql://localhost/db?statement-cache-capacity=0",
            "mysql://localhost/db?charset=utf8&statement-cache-capacity=100",
            "mysql://localhost/db?statement%2Dcache-capacity=8",
            "postgresql://localhost/db?application_name=admin",
        ] {
            assert_eq!(connect_options(url).get_url(), url);
        }
        let invalid = connect_options("mysql://localhost/db?statement-cache-capacity=bad");
        assert!(invalid.get_url().parse::<MySqlConnectOptions>().is_err());
    }
}
