<?php

declare(strict_types=1);

namespace tests\Unit\infra\datasource;

use app\framework\db\SqlServerConnection;
use app\infra\datasource\DataSourceConfigDO;
use app\infra\datasource\JdbcConnection;
use app\infra\datasource\JdbcUrl;
use PHPUnit\Framework\TestCase;

/**
 * JDBC 地址解析、sslMode 换算与主库展示（用例同 Go `infra/db/jdbc_test.go`）。
 */
final class JdbcUrlTest extends TestCase
{
    public function testParse(): void
    {
        $cases = [
            ['jdbc:mysql://127.0.0.1:3306/ruoyi-vue-pro?useSSL=false&serverTimezone=Asia/Shanghai', 'mysql', [['127.0.0.1', 3306]], 'ruoyi-vue-pro'],
            ['jdbc:mysql://db.example/yudao', 'mysql', [['db.example', 3306]], 'yudao'],
            ['jdbc:mysql://', 'mysql', [['localhost', 3306]], ''],
            ['jdbc:mysql://h1:3307,h2/x', 'mysql', [['h1', 3307], ['h2', 3306]], 'x'],
            ['jdbc:mysql://[::1]:3310/x%20y', 'mysql', [['::1', 3310]], 'x y'],
            ['jdbc:postgresql://127.0.0.1/yudao?sslmode=disable&currentSchema=s1', 'postgresql', [['127.0.0.1', 5432]], 'yudao'],
            ['jdbc:postgresql://[::1]/', 'postgresql', [['::1', 5432]], ''],
            ['jdbc:sqlserver://h;databaseName=x', 'sqlserver', [['h', 1433]], 'x'],
            // 主机、端口、库名的同义词与覆盖顺序同 mssql-jdbc：后写的覆盖先写的，serverName、portNumber 覆盖前面的主机、端口
            ['jdbc:sqlserver://h:1434;encrypt=false;databaseName=other; DATABASE = {a;b}}c} ;', 'sqlserver', [['h', 1434]], 'a;b}c'],
            ['jdbc:sqlserver://;serverName=h;databaseName=x', 'sqlserver', [['h', 1433]], 'x'],
            ['jdbc:sqlserver://a:1;SERVER=h;port=1434;databaseName=x;database=y', 'sqlserver', [['h', 1434]], 'y'],
            ['jdbc:sqlserver://;portNumber=1434', 'sqlserver', [['localhost', 1434]], ''],
            ['jdbc:sqlserver://h;user=;databaseName=y', 'sqlserver', [['h', 1433]], 'y'],
            ['jdbc:sqlserver://h', 'sqlserver', [['h', 1433]], ''],
        ];
        foreach ($cases as [$raw, $kind, $hosts, $database]) {
            $parsed = JdbcUrl::parse($raw);
            self::assertNotNull($parsed, $raw);
            self::assertSame($kind, $parsed->kind, $raw);
            self::assertSame(array_map(static fn(array $h): array => ['host' => $h[0], 'port' => $h[1]], $hosts), $parsed->hosts, $raw);
            self::assertSame($database, $parsed->database, $raw);
        }
        foreach ([
            '', ' jdbc:mysql://h/x', 'JDBC:MYSQL://h/x', 'jdbc:oracle:thin:@127.0.0.1:1521:xe',
            'jdbc:sqlserver://h\\instance;databaseName=x', 'jdbc:sqlserver://h,1433;databaseName=x', 'jdbc:sqlserver://h;databaseName', 'jdbc:sqlserver://h;databaseName={x',
            'jdbc:sqlserver://h;instanceName=i', 'jdbc:sqlserver://;serverName=h\\i', 'jdbc:sqlserver://;serverName={h;Database=x}', 'jdbc:sqlserver://h;portNumber=abc',
            'jdbc:mysql://user:pw@h/x', 'jdbc:mysql://address=(host=h)(port=3306)/x', 'jdbc:mysql://h:0/x', 'jdbc:mysql://h:70000/x',
            'jdbc:mysql://h:abc/x', 'jdbc:mysql://[::1/x', 'jdbc:mysql://h/x?a=%zz',
            // PDO 的 DSN 以 ; 分隔：主机、库名里的 ; 不能拼进别的连接参数
            'jdbc:mysql://h/x;unix_socket=/tmp/s', 'jdbc:mysql://h/x%3Bunix_socket=/tmp/s', 'jdbc:mysql://h/x%00',
        ] as $raw) {
            self::assertNull(JdbcUrl::parse($raw), $raw);
        }
    }

