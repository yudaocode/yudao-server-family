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
WORKDIR /app
