<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\web\binding\Params;

/**
 * 解析后的 JDBC 地址（同 Go `parseJDBCURL`）：只支持 `jdbc:mysql://` 与 `jdbc:postgresql://`（PHP 镜像带 pdo_mysql、
 * pdo_pgsql）。写法 `jdbc:类型://主机[:端口][,主机[:端口]…][/库名][?参数]`：主机为空时是 localhost，端口默认 3306、
 * 5432；IPv6 主机写在方括号里。前缀区分大小写、不去空白（DriverManager 找不到接受该地址的驱动时同样失败）。其它写法
 * （Connector/J 的 `address=(…)`、带 `用户@` 的主机）不支持，按无法连接处理。主机、库名含 `;` 或 NUL 时同样不支持
 * （PDO 的 DSN 以 `;` 分隔，避免拼进别的连接参数）。
 */
final readonly class JdbcUrl
{
    public const string MYSQL = 'mysql';
    public const string POSTGRESQL = 'postgresql';

    /**
     * @param list<array{host: string, port: int}> $hosts
     */
    private function __construct(
        public string $kind,
        public array $hosts,
        public string $database,
        public Params $params,
    ) {}

    public static function parse(string $raw): ?self
    {
        if (str_starts_with($raw, 'jdbc:mysql://')) {
            [$kind, $rest, $defaultPort] = [self::MYSQL, substr($raw, strlen('jdbc:mysql://')), 3306];
        } elseif (str_starts_with($raw, 'jdbc:postgresql://')) {
            [$kind, $rest, $defaultPort] = [self::POSTGRESQL, substr($raw, strlen('jdbc:postgresql://')), 5432];
        } else {
            return null;
        }
        [$rest, $query] = array_pad(explode('?', $rest, 2), 2, '');
        if (preg_match('/%(?![0-9A-Fa-f]{2})/', $query) === 1) {
            return null;
        }
        [$authority, $database] = array_pad(explode('/', $rest, 2), 2, '');
        if (preg_match('/%(?![0-9A-Fa-f]{2})/', $database) === 1) {
            return null;
        }
        $database = rawurldecode($database);
        if (strpbrk($authority, '@()') !== false || strpbrk($authority . $database, ";\0") !== false) {
            return null;
        }
        $hosts = [];
        foreach (explode(',', $authority) as $item) {
            $host = self::splitHostPort($item, $defaultPort);
            if ($host === null) {
                return null;
            }
            $hosts[] = $host;
        }

        return new self($kind, $hosts, $database, Params::parse($query));
    }

    /**
     * @return array{host: string, port: int}|null
     */
    private static function splitHostPort(string $item, int $defaultPort): ?array
    {
        $host = $item;
        $portText = '';
        if (str_starts_with($item, '[')) {
            $end = strpos($item, ']');
            if ($end === false) {
                return null;
            }
            $host = substr($item, 1, $end - 1);
            $portText = substr($item, $end + 1);
            if ($portText !== '') {
                if (!str_starts_with($portText, ':')) {
                    return null;
                }
                $portText = substr($portText, 1);
            }
        } elseif (($colon = strrpos($item, ':')) !== false) {
            $host = substr($item, 0, $colon);
            $portText = substr($item, $colon + 1);
        }
        if ($host === '') {
            $host = 'localhost';
        }
        $port = $defaultPort;
        if ($portText !== '') {
            if (preg_match('/^[+-]?\d{1,10}\z/', $portText) !== 1 || (int) $portText <= 0 || (int) $portText > 65535) {
                return null;
            }
            $port = (int) $portText;
        }

        return ['host' => $host, 'port' => $port];
    }

    /**
     * Connector/J 的 sslMode（默认 PREFERRED；旧参数 useSSL=false 即 DISABLED、useSSL=true 即 REQUIRED），大写返回。
     */
    public function mysqlSslMode(): string
    {
        $mode = strtoupper($this->params->first('sslMode') ?? '');
        if ($mode !== '') {
            return $mode;
        }

        return match (strtolower($this->params->first('useSSL') ?? '')) {
            'false' => 'DISABLED',
            'true' => 'REQUIRED',
            default => 'PREFERRED',
        };
    }

    /**
     * pgjdbc 的 sslmode：默认 prefer；只写 ssl=true 时为 verify-full。
     */
    public function postgresqlSslMode(): string
    {
        $mode = $this->params->first('sslmode') ?? '';
        if ($mode !== '') {
            return $mode;
        }

        return strcasecmp($this->params->first('ssl') ?? '', 'true') === 0 ? 'verify-full' : 'prefer';
    }
}