    public function testMysqlSslMode(): void
    {
        $cases = [
            '' => 'PREFERRED', 'useSSL=false' => 'DISABLED', 'useSSL=true' => 'REQUIRED', 'sslMode=DISABLED&useSSL=true' => 'DISABLED',
            'sslMode=required' => 'REQUIRED', 'sslMode=VERIFY_CA' => 'VERIFY_CA', 'sslMode=VERIFY_IDENTITY' => 'VERIFY_IDENTITY',
            'sslMode=PREFERRED&useSSL=false' => 'PREFERRED',
        ];
        foreach ($cases as $query => $want) {
            $parsed = JdbcUrl::parse('jdbc:mysql://h/x?' . $query);
            self::assertNotNull($parsed);
            self::assertSame($want, $parsed->mysqlSslMode(), $query);
        }
        $pg = JdbcUrl::parse('jdbc:postgresql://h/x?ssl=TRUE');
        self::assertNotNull($pg);
        self::assertSame('verify-full', $pg->postgresqlSslMode());
    }

    public function testSqlServerEncrypt(): void
    {
        foreach (['' => 'yes', ';encrypt=true' => 'yes', ';Encrypt=FALSE' => 'no', ';encrypt=strict' => 'strict', ';encrypt=maybe' => null] as $text => $want) {
            $parsed = JdbcUrl::parse('jdbc:sqlserver://h' . $text);
            self::assertNotNull($parsed);
            self::assertSame($want, $parsed->sqlServerEncrypt(), $text);
        }
        self::assertSame(
            'sqlsrv:Server=tcp:h,1433;Database={a;b}}c};LoginTimeout=5;Encrypt=yes;TrustServerCertificate=no',
            SqlServerConnection::dsn('h', 1433, 'a;b}c', 'yes', false),
        );
    }

    public function testMaster(): void
    {
        self::assertSame(
            'jdbc:sqlserver://h:1433;databaseName=yudao;encrypt=true;trustServerCertificate=true',
            DataSourceConfigDO::master('sqlserver://u:p@h:1433/yudao?trustServerCertificate=true&encrypt=true&password=leak')?->url,
        );
        $master = DataSourceConfigDO::master('mysql://ro%20ot:secret-pw@127.0.0.1:3306/yudao?charset=utf8mb4&tls=custom&password=leak&timezone=Asia%2FShanghai');
        self::assertNotNull($master);
        self::assertSame(
            ['id' => 0, 'name' => 'master', 'url' => 'jdbc:mysql://127.0.0.1:3306/yudao?charset=utf8mb4&timezone=Asia%2FShanghai', 'username' => 'ro ot', 'createTime' => null],
            $master->toRespVO(),
        );
        self::assertNull($master->password);
        self::assertSame('jdbc:mysql://db/yudao', DataSourceConfigDO::master('mysql://u:p@db/yudao')?->url);
        self::assertSame('jdbc:postgresql://h:5432/db?sslmode=disable', DataSourceConfigDO::master('postgres://u:p@h:5432/db?sslmode=disable&password=leak')?->url);
        self::assertSame('jdbc:postgresql://h/db', DataSourceConfigDO::master('postgresql://u:p@h/db')?->url);
        foreach (['', 'redis://u:p@h/db', 'mysql:///db', '::'] as $raw) {
            self::assertNull(DataSourceConfigDO::master($raw), $raw);
        }
    }

    public function testUnsupportedAndUnreachable(): void
    {
        self::assertFalse(JdbcConnection::isConnectionOK('jdbc:oracle:thin:@127.0.0.1:1521:xe', 'u', 'p'));
        $start = microtime(true);
        foreach (['jdbc:mysql://127.0.0.1:1/x', 'jdbc:postgresql://127.0.0.1:1/x'] as $raw) {
            self::assertFalse(JdbcConnection::isConnectionOK($raw, 'u', 'p'), $raw);
        }
        self::assertLessThan(10, microtime(true) - $start);
    }

    public function testPgQuote(): void
    {
        self::assertSame("'a b\\'c\\\\d'", JdbcConnection::pgQuote("a b'c\\d"));
    }
}
