# Excel 选型取证用的临时镜像：在主镜像上加 zip 扩展（PhpSpreadsheet 5.x 与 OpenSpout 都要求 ext-zip，主镜像没有）。
# 只供 excel-compat/run.sh 使用，标签 yudao-family-php:8.4-ftp-zip-probe；主镜像与主工程依赖不变。
FROM yudao-family-php:8.4-ftp

RUN set -eux; \
    apk add --no-cache libzip; \
    apk add --no-cache --virtual .build-deps $PHPIZE_DEPS libzip-dev; \
    docker-php-ext-install -j"$(nproc)" zip; \
    apk del .build-deps; \
    php -m | grep -E '^zip$'
