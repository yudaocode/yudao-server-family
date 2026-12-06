<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * 一条路由在访问日志里的元数据：控制器类上的 @Tag(name)、方法上的 @Operation(summary) 与 @ApiAccessLog
 * （ApiAccessLogFilter#buildApiAccessLog）。
 */
final readonly class ApiRoute
{
    /** OperateTypeEnum。 */
    public const int OPERATE_OTHER = 0;
    public const int OPERATE_GET = 1;
    public const int OPERATE_CREATE = 2;
    public const int OPERATE_UPDATE = 3;
    public const int OPERATE_DELETE = 4;

    /**
     * @param int $operateType @ApiAccessLog(operateType) 的第一个值；-1 表示按 HTTP 方法推断
     * @param list<string> $sanitizeKeys @ApiAccessLog(sanitizeKeys) 加有意多删的键
     */
    public function __construct(
        public string $module,
        public string $name,
        public int $operateType = -1,
        public bool $disabled = false,
        public bool $requestDisabled = false,
        public array $sanitizeKeys = [],
    ) {}

    /**
     * 按 Java 路由表查元数据（HEAD 由 GET 映射处理，按 GET 查），合入有意多删的键。
     */
    public static function lookup(string $method, string $path): ?self
    {
        $key = ($method === 'HEAD' ? 'GET' : $method) . ' ' . $path;
        $route = JavaApiRoutes::ROUTES[$key] ?? null;
        if ($route === null) {
            $key = self::patternKey($key);
            $route = $key === null ? null : JavaApiRoutes::ROUTES[$key];
        }
        if ($route === null) {
            return null;
        }
        [$module, $name, $operateType, $disabled, $requestDisabled, $keys] = $route;

        return new self($module, $name, $operateType, $disabled, $requestDisabled, [...$keys, ...(SanitizeKeys::FAMILY[$key] ?? [])]);
    }

    /**
     * 字面路径查不到时，按带变量的 Spring 路径模式（目前只有文件下载 `/{configId}/get/**`）匹配：`{名}` 是一个非空路径段，
     * 结尾的 `/**` 是 `/` 加任意剩余部分（与 RouteTable 的匹配一致）。
     */
    private static function patternKey(string $key): ?string
    {
        foreach (array_keys(JavaApiRoutes::ROUTES) as $candidate) {
            if (!str_contains($candidate, '{') && !str_contains($candidate, '*')) {
                continue;
            }
            $wildcard = str_ends_with($candidate, '/**');
            $fixed = $wildcard ? substr($candidate, 0, -3) : $candidate;
            $parts = preg_split('/(\{\w+\})/', $fixed, -1, PREG_SPLIT_DELIM_CAPTURE) ?: [];
            $regex = implode('', array_map(
                static fn(string $part): string => str_starts_with($part, '{') ? '[^\/]+' : preg_quote($part, '#'),
                $parts,
            ));
            if (preg_match('#\A' . $regex . ($wildcard ? '\/.*' : '') . '\z#s', $key) === 1) {
                return $candidate;
            }
        }

        return null;
    }

    /**
     * ApiAccessLogFilter#parseOperateLogType：注解指定时取注解，否则 GET 查询、POST 新增、PUT 修改、DELETE 删除，
     * 其它方法（含 HEAD）为 OTHER。
     */
    public function operateTypeOf(string $method): int
    {
        if ($this->operateType >= 0) {
            return $this->operateType;
        }

        return match ($method) {
            'GET' => self::OPERATE_GET,
            'POST' => self::OPERATE_CREATE,
            'PUT' => self::OPERATE_UPDATE,
            'DELETE' => self::OPERATE_DELETE,
            default => self::OPERATE_OTHER,
        };
    }
}
