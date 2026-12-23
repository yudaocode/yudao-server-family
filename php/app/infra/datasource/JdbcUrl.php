<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\web\binding\Params;

/**
 * 解析后的 JDBC 地址（同 Go `parseJDBCURL`）：支持 `jdbc:mysql://`、`jdbc:postgresql://`、`jdbc:sqlserver://`，前缀区分
 * 大小写、不去空白（DriverManager 找不到接受该地址的驱动时同样失败）。SQL Server 的写法见 parseSqlServer，需要镜像装有
 * pdo_sqlsrv。
 *
 * 前两种写作 `jdbc:类型://主机[:端口][,主机[:端口]…][/库名][?参数]`：主机为空时是 localhost，端口默认 3306、5432；IPv6
 * 主机写在方括号里。其它写法（Connector/J 的 `address=(…)`、带 `用户@` 的主机）不支持，按无法连接处理。主机、库名含 `;`
 * 或 NUL 时同样不支持（PDO 的 DSN 以 `;` 分隔，避免拼进别的连接参数）。
 */
final readonly class JdbcUrl
{
    public const string MYSQL = 'mysql';
    public const string POSTGRESQL = 'postgresql';
    public const string SQLSERVER = 'sqlserver';

    /** mssql-jdbc 的同义属性名，都写小写。 */
    private const array SQLSERVER_SYNONYMS = ['server' => 'servername', 'port' => 'portnumber', 'database' => 'databasename'];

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
        } elseif (str_starts_with($raw, 'jdbc:sqlserver://')) {
            return self::parseSqlServer(substr($raw, strlen('jdbc:sqlserver://')));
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
     * mssql-jdbc 的 `[主机[:端口]][;属性=值]…`：属性名不分大小写（params 里存小写），值可以写在花括号里（`}}` 表示一个右花括号），
     * 重名取最后一个；serverName、portNumber 覆盖前面的主机、端口。命名实例（`主机\实例`、instanceName）不支持。
     */
    private static function parseSqlServer(string $rest): ?self
    {
        [$authority, $text] = array_pad(explode(';', $rest, 2), 2, '');
        $host = strpbrk($authority, "@\\/,\0") === false ? self::splitHostPort($authority, 1433) : null;
        if ($host === null || str_contains($text, "\0")) {
            return null;
        }
        $params = ['servername' => [$host['host']], 'portnumber' => [(string) $host['port']]];
        for ($i = 0; ($i += strspn($text, '; ', $i)) < strlen($text); $i += strlen($match[0])) {
            if (preg_match('/\G([^=]+)=\s*+(?:\{((?:[^}]|\}\})*)\}(?=\s*(?:;|\z))|([^{;][^;]*|))/A', $text, $match, 0, $i) !== 1) {
                return null;
            }
            $name = strtolower(trim($match[1]));
            $params[self::SQLSERVER_SYNONYMS[$name] ?? $name] = [isset($match[3]) ? trim($match[3]) : str_replace('}}', '}', $match[2] ?? '')];
        }
        $params = new Params($params);
        $name = $params->first('servername') ?? '';
        // 主机名会拼进 PDO 的 DSN，不能带分隔符
        if (strpbrk($name, '@\\/,;{}[]') !== false || ($params->first('instancename') ?? '') !== '') {
            return null;
        }
        $host = self::splitHostPort('[' . $name . ']:' . ($params->first('portnumber') ?? ''), 1433);

        return $host === null ? null : new self(self::SQLSERVER, [$host], $params->first('databasename') ?? '', $params);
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
     * mssql-jdbc 的 encrypt（默认 true）换成 ODBC 驱动的写法：yes、no 或 strict；不认识的值为 null。
     */
    public function sqlServerEncrypt(): ?string
    {
        return match (strtolower($this->params->first('encrypt') ?? 'true')) {
            'true', 'mandatory' => 'yes',
            'false', 'optional', 'no' => 'no',
            'strict' => 'strict',
            default => null,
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
