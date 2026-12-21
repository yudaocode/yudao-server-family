# 三种数据库各自使用仓库中的原始脚本。连接串、夹具按驱动方言选择。
configure_compatible_db() {
  INIT_SQL="$REPO_ROOT/sql/$DB_KIND/ruoyi-vue-pro.sql"
  source "$REPO_ROOT/e2e/support/$DB_KIND.sh"
  case "$DB_KIND" in
    highgo) DB_IMAGE=qiuchenjun/highgo:hgdb-ee-6.0.4.1; DB_NETWORK_PORT=5866; DB_SCHEME=postgres ;;
    opengauss) DB_IMAGE=opengauss/opengauss:5.0.0; DB_NETWORK_PORT=5432; DB_SCHEME=postgres ;;
    oceanbase) DB_IMAGE=oceanbase/oceanbase-ce:4.4.2-lts; DB_NETWORK_PORT=2881; DB_SCHEME=mysql ;;
  esac
}

# 瀚高拒绝含 db 的口令。将随机十六进制中的 b 一对一映射为 x，保留随机位数。
pg_test_password() {
  local suffix
  suffix="$(rand_hex 12)"
  printf 'Yd1!%s' "${suffix//b/x}"
}

# 为每轮生成独立口令，兼顾瀚高和 openGauss 的复杂度要求。
configure_db_client() {
  DB_URL_USER="$DB_USER"
  MYSQL_CLIENT=mysql
  if [[ "$DB_KIND" == mariadb ]]; then MYSQL_CLIENT=mariadb; fi
  if [[ "$DB_KIND" == oceanbase ]]; then DB_URL_USER+="%40test"; fi
  if [[ "$DB_KIND" == highgo || "$DB_KIND" == opengauss ]]; then
    DB_PASSWORD="$(pg_test_password)"
  else
    DB_PASSWORD="$(rand_hex 16)"
  fi
}
