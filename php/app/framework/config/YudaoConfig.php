<?php

declare(strict_types=1);

namespace app\framework\config;

use app\framework\db\Encryptor;
use app\framework\db\enums\DbType;

/**
 * 运行配置，全部来自 YUDAO_* 环境变量（变量名与 Rust、Go 一致）。连接串解析失败时只报格式说明，不回显原值。
 */
final readonly class YudaoConfig
{
    /**
     * @param array{scheme: string, host: string, port: int, user: string, password: string, database: string} $database
     * @param array{host: string, port: int, user: ?string, password: ?string, database: int} $redis
     */
    public function __construct(
        public array $database,
        public array $redis,
        public string $timeZone,
        public bool $captchaEnable,
        public string $captchaType,
        public string $captchaWaterMark,
        public string $logLevel,
        public string $channelHost,
        public int $channelPort,
        public bool $sseEnable = false,
        public int $sseHeartbeatIntervalMillis = 25000,
        public int $pushRecheckIntervalMillis = 25000,
        public string $gatewayListen = '127.0.0.1:9502',
        public string $channelListenHost = '127.0.0.1',
        public bool $accessLogEnable = true,
        public string $databaseUrl = '',
        public string $encryptorPassword = Encryptor::DEFAULT_PASSWORD,
        public int $smsCodeBegin = 100000,
        public int $smsCodeEnd = 999999,
        public string $socialApiBaseOverride = '',
        public int $jobReconcileIntervalMillis = 1000,
        public bool $jobClusterEnable = false,
        public bool $openapiEnable = false,
        public bool $webSocketEnable = true,
    ) {}

    /**
     * @param array<string, string|false> $env 测试时传入；默认读取进程环境
     */
    public static function fromEnv(?array $env = null): self
    {
        $get = static function (string $name, string $default = '') use ($env): string {
            $value = $env === null ? getenv($name) : ($env[$name] ?? false);

            return ($value === false || $value === '') ? $default : $value;
        };
        $databaseUrl = $get('YUDAO_DATABASE_URL');
        if ($databaseUrl === '') {
            throw new \RuntimeException('缺少 YUDAO_DATABASE_URL（mysql://用户:密码@主机:端口/库名）');
        }
        $redisUrl = $get('YUDAO_REDIS_URL');
        if ($redisUrl === '') {
            throw new \RuntimeException('缺少 YUDAO_REDIS_URL（redis://:密码@主机:端口/库号）');
        }
        $timeZone = $get('YUDAO_TIME_ZONE', 'Asia/Shanghai');
        try {
            new \DateTimeZone($timeZone);
        } catch (\Exception) {
            throw new \RuntimeException('YUDAO_TIME_ZONE 不是合法的时区');
        }
        $captchaType = $get('YUDAO_CAPTCHA_TYPE', 'blockPuzzle');
        if (!in_array($captchaType, ['blockPuzzle', 'clickWord', 'pictureWord'], true)) {
            throw new \RuntimeException('YUDAO_CAPTCHA_TYPE 只能是 blockPuzzle、clickWord、pictureWord');
        }
        [$smsCodeBegin, $smsCodeEnd] = self::parseSmsCodeRange($get('YUDAO_SMS_CODE_BEGIN'), $get('YUDAO_SMS_CODE_END'));
        $logLevel = strtolower($get('YUDAO_LOG_LEVEL', 'info'));
        if (!in_array($logLevel, ['debug', 'info', 'warn', 'error'], true)) {
            throw new \RuntimeException('YUDAO_LOG_LEVEL 只能是 debug、info、warn、error');
        }

        return new self(
            database: self::parseDatabaseUrl($databaseUrl),
            redis: self::parseRedisUrl($redisUrl),
            timeZone: $timeZone,
            captchaEnable: self::parseBool('YUDAO_CAPTCHA_ENABLE', $get('YUDAO_CAPTCHA_ENABLE'), true),
            captchaType: $captchaType,
            captchaWaterMark: $get('YUDAO_CAPTCHA_WATER_MARK', '芋道源码'),
            logLevel: $logLevel,
            channelHost: $get('YUDAO_CHANNEL_HOST', '127.0.0.1'),
            channelPort: self::parsePort('YUDAO_CHANNEL_PORT', $get('YUDAO_CHANNEL_PORT', '2206')),
            webSocketEnable: self::parseBool('YUDAO_WEBSOCKET_ENABLE', $get('YUDAO_WEBSOCKET_ENABLE'), true),
            sseEnable: self::parseBool('YUDAO_SSE_ENABLE', $get('YUDAO_SSE_ENABLE'), false),
            sseHeartbeatIntervalMillis: self::parseDurationMillis('YUDAO_SSE_HEARTBEAT_INTERVAL', $get('YUDAO_SSE_HEARTBEAT_INTERVAL'), 25000),
            pushRecheckIntervalMillis: self::parseDurationMillis('YUDAO_PUSH_RECHECK_INTERVAL', $get('YUDAO_PUSH_RECHECK_INTERVAL'), 25000),
            gatewayListen: self::parseListen('YUDAO_GATEWAY_LISTEN', $get('YUDAO_GATEWAY_LISTEN', '127.0.0.1:9502')),
            channelListenHost: $get('YUDAO_CHANNEL_LISTEN_HOST', '127.0.0.1'),
            // yudao.access-log.enable：Java 缺省开启；错误日志没有开关
            openapiEnable: self::parseBool('YUDAO_OPENAPI_ENABLE', $get('YUDAO_OPENAPI_ENABLE'), false),
            accessLogEnable: self::parseBool('YUDAO_ACCESS_LOG_ENABLE', $get('YUDAO_ACCESS_LOG_ENABLE'), true),
            // 原始连接串只用于数据源配置里编号 0 的主库展示（转成 JDBC 形式，不含密码）
            databaseUrl: $databaseUrl,
            encryptorPassword: self::parseEncryptorPassword($get('YUDAO_ENCRYPTOR_PASSWORD', Encryptor::DEFAULT_PASSWORD)),
            smsCodeBegin: $smsCodeBegin,
            smsCodeEnd: $smsCodeEnd,
            socialApiBaseOverride: self::parseSocialApiBaseOverride($get('YUDAO_SOCIAL_API_BASE_OVERRIDE')),
            // 调度进程对账 infra_job 的间隔（第 9 节「调度」），默认 1 秒
            jobClusterEnable: self::parseBool('YUDAO_JOB_CLUSTER_ENABLE', $get('YUDAO_JOB_CLUSTER_ENABLE'), false),
            jobReconcileIntervalMillis: self::parseDurationMillis('YUDAO_JOB_RECONCILE_INTERVAL', $get('YUDAO_JOB_RECONCILE_INTERVAL'), 1000),
        );
    }

    /**
     * YUDAO_SOCIAL_API_BASE_OVERRIDE（只供测试，默认空）：社交平台的服务端请求改发到本机替身，Host 头仍是平台域名。只接受
     * `http://127.0.0.1:端口` 与 `http://host.docker.internal:端口`（Go 只接受前者；PHP 的 FPM 在容器里，经后者访问宿主机
     * 上的替身），末尾的 `/` 去掉，不接受其它主机。
     */
    public static function parseSocialApiBaseOverride(string $value): string
    {
        if ($value === '') {
            return '';
        }
        if (preg_match('#^http://(127\.0\.0\.1|host\.docker\.internal):(\d{1,5})/?\z#', $value, $matches) !== 1) {
            throw new \RuntimeException('YUDAO_SOCIAL_API_BASE_OVERRIDE 只接受 http://127.0.0.1:端口 或 http://host.docker.internal:端口');
        }
        self::parsePort('YUDAO_SOCIAL_API_BASE_OVERRIDE', $matches[2]);

        return 'http://' . $matches[1] . ':' . $matches[2];
    }

    /**
     * yudao.sms-code.begin-code、end-code（YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END，默认 100000、999999，同 Go）：非负整数，
     * 0 ≤ 起始 ≤ 结束 ≤ 999999（system_sms_code.code 是 varchar(6)）。Java 不校验：起始大于结束时发送报
     * IllegalArgumentException，超过 6 位时写库失败。
     *
     * @return array{0: int, 1: int}
     */
    public static function parseSmsCodeRange(string $begin, string $end): array
    {
        $range = [100000, 999999];
        foreach (['YUDAO_SMS_CODE_BEGIN' => $begin, 'YUDAO_SMS_CODE_END' => $end] as $name => $value) {
            if ($value === '') {
                continue;
            }
            if (preg_match('/^\+?[0-9]{1,18}$/', $value) !== 1) {
                throw new \RuntimeException($name . ' 只能是非负整数');
            }
            $range[$name === 'YUDAO_SMS_CODE_BEGIN' ? 0 : 1] = (int) $value;
        }
        $reason = match (true) {
            $range[0] > $range[1] => '验证码范围的起始值不能大于结束值',
            $range[1] > 999999 => '验证码范围的结束值不能超过 999999（验证码列宽 6）',
            default => null,
        };
        if ($reason !== null) {
            throw new \RuntimeException('YUDAO_SMS_CODE_BEGIN、YUDAO_SMS_CODE_END 不合法：' . $reason);
        }

        return $range;
    }

    /**
     * 时长配置（Spring Boot Duration 的常用写法）：纯数字按毫秒，或带 ms、s、m、h、d 单位；必须大于 0，空值取默认。
     */
    public static function parseDurationMillis(string $name, string $value, int $default): int
    {
        if ($value === '') {
            return $default;
        }
        if (preg_match('/^(\d{1,9})(ms|s|m|h|d)?\z/', $value, $matches) !== 1) {
            throw new \RuntimeException($name . ' 不是合法的时长（如 25000、500ms、25s）');
        }
        $amount = (int) $matches[1];
        $millis = match ($matches[2] ?? '') {
            's' => $amount * 1000,
            'm' => $amount * 60_000,
            'h' => $amount * 3_600_000,
            'd' => $amount * 86_400_000,
            default => $amount,
        };
        if ($millis <= 0) {
            throw new \RuntimeException($name . ' 必须大于 0');
        }

        return $millis;
    }

    /**
     * 监听地址：主机:端口。
     */
    public static function parseListen(string $name, string $value): string
    {
        if (preg_match('/^([A-Za-z0-9.\-]+):(\d{1,5})\z/', $value, $matches) !== 1) {
            throw new \RuntimeException($name . ' 格式应为 主机:端口');
        }
        self::parsePort($name, $matches[2]);

        return $value;
    }

    /**
     * mybatis-plus.encryptor.password（YUDAO_ENCRYPTOR_PASSWORD，默认同 Java）：加密字段的 AES 密钥，只能是 16、24、32
     * 字节，启动时检查（同 Go）。
     */
    private static function parseEncryptorPassword(string $value): string
    {
        if (!in_array(strlen($value), [16, 24, 32], true)) {
            throw new \RuntimeException('YUDAO_ENCRYPTOR_PASSWORD 只能是 16、24、32 字节');
        }

        return $value;
    }

    private static function parsePort(string $name, string $value): int
    {
        if (preg_match('/^\d{1,5}\z/', $value) !== 1 || (int) $value < 1 || (int) $value > 65535) {
            throw new \RuntimeException($name . ' 不是合法的端口');
        }

        return (int) $value;
    }

    /**
     * 布尔配置：与 Go strconv.ParseBool 接受同一组写法，空值取默认。
     */
    public static function parseBool(string $name, string $value, bool $default): bool
    {
        if ($value === '') {
            return $default;
        }
        if (in_array($value, ['1', 't', 'T', 'TRUE', 'true', 'True'], true)) {
            return true;
        }
        if (in_array($value, ['0', 'f', 'F', 'FALSE', 'false', 'False'], true)) {
            return false;
        }
        throw new \RuntimeException($name . ' 不是合法的布尔值');
    }

    /**
     * SQL Server 另有 encrypt、trustServerCertificate 两个查询参数（同 mssql-jdbc，默认加密并校验证书）。
     *
     * @return array{scheme: string, host: string, port: int, user: string, password: string, database: string, encrypt?: bool, trustServerCertificate?: bool}
     */
    public static function parseDatabaseUrl(string $url): array
    {
        $parts = parse_url($url);
        $format = new \RuntimeException('YUDAO_DATABASE_URL 格式应为 mysql://用户:密码@主机:端口/库名、postgres://… 或 sqlserver://…[?encrypt=…&trustServerCertificate=…]');
        if ($parts === false || !isset($parts['scheme'], $parts['host'], $parts['path'])) {
            throw $format;
        }
        $scheme = match ($parts['scheme']) {
            'mysql' => DbType::MY_SQL,
            'postgres', 'postgresql' => DbType::POSTGRE_SQL,
            'sqlserver' => DbType::SQL_SERVER,
            default => throw $format,
        };
        $options = [];
        if ($scheme === DbType::SQL_SERVER) {
            parse_str($parts['query'] ?? '', $query);
            foreach (['encrypt' => 'true', 'trustServerCertificate' => 'false'] as $name => $default) {
                $options[$name] = match ($query[$name] ?? $default) {
                    'true' => true,
                    'false' => false,
                    default => throw new \RuntimeException('YUDAO_DATABASE_URL 的 ' . $name . ' 只能是 true、false'),
                };
            }
        }
        $database = ltrim($parts['path'], '/');
        if ($database === '' || str_contains($database, '/')) {
            throw $format;
        }

        return [
            'scheme' => $scheme,
            'host' => $parts['host'],
            'port' => $parts['port'] ?? match ($scheme) {
                DbType::MY_SQL => 3306,
                DbType::POSTGRE_SQL => 5432,
                DbType::SQL_SERVER => 1433,
            },
            'user' => rawurldecode($parts['user'] ?? ''),
            'password' => rawurldecode($parts['pass'] ?? ''),
            'database' => rawurldecode($database),
        ] + $options;
    }

    /**
     * @return array{host: string, port: int, user: ?string, password: ?string, database: int}
     */
    public static function parseRedisUrl(string $url): array
    {
        $parts = parse_url($url);
        if ($parts === false || ($parts['scheme'] ?? '') !== 'redis' || !isset($parts['host'])) {
            throw new \RuntimeException('YUDAO_REDIS_URL 格式应为 redis://:密码@主机:端口/库号');
        }
        $path = ltrim($parts['path'] ?? '', '/');
        if ($path !== '' && !ctype_digit($path)) {
            throw new \RuntimeException('YUDAO_REDIS_URL 的库号必须是非负整数');
        }

        return [
            'host' => $parts['host'],
            'port' => $parts['port'] ?? 6379,
            'user' => isset($parts['user']) && $parts['user'] !== '' ? rawurldecode($parts['user']) : null,
            'password' => isset($parts['pass']) ? rawurldecode($parts['pass']) : null,
            'database' => $path === '' ? 0 : (int) $path,
        ];
    }

    public function zone(): \DateTimeZone
    {
        return new \DateTimeZone($this->timeZone);
    }

    /**
     * 当前时间（显式配置的时区，毫秒精度）。
     */
    public function now(): \DateTimeImmutable
    {
        $now = new \DateTimeImmutable('now', $this->zone());

        return $now->setTime((int) $now->format('H'), (int) $now->format('i'), (int) $now->format('s'), intdiv((int) $now->format('u'), 1000) * 1000);
    }
}
