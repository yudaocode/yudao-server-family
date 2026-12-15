#!/usr/bin/env bash
# S3、FTP、SFTP 客户端候选在本机替身上的验证（外置存储选型证据，库仍待定，不进主工程依赖与默认测试）。
# 用法：bash test/storage-candidates/run.sh（在 nodejs/ 下，先在本目录 pnpm install）。可选 DOCKER_CONTEXT（默认 desktop-linux）。
# 每次新建本轮专用的三个容器（同 e2e/go/run.sh --file-storage 的镜像与参数，只绑 127.0.0.1 随机端口，凭据随机，结束时按
# 名称删除）：MinIO（MINIO_DOMAIN=localhost，可测虚拟主机风格）、atmoz/sftp（用户 sftpuser，可写目录 /upload）、
# delfer/alpine-ftp-server（被动端口宿主与容器同号映射，ADDRESS=127.0.0.1）。然后 probe.mjs 逐个候选跑上传、读回、删除、
# 补偿等检查，读回另经 docker exec 在容器文件系统上核对。输出在 out/run-<时间>-<进程号>/（probe.log、result.json）。
set -euo pipefail
cd -- "$(dirname "$0")"
DOCKER_CONTEXT=${DOCKER_CONTEXT:-desktop-linux}
MINIO_IMAGE="minio/minio:RELEASE.2024-05-28T17-19-04Z"
SFTP_IMAGE="atmoz/sftp:latest"
FTP_IMAGE="delfer/alpine-ftp-server:latest"

docker_cmd() { docker --context "$DOCKER_CONTEXT" "$@"; }
rand_hex() { python3 -I -c "import secrets,sys; print(secrets.token_hex(int(sys.argv[1])))" "$1"; }

RUN_HEX=$(rand_hex 4)
RUN_LABEL="yudao-family-node-storage-candidates=$RUN_HEX"
mkdir -p out
OUT="$PWD/out/run-$(date +%Y%m%d-%H%M%S)-$$"
mkdir "$OUT"
echo "本轮输出：$OUT"
CONTAINERS=()

