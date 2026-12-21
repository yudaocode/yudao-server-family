//! SQL Server 2019 用户表探针。Tiberius 只在此测试使用，不接入 SeaORM 业务库。
use std::env;
use tiberius::{AuthMethod, Client, Config};
use tokio::net::TcpStream;
use tokio_util::compat::{Compat, TokioAsyncWriteCompatExt};

type Db = Client<Compat<TcpStream>>;

// 对照 user::repo::select_page，部门与本人取并集，计数和分页共用条件。
const FILTER: &str = "FROM system_users WHERE tenant_id = @P1 AND deleted = 0
    AND (dept_id = @P2 OR id = @P3) AND username LIKE @P4";

async fn page(
    db: &mut Db,
    tenant: i64,
    user: i64,
    offset: i64,
) -> tiberius::Result<(i64, Vec<(i64, String)>)> {
    // Tiberius 0.12.3 的 into_results 会丢弃末尾的空结果集，单独取总数以覆盖越界页。
    let count = format!("SELECT COUNT_BIG(*) {FILTER}");
    let select = format!(
        "SELECT id, username {FILTER} ORDER BY id DESC OFFSET @P5 ROWS FETCH NEXT @P6 ROWS ONLY"
    );
    let filter: &[&dyn tiberius::ToSql] = &[&tenant, &11_i64, &user, &"%芋'道%"];
    let total = db
        .query(count, filter)
        .await?
        .into_row()
        .await?
        .unwrap()
        .get::<i64, _>(0)
        .unwrap();
    let mut params = filter.to_vec();
    params.extend_from_slice(&[&offset, &1_i64]);
    let rows = db
        .query(select, &params)
        .await?
        .into_first_result()
        .await?
        .iter()
        .map(|row| {
            (
                row.get::<i64, _>(0).unwrap(),
                row.get::<&str, _>(1).unwrap().to_owned(),
            )
        })
        .collect();
    Ok((total, rows))
}

#[tokio::test]
#[ignore = "使用 run.sh 创建独立 SQL Server 容器"]
async fn user_page_and_rollback() -> Result<(), Box<dyn std::error::Error>> {
    let mut config = Config::new();
    config.host("127.0.0.1");
    config.port(env::var("YUDAO_TEST_SQLSERVER_PORT")?.parse()?);
    config.database("rust_probe");
    config.authentication(AuthMethod::sql_server("sa", env::var("MSSQL_SA_PASSWORD")?));
    config.trust_cert(); // 仅用于临时容器的自签证书
    let tcp = TcpStream::connect(config.get_addr()).await?;
    let mut db = Client::connect(config, tcp.compat_write()).await?;

    db.simple_query("BEGIN TRANSACTION")
        .await?
        .into_results()
        .await?;
    let mut ids = Vec::new();
    for (tenant, dept, name, deleted) in [
        (91001_i64, 11_i64, "芋'道甲", false),
        (91001, 12, "芋'道乙", false),
        (91001, 12, "芋'道丙", false),
        (91001, 11, "芋'道丁", true),
        (91001, 11, "其他", false),
        (91002, 11, "芋'道戊", false),
    ] {
        let row = db
            .query(
                "INSERT INTO system_users (tenant_id, dept_id, username, nickname, deleted)
             OUTPUT INSERTED.id VALUES (@P1, @P2, @P3, @P3, @P4)",
                &[&tenant, &dept, &name, &deleted],
            )
            .await?
            .into_row()
            .await?
            .unwrap();
        ids.push(row.get::<i64, _>(0).unwrap());
    }
    assert_eq!(
        page(&mut db, 91001, ids[1], 0).await?,
        (2, vec![(ids[1], "芋'道乙".into())])
    );
    assert_eq!(
        page(&mut db, 91001, ids[1], 1).await?,
        (2, vec![(ids[0], "芋'道甲".into())])
    );
    assert_eq!(page(&mut db, 91001, ids[1], 2).await?, (2, vec![]));
    assert_eq!(
        page(&mut db, 91002, ids[1], 0).await?,
        (1, vec![(ids[5], "芋'道戊".into())])
    );

    db.simple_query("ROLLBACK TRANSACTION")
        .await?
        .into_results()
        .await?;
    let row = db
        .query(
            "SELECT COUNT_BIG(*) FROM system_users WHERE tenant_id IN (@P1, @P2)",
            &[&91001_i64, &91002_i64],
        )
        .await?
        .into_row()
        .await?
        .unwrap();
    assert_eq!(row.get::<i64, _>(0), Some(0));
    Ok(())
}
