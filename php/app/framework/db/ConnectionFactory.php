<?php

declare(strict_types=1);

namespace app\framework\db;

use app\framework\config\YudaoConfig;
use app\framework\db\enums\DbType;
use think\db\ConnectionInterface;
use think\DbManager;

/**
 * 按 YUDAO_DATABASE_URL 建立 ThinkORM 连接。原生预处理（PDO::ATTR_EMULATE_PREPARES = false），数字列读成整数；
 * datetime 列按墙上时间读写，由应用按显式配置的时区换算（与 Java LocalDateTime 一致），SQL 里不用 NOW()。
 *
 * FPM 每个请求新建连接，不断线重连；常驻进程（网关）传 $reconnect = true，连接被服务端断开后由 ThinkORM 重连
 * （只在事务之外，网关只做只读的令牌查询）。
 */
final class ConnectionFactory
{
    public static function connect(YudaoConfig $config, bool $reconnect = false): ConnectionInterface
    {
        $db = $config->database;
        $manager = new DbManager();
        $manager->setConfig([
            'default' => 'main',
            'connections' => [
                'main' => [
                    'type' => match ($db['scheme']) {
                        DbType::POSTGRE_SQL => PostgresConnection::class,
                        DbType::SQL_SERVER => SqlServerConnection::class,
                        default => $db['scheme'],
                    },
                    'hostname' => $db['host'],
                    'hostport' => (string) $db['port'],
                    'database' => $db['database'],
                    'username' => $db['user'],
                    'password' => $db['password'],
                    'charset' => $db['scheme'] === DbType::MY_SQL ? 'utf8mb4' : 'utf8',
                    'prefix' => '',
                    'deploy' => 0,
                    'fields_strict' => true,
                    'fields_cache' => false,
                    'trigger_sql' => false,
                    'break_reconnect' => $reconnect,
                    'auto_param_bind' => true,
                    'encrypt' => $db['encrypt'] ?? true,
                    'trust_server_certificate' => $db['trustServerCertificate'] ?? false,
                    // pdo_sqlsrv 的连接不接受 EMULATE_PREPARES、TIMEOUT（默认原生预处理，超时写在 DSN）；数字按整数读取、
                    // 小数补上前导 0（默认读成 .50）要另开
                    'params' => $db['scheme'] === DbType::SQL_SERVER ? [
                        \PDO::ATTR_STATEMENT_CLASS => [TypedStatement::class],
                        (int) constant('PDO::SQLSRV_ATTR_FETCHES_NUMERIC_TYPE') => true,
                        (int) constant('PDO::SQLSRV_ATTR_FORMAT_DECIMALS') => true,
                    ] : [
                        \PDO::ATTR_EMULATE_PREPARES => false,
                        \PDO::ATTR_STRINGIFY_FETCHES => false,
                        \PDO::ATTR_TIMEOUT => 5,
                    ],
                ],
            ],
        ]);

        return $manager->connect('main');
    }
}