cleanup() {
  local status=$? name id
  for name in "${CONTAINERS[@]+"${CONTAINERS[@]}"}"; do
    # 只删本轮按名称与标签创建的容器
    id=$(docker_cmd ps -aq --filter "name=^/${name}$" --filter "label=$RUN_LABEL" || true)
    [[ -z "$id" ]] || docker_cmd rm -f -v "$id" >/dev/null || true
  done
  rm -f "$OUT"/*.env "$OUT/sftp-users.conf"
  exit "$status"
}
trap cleanup EXIT

# FTP 的控制端口与 5 个连续被动端口：同时绑住确认都可用、互不重叠后放开（同 e2e/go/run.sh 的 ftp_ports）
ftp_ports() {
  python3 -I - <<'PY'
import random
import socket

for _ in range(200):
    control, start = random.randrange(20000, 32768), random.randrange(20000, 32768 - 4)
    ports = [control, *range(start, start + 5)]
    if control in ports[1:]:
        continue
    held = []
    try:
        for port in ports:
            held.append(socket.socket())
            held[-1].bind(("127.0.0.1", port))
    except OSError:
        continue
    finally:
        for sock in held:
            sock.close()
    print(control, start, start + 4)
    break
else:
    raise SystemExit("200 次都没有找到可用的端口组合")
PY
}
mapped_port() { docker_cmd port "$1" "$2" | sed -n 's/^127\.0\.0\.1://p' | head -n 1; }
wait_tcp() {
  python3 -I - "$1" <<'PY'
import socket
import sys
import time

deadline = time.monotonic() + 60
while True:
    try:
        socket.create_connection(("127.0.0.1", int(sys.argv[1])), 2).close()
        break
    except OSError:
        if time.monotonic() > deadline:
            raise
        time.sleep(0.3)
PY
}

MINIO_USER="ak$(rand_hex 4)"; MINIO_PASS=$(rand_hex 16); SFTP_PASS=$(rand_hex 12); FTP_PASS=$(rand_hex 12)
(
  umask 077
  printf 'MINIO_ROOT_USER=%s\nMINIO_ROOT_PASSWORD=%s\nMINIO_DOMAIN=localhost\n' "$MINIO_USER" "$MINIO_PASS" >"$OUT/minio.env"
  printf 'sftpuser:%s:::upload\n' "$SFTP_PASS" >"$OUT/sftp-users.conf"
)
chmod 644 "$OUT/sftp-users.conf"

MINIO="yudao-family-node-sc-minio-$RUN_HEX"; CONTAINERS+=("$MINIO")
docker_cmd run -d --name "$MINIO" --label "$RUN_LABEL" --env-file "$OUT/minio.env" -p 127.0.0.1::9000 "$MINIO_IMAGE" \
  server /data >/dev/null
SFTP="yudao-family-node-sc-sftp-$RUN_HEX"; CONTAINERS+=("$SFTP")
docker_cmd run -d --name "$SFTP" --label "$RUN_LABEL" -v "$OUT/sftp-users.conf:/etc/sftp/users.conf:ro" \
  -p 127.0.0.1::22 "$SFTP_IMAGE" >/dev/null
FTP="yudao-family-node-sc-ftp-$RUN_HEX"; CONTAINERS+=("$FTP")
for attempt in 1 2 3 4 5; do
  read -r FTP_PORT PASV_MIN PASV_MAX <<<"$(ftp_ports)"
  (umask 077; printf 'USERS=ftpuser|%s\nADDRESS=127.0.0.1\nMIN_PORT=%s\nMAX_PORT=%s\n' "$FTP_PASS" "$PASV_MIN" "$PASV_MAX" \
    >"$OUT/ftp.env")
  if docker_cmd run -d --name "$FTP" --label "$RUN_LABEL" --env-file "$OUT/ftp.env" -p "127.0.0.1:$FTP_PORT:21" \
    -p "127.0.0.1:$PASV_MIN-$PASV_MAX:$PASV_MIN-$PASV_MAX" "$FTP_IMAGE" >/dev/null 2>"$OUT/ftp-run.err"; then
    break
  fi
  grep -qE 'address already in use|port is already allocated' "$OUT/ftp-run.err" || { cat "$OUT/ftp-run.err" >&2; exit 1; }
  id=$(docker_cmd ps -aq --filter "name=^/${FTP}$" --filter "label=$RUN_LABEL")
  [[ -z "$id" ]] || docker_cmd rm -f -v "$id" >/dev/null
  [[ $attempt -lt 5 ]] || { echo "FTP 端口连续 5 次冲突" >&2; exit 1; }
done

MINIO_PORT=$(mapped_port "$MINIO" 9000/tcp); SFTP_PORT=$(mapped_port "$SFTP" 22/tcp)
# 健康检查最多等 120 秒，超时即退出（cleanup 删除本轮容器）
MINIO_DEADLINE=$((SECONDS + 120))
until [[ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' --noproxy '*' "http://127.0.0.1:$MINIO_PORT/minio/health/live")" == "200" ]]; do
  [[ $SECONDS -lt $MINIO_DEADLINE ]] || { echo "MinIO 120 秒内没有通过健康检查" >&2; exit 1; }
  sleep 0.5
done
wait_tcp "$SFTP_PORT"; wait_tcp "$FTP_PORT"
# 端口可连后 sshd、vsftpd 还要几秒完成初始化（生成主机密钥、建用户）
sleep 3
echo "替身已就绪：MinIO 127.0.0.1:${MINIO_PORT}，SFTP 127.0.0.1:${SFTP_PORT}，FTP 127.0.0.1:${FTP_PORT}（被动 ${PASV_MIN}-${PASV_MAX}）"

{
  echo "node: $(node --version)"
  echo "images: $(docker_cmd image inspect -f '{{index .RepoTags 0}} {{.Id}}' "$MINIO_IMAGE" "$SFTP_IMAGE" "$FTP_IMAGE" | tr '\n' ';')"
  # 直接读 package.json（ssh2-sftp-client 的 exports 不导出它）；ssh2 是 ssh2-sftp-client 的依赖，在其真实目录旁
  node -e "const fs = require('fs'), path = require('path');
    const dirs = Object.fromEntries(['@aws-sdk/client-s3', '@aws-sdk/s3-request-presigner', 'minio', 'basic-ftp', 'ssh2-sftp-client']
      .map((p) => [p, fs.realpathSync('node_modules/' + p)]));
    dirs.ssh2 = path.join(dirs['ssh2-sftp-client'], '..', 'ssh2');
    for (const [p, dir] of Object.entries(dirs)) console.log(p + ': ' + JSON.parse(fs.readFileSync(path.join(dir, 'package.json'), 'utf8')).version);"
  echo "harness: $(git rev-parse HEAD)，本目录未提交改动 $(git status --porcelain -- . | wc -l | tr -d ' ') 个文件"
} >"$OUT/inputs.txt" 2>&1

SC_OUT="$OUT" SC_DOCKER_CONTEXT="$DOCKER_CONTEXT" \
  SC_S3_ENDPOINT="http://127.0.0.1:$MINIO_PORT" SC_S3_VHOST_ENDPOINT="http://localhost:$MINIO_PORT" \
  SC_S3_ACCESS_KEY="$MINIO_USER" SC_S3_SECRET_KEY="$MINIO_PASS" \
  SC_SFTP_HOST=127.0.0.1 SC_SFTP_PORT="$SFTP_PORT" SC_SFTP_USER=sftpuser SC_SFTP_PASSWORD="$SFTP_PASS" \
  SC_SFTP_BASE_PATH=/upload SC_SFTP_CONTAINER="$SFTP" SC_SFTP_CONTAINER_ROOT=/home/sftpuser \
  SC_FTP_HOST=127.0.0.1 SC_FTP_PORT="$FTP_PORT" SC_FTP_USER=ftpuser SC_FTP_PASSWORD="$FTP_PASS" \
  SC_FTP_BASE_PATH=/ftp/ftpuser/sc-abs SC_FTP_RELATIVE_BASE_PATH=sc-rel SC_FTP_CONTAINER="$FTP" \
  node probe.mjs 2>&1 | tee "$OUT/probe.log"
exit "${PIPESTATUS[0]}"
