<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\db\SqlServerConnection;

/**
 * 按 JDBC 地址建立 PDO 连接（同 Go `isConnectionOK`、`OpenJDBC`）。多个主机依次尝试，第一个能连上的为准。
 *
 * 超时：连接、读写各 5 秒（Java 走 JDBC 驱动的默认值：Connector/J 不限时，pgjdbc 10 秒）。
 * MySQL 的 sslMode：DISABLED 与 PREFERRED 都按明文连接（Connector/J 的 PREFERRED 先试 TLS、失败再明文；服务端强制
 * TLS 时 Java 能连上、这里连不上）；REQUIRED 走 TLS 不校验证书，VERIFY_CA、VERIFY_IDENTITY 走 TLS 并按系统 CA 校验。
 * 其余 Connector/J 参数（serverTimezone、allowPublicKeyRetrieval 等）不影响能否连上，不转换。
 * PostgreSQL 的 sslmode 原样交给 libpq，currentSchema 作为 search_path、ApplicationName 作为 application_name，
 * 库名为空时与 pgjdbc 一样用用户名。
 */
final class JdbcConnection
{
    private const int TIMEOUT_SECONDS = 5;

    /**
     * JdbcUtils#isConnectionOK：能建立连接即为成功，任何错误都按失败。
     */
    public static function isConnectionOK(string $url, string $username, string $password): bool
    {
        try {
            self::open($url, $username, $password);

            return true;
        } catch (\Throwable) {
            return false;
        }
    }

    /**
     * 打开连接；地址不支持或都连不上时抛异常（不带密码）。
     */
    public static function open(string $url, string $username, string $password): \PDO
    {
        $parsed = JdbcUrl::parse($url);
        if ($parsed === null) {
            throw new \RuntimeException('不支持的 JDBC 地址（只支持 jdbc:mysql://、jdbc:postgresql://、jdbc:sqlserver://）');
        }
        $last = null;
        foreach ($parsed->hosts as $host) {
            try {
                return match ($parsed->kind) {
                    JdbcUrl::MYSQL => self::openMysql($parsed, $host['host'], $host['port'], $username, $password),
                    JdbcUrl::SQLSERVER => self::openSqlServer($parsed, $host['host'], $host['port'], $username, $password),
                    default => self::openPostgresql($parsed, $host['host'], $host['port'], $username, $password),
                };
            } catch (\PDOException $e) {
                $last = $e;
            }
        }

        throw new \RuntimeException('连接数据源失败', 0, $last);
    }

    private static function openMysql(JdbcUrl $url, string $host, int $port, string $username, string $password): \PDO
    {
        $dsn = 'mysql:host=' . $host . ';port=' . $port . ($url->database === '' ? '' : ';dbname=' . $url->database);
        $options = [\PDO::ATTR_ERRMODE => \PDO::ERRMODE_EXCEPTION, \PDO::ATTR_TIMEOUT => self::TIMEOUT_SECONDS];
        $mode = $url->mysqlSslMode();
        if (in_array($mode, ['REQUIRED', 'VERIFY_CA', 'VERIFY_IDENTITY'], true)) {
            $options[\PDO::MYSQL_ATTR_SSL_CAPATH] = '/etc/ssl/certs';
            $options[\PDO::MYSQL_ATTR_SSL_VERIFY_SERVER_CERT] = $mode !== 'REQUIRED';
        }
        $previous = ini_set('mysqlnd.net_read_timeout', (string) self::TIMEOUT_SECONDS);
        try {
            return new \PDO($dsn, $username, $password, $options);
        } finally {
            if ($previous !== false) {
                ini_set('mysqlnd.net_read_timeout', $previous);
            }
        }
    }

    /** 加密与证书校验同 mssql-jdbc 的 encrypt、trustServerCertificate；语句超时 5 秒。 */
    private static function openSqlServer(JdbcUrl $url, string $host, int $port, string $username, string $password): \PDO
    {
        $encrypt = $url->sqlServerEncrypt() ?? throw new \PDOException('不支持的 encrypt');
        $trust = strtolower($url->params->first('trustservercertificate') ?? '') === 'true';
        $pdo = new \PDO(SqlServerConnection::dsn($host, $port, $url->database, $encrypt, $trust), $username, $password, [\PDO::ATTR_ERRMODE => \PDO::ERRMODE_EXCEPTION]);
        $pdo->setAttribute((int) constant('PDO::SQLSRV_ATTR_QUERY_TIMEOUT'), self::TIMEOUT_SECONDS);

        return $pdo;
    }

    private static function openPostgresql(JdbcUrl $url, string $host, int $port, string $username, string $password): \PDO
    {
        $settings = [
            'host=' . self::pgQuote($host),
            'port=' . $port,
            'sslmode=' . self::pgQuote($url->postgresqlSslMode()),
            'connect_timeout=' . self::TIMEOUT_SECONDS,
            'dbname=' . self::pgQuote($url->database === '' ? $username : $url->database),
        ];
        $schema = $url->params->first('currentSchema') ?? '';
        if ($schema !== '') {
            $settings[] = 'options=' . self::pgQuote('-csearch_path=' . str_replace(['\\', ' '], ['\\\\', '\\ '], $schema));
        }
        $name = $url->params->first('ApplicationName') ?? '';
        if ($name !== '') {
            $settings[] = 'application_name=' . self::pgQuote($name);
        }
        if (strpbrk(implode(' ', $settings), ";\0") !== false) {
            throw new \PDOException('连接参数含有不支持的字符');
        }

        return new \PDO('pgsql:' . implode(' ', $settings), $username, $password, [\PDO::ATTR_ERRMODE => \PDO::ERRMODE_EXCEPTION]);
    }

    /**
     * libpq 关键字/值连接串的单引号转义。
     */
    public static function pgQuote(string $value): string
    {
        return "'" . str_replace(['\\', "'"], ['\\\\', "\\'"], $value) . "'";
    }
}
