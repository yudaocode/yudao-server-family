# 连接 Oracle 时使用的 PHP 镜像。Oracle Instant Client 依赖 glibc，不能装进 php.Dockerfile 的 Alpine 镜像；其余扩展与配置相同。
# 构建即接受 Oracle Instant Client 的许可条款。
FROM php:8.4-fpm

RUN set -eux; \
    case "$(uname -m)" in x86_64) arch=x64 ;; aarch64) arch=arm64 ;; *) echo "没有 $(uname -m) 的 Instant Client" >&2; exit 1 ;; esac; \
    [ "$arch" = arm64 ] && suffix=linux-arm64 || suffix=linuxx64; \
    apt-get update; \
    apt-get install -y --no-install-recommends unzip libfreetype-dev libpng-dev libjpeg62-turbo-dev; \
    apt-get install -y --no-install-recommends libaio1t64 || apt-get install -y --no-install-recommends libaio1; \
    [ -e "/usr/lib/$(uname -m)-linux-gnu/libaio.so.1" ] || ln -s libaio.so.1t64 "/usr/lib/$(uname -m)-linux-gnu/libaio.so.1"; \
    mkdir -p /opt/oracle /tmp/oracle; cd /tmp/oracle; \
    for part in basiclite sdk; do \
        curl -fsSL -o "$part.zip" "https://download.oracle.com/otn_software/linux/instantclient/instantclient-$part-$suffix.zip"; \
        unzip -qo "$part.zip" -d /opt/oracle; \
    done; \
    mv /opt/oracle/instantclient_* /opt/oracle/instantclient; \
    echo /opt/oracle/instantclient >/etc/ld.so.conf.d/oracle.conf; ldconfig; \
    docker-php-ext-configure gd --with-freetype --with-jpeg; \
    docker-php-ext-install -j2 pdo_mysql pcntl gd ftp; \
    pecl install redis-6.3.0; \
    printf 'instantclient,/opt/oracle/instantclient\n' | pecl install pdo_oci-1.2.0; \
    docker-php-ext-enable redis pdo_oci; \
    cd /; rm -rf /tmp/oracle /tmp/pear /var/lib/apt/lists/*; \
    php -m | grep -ix pdo_oci

COPY --from=composer:2 /usr/bin/composer /usr/bin/composer
COPY fpm-pool.conf /usr/local/etc/php-fpm.d/zz-yudao.conf
COPY php.ini /usr/local/etc/php/conf.d/zz-yudao.ini
# 会话字符集固定为 UTF-8，与 DSN 的 charset 一致
ENV NLS_LANG=AMERICAN_AMERICA.AL32UTF8
WORKDIR /app
