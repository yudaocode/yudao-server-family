<?php

declare(strict_types=1);

namespace app\infra\datasource;

use app\framework\web\binding\Params;

/**
 * 解密后的数据源配置（Java DataSourceConfigDO，@TenantIgnore，表没有 tenant_id）。编号 0 是本服务连接的主库，不落库，
 * 没有密码与创建时间。
 */
final readonly class DataSourceConfigDO
{
    public const int ID_MASTER = 0;

    /** 主库展示时保留的连接参数（同 Go：不含证书、密钥路径等），其余参数与密码不展示。 */
    private const array MASTER_PARAMS = ['ssl-mode', 'sslmode', 'charset', 'collation', 'timezone', 'application_name'];

    public function __construct(
        public int $id,
        public string $name,
        public string $url,
        public string $username,
        public ?string $password,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * 本服务的 `mysql://用户:密码@主机[:端口]/库名?参数` 转成 `jdbc:mysql://主机[:端口]/库名[?白名单参数]` 与用户名，
     * `postgres://`（`postgresql://`）转成 `jdbc:postgresql://…`（同 Go `masterConfig`；Java 展示 spring.datasource.dynamic
     * 主库的原始 JDBC 地址与用户名），`sqlserver://` 转成 `jdbc:sqlserver://主机[:端口];databaseName=库名[;encrypt=…]
     * [;trustServerCertificate=…]`。其它协议或解析失败时为 null（列表不含主库）。主库名取
     * spring.datasource.dynamic.primary 的默认值 master。
     */
    public static function master(string $databaseUrl): ?self
    {
        $parts = parse_url($databaseUrl);
        $kind = match ($parts === false ? '' : ($parts['scheme'] ?? '')) {
            'mysql' => 'mysql',
            'postgres', 'postgresql' => 'postgresql',
            'sqlserver' => 'sqlserver',
            default => null,
        };
        if ($parts === false || $kind === null || ($parts['host'] ?? '') === '') {
            return null;
        }
        $host = str_contains($parts['host'], ':') && !str_starts_with($parts['host'], '[') ? '[' . $parts['host'] . ']' : $parts['host'];
        $jdbc = 'jdbc:' . $kind . '://' . $host . (isset($parts['port']) ? ':' . $parts['port'] : '');
        $query = Params::parse($parts['query'] ?? '');
        if ($kind === 'sqlserver') {
            $jdbc .= ';databaseName=' . rawurldecode(ltrim($parts['path'] ?? '', '/'));
            foreach (['encrypt', 'trustServerCertificate'] as $key) {
                $value = $query->first($key);
                $jdbc .= $value === null ? '' : ';' . $key . '=' . $value;
            }

            return new self(self::ID_MASTER, 'master', $jdbc, rawurldecode($parts['user'] ?? ''), null, null);
        }
        $jdbc .= $parts['path'] ?? '';
        $kept = [];
        foreach (self::MASTER_PARAMS as $key) {
            foreach ($query->all($key) as $value) {
                $kept[] = $key . '=' . str_replace('%7E', '~', urlencode($value));
            }
        }
        if ($kept !== []) {
            $jdbc .= '?' . implode('&', $kept);
        }

        return new self(self::ID_MASTER, 'master', $jdbc, rawurldecode($parts['user'] ?? ''), null, null);
    }

    /**
     * DataSourceConfigRespVO（不含密码）。
     *
     * @return array{id: int, name: string, url: string, username: string, createTime: ?\DateTimeImmutable}
     */
    public function toRespVO(): array
    {
        return [
            'id' => $this->id,
            'name' => $this->name,
            'url' => $this->url,
            'username' => $this->username,
            'createTime' => $this->createTime,
        ];
    }
}
