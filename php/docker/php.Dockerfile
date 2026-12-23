# PHP 运行与开发镜像：FPM、Workerman 常驻进程、Composer 与测试共用同一份运行时。
# 扩展：pdo_mysql、pdo_pgsql、pcntl、posix（自带）、gd（freetype、png、jpeg）、opcache、ftp（FTP 文件存储器）、phpredis。
FROM php:8.4-fpm-alpine

RUN set -eux; \
    apk add --no-cache freetype libpng libjpeg-turbo libpq; \
    apk add --no-cache --virtual .build-deps $PHPIZE_DEPS freetype-dev libpng-dev libjpeg-turbo-dev postgresql-dev; \
    docker-php-ext-configure gd --with-freetype --with-jpeg; \
    docker-php-ext-install -j"$(nproc)" pdo_mysql pdo_pgsql pcntl gd opcache ftp; \
    pecl install redis-6.3.0; \
    docker-php-ext-enable redis; \
    apk del .build-deps; \
    rm -rf /tmp/pear; \
    php -m | grep -E '^(pdo_mysql|pdo_pgsql|pcntl|posix|gd|ftp|redis|Zend OPcache)$'

COPY --from=composer:2 /usr/bin/composer /usr/bin/composer
COPY fpm-pool.conf /usr/local/etc/php-fpm.d/zz-yudao.conf
COPY php.ini /usr/local/etc/php/conf.d/zz-yudao.ini
# 仅跨实例网关按需安装扩展，默认镜像不依赖外部 MQ。
ARG WITH_RABBITMQ=0
ARG WITH_KAFKA=0
RUN set -eu; \
    if [ "$WITH_RABBITMQ" = 1 ] || [ "$WITH_KAFKA" = 1 ]; then \
        apk add --no-cache --virtual .mq-build $PHPIZE_DEPS; \
        if [ "$WITH_RABBITMQ" = 1 ]; then \
            apk add --no-cache rabbitmq-c; apk add --no-cache --virtual .rabbit-build rabbitmq-c-dev; \
            pecl install amqp-2.1.2; docker-php-ext-enable amqp; apk del .rabbit-build; \
        fi; \
        if [ "$WITH_KAFKA" = 1 ]; then \
            apk add --no-cache librdkafka; apk add --no-cache --virtual .kafka-build librdkafka-dev; \
            pecl install rdkafka-6.0.5; docker-php-ext-enable rdkafka; apk del .kafka-build; \
        fi; \
        apk del .mq-build; rm -rf /tmp/pear; \
    fi
# SQL Server 按需安装 pdo_sqlsrv 与微软 ODBC Driver 18（amd64、arm64 都有 Alpine 包），构建即接受其许可条款。
ARG WITH_SQLSERVER=0
RUN set -eu; \
    if [ "$WITH_SQLSERVER" = 1 ]; then \
        case "$(uname -m)" in x86_64) arch=amd64 ;; aarch64) arch=arm64 ;; *) echo "没有 $(uname -m) 的 ODBC 驱动" >&2; exit 1 ;; esac; \
        apk add --no-cache unixodbc; \
        apk add --no-cache --virtual .sqlserver-build $PHPIZE_DEPS unixodbc-dev gnupg; \
        mkdir /tmp/odbc; cd /tmp/odbc; \
        base=https://download.microsoft.com/download/5b705670-6f53-4df8-a084-d6c6098d95d7/msodbcsql18_18.7.2.1-1_$arch; \
        curl -fsSL -o driver.apk "$base.apk"; curl -fsSL -o driver.sig "$base.sig"; \
        curl -fsSL -o microsoft.asc https://packages.microsoft.com/keys/microsoft.asc; \
        gpg --batch --homedir /tmp/odbc --import microsoft.asc; gpg --batch --homedir /tmp/odbc --verify driver.sig driver.apk; \
        apk add --no-cache --allow-untrusted ./driver.apk; \
        pecl install pdo_sqlsrv-5.13.0; docker-php-ext-enable pdo_sqlsrv; \
        cd /; apk del .sqlserver-build; rm -rf /tmp/odbc /tmp/pear; \
        php -m | grep -x pdo_sqlsrv; \
    fi
WORKDIR /app
