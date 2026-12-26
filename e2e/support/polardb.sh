# PolarDB PostgreSQL 版的单机实例。镜像入口会另建只读副本并改用共享存储，这里只起一个主库。
start_polardb() {
  local POSTGRES_PASSWORD="$(pg_test_password)" deadline
  export POSTGRES_PASSWORD
  CONTAINER_ID="$(docker_cmd run -d --memory=1500m --shm-size=512m --name "$CONTAINER_NAME" --label "$RUN_LABEL" \
    --user postgres -e POSTGRES_PASSWORD -e PGDATA=/tmp/yddata -p 127.0.0.1::5432 "$@" --entrypoint bash "$DB_IMAGE" -ec '
      umask 077
      export PATH=/u01/polardb_pg/bin:$PATH
      printf "%s\n" "$POSTGRES_PASSWORD" >/tmp/initial-password
      initdb -D "$PGDATA" -E UTF8 --pwfile=/tmp/initial-password --auth-host=scram-sha-256
      rm -f /tmp/initial-password
      unset POSTGRES_PASSWORD
      echo "host all all 0.0.0.0/0 scram-sha-256" >>"$PGDATA/pg_hba.conf"
      exec postgres -D "$PGDATA" -c listen_addresses="*" -c shared_buffers=128MB
    ')"
  DB_PORT="$(docker_cmd port "$CONTAINER_ID" 5432/tcp | sed -n 's/^127\.0\.0\.1://p' | head -n 1)"
  # 镜像设置了 PGHOST=127.0.0.1，管理员走 TCP 需要口令，这里指定本机套接字。
  local admin=(/u01/polardb_pg/bin/psql -X -h /tmp -d postgres -v ON_ERROR_STOP=1 -q)
  deadline=$((SECONDS + DB_TIMEOUT_SECONDS))
  until docker_cmd exec -u postgres "$CONTAINER_ID" "${admin[@]}" -c 'SELECT 1' >/dev/null 2>&1; do
    [[ "$(docker_cmd inspect -f '{{.State.Running}}' "$CONTAINER_ID")" == true ]] || fail "PolarDB 容器已退出"
    (( SECONDS < deadline )) || fail "PolarDB 启动超时"
    sleep 1
  done
  # 口令经标准输入传递，不出现在命令行。
  docker_cmd exec -i -u postgres "$CONTAINER_ID" "${admin[@]}" <<SQL
CREATE USER $DB_USER WITH PASSWORD '$DB_PASSWORD';
CREATE DATABASE $DB_NAME OWNER $DB_USER;
SQL
  (
    export PGPASSWORD="$DB_PASSWORD"
    docker_cmd exec -i -e PGPASSWORD "$CONTAINER_ID" psql -X -h127.0.0.1 -U "$DB_USER" -d "$DB_NAME" \
      -q -v ON_ERROR_STOP=1 -f - <"$INIT_SQL" >"$RUN_DIR/import.log" 2>&1 || fail "PolarDB 导入失败，见 $RUN_DIR/import.log"
  )
  log "$(docker_cmd exec -u postgres "$CONTAINER_ID" "${admin[@]}" -At -c 'SELECT version()')"
}
