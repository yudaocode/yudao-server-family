# 各数据库使用仓库中的原始脚本。DB_PRODUCT 是实际启动的产品，DB_KIND 归到它的内核方言，
# 连接串、夹具和用例都按方言选择，DB_STARTER 是启动函数。
DB_PRODUCT="" DB_STARTER=""
configure_compatible_db() {
  DB_PRODUCT="$DB_KIND"
  DB_STARTER="start_$DB_KIND"
  DB_NETWORK_PORT=5432
  DB_SCHEME=postgres
  case "$DB_PRODUCT" in
    highgo) DB_IMAGE=qiuchenjun/highgo:hgdb-ee-6.0.4.1; DB_NETWORK_PORT=5866 ;;
    opengauss) DB_IMAGE=opengauss/opengauss:5.0.0 ;;
    oceanbase) DB_IMAGE=oceanbase/oceanbase-ce:4.4.2-lts; DB_NETWORK_PORT=2881; DB_SCHEME=mysql ;;
    mogdb) DB_IMAGE=swr.cn-north-4.myhuaweicloud.com/mogdb/mogdb:5.0.0; GAUSS_USER=omm; GAUSS_BIN_HOME=/usr/local/mogdb ;;
    gaussdb) DB_IMAGE=yudao-gaussdb-evidence:20261025; GAUSS_USER=omm; GAUSS_BIN_HOME=/opt/gaussdb ;;
    vastbase) DB_IMAGE=thankwhite/vastbase_g100:2.2.15; GAUSS_USER=vastbase; GAUSS_BIN_HOME=/home/vastbase/local/vastbase_17408 ;;
    polardb) DB_IMAGE=polardb/polardb_pg_local_instance:17 ;;
    sqlserver) DB_IMAGE=mcr.microsoft.com/mssql/server:2019-latest ;;
  esac
  case "$DB_PRODUCT" in
    mogdb|gaussdb|vastbase) DB_KIND=opengauss; DB_STARTER=start_gauss_product ;;
    polardb) DB_KIND=postgresql ;;
  esac
  INIT_SQL="$REPO_ROOT/sql/$DB_KIND/ruoyi-vue-pro.sql"
  if [[ "$DB_PRODUCT" == polardb ]]; then
    source "$REPO_ROOT/e2e/support/polardb.sh"
  else
    source "$REPO_ROOT/e2e/support/$DB_KIND.sh"
  fi
}

# 瀚高拒绝含数据库关键字的口令，随机字母会偶然拼出关键字，所以随机部分只用数字。openGauss 限长 32。
pg_test_password() {
  python3 -I -c 'import secrets; print("Yd1!" + "".join(secrets.choice("0123456789") for _ in range(28)))'
}

# 为每轮生成独立口令，兼顾瀚高和 openGauss 的复杂度要求。
configure_db_client() {
  DB_URL_USER="$DB_USER"
  MYSQL_CLIENT=mysql
  if [[ "$DB_KIND" == mariadb ]]; then MYSQL_CLIENT=mariadb; fi
  if [[ "$DB_KIND" == oceanbase ]]; then DB_URL_USER+="%40test"; fi
  if [[ "$DB_KIND" == highgo || "$DB_KIND" == opengauss || "$DB_KIND" == sqlserver || "${DB_PRODUCT:-}" == polardb ]]; then
    DB_PASSWORD="$(pg_test_password)"
  else
    DB_PASSWORD="$(rand_hex 16)"
  fi
}
