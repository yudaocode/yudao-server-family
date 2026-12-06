<?php

declare(strict_types=1);

namespace app\framework\db;

use app\framework\config\YudaoConfig;
use think\db\ConnectionInterface;
use think\DbManager;

/**
 * 按 YUDAO_DATABASE_URL 建立 ThinkORM 连接。原生预处理（PDO::ATTR_EMULATE_PREPARES = false），数字列读成整数；
 * datetime 列按墙上时间读写，由应用按显式配置的时区换算（与 Java LocalDateTime 一致），SQL 里不用 NOW()。
 */
final class ConnectionFactory
{
    public static function connect(YudaoConfig $config): ConnectionInterface
    {
        $db = $config->database;
        $manager = new DbManager();
        $manager->setConfig([
            'default' => 'main',
            'connections' => [
                'main' => [
                    'type' => $db['scheme'],
                    'hostname' => $db['host'],
                    'hostport' => (string) $db['port'],
                    'database' => $db['database'],
                    'username' => $db['user'],
                    'password' => $db['password'],
                    'charset' => $db['scheme'] === 'mysql' ? 'utf8mb4' : 'utf8',
                    'prefix' => '',
                    'deploy' => 0,
                    'fields_strict' => true,
                    'fields_cache' => false,
                    'trigger_sql' => false,
                    'break_reconnect' => false,
                    'auto_param_bind' => true,
                    'params' => [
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
