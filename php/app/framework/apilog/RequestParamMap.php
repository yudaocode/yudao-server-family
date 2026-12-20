<?php

declare(strict_types=1);

namespace app\framework\apilog;

/**
 * hutool JakartaServletUtil#getParamMap 得到的 HashMap<String, String>：多值用逗号连接，遍历顺序按 Java HashMap
 * （String#hashCode 扰动后的桶序，同桶按插入顺序；同桶超过 8 个转红黑树的情况不模拟，同 Go）。
 */
final readonly class RequestParamMap
{
    /**
     * @param list<string> $names 按 HashMap 遍历顺序
     * @param array<string, string> $values
     */
    private function __construct(
        private array $names,
        private array $values,
    ) {}

    /**
     * @param array<string, list<string>> $params 参数名按在 Servlet 参数表里首次出现的顺序（查询串在前）
     */
    public static function of(array $params): self
    {
        $names = [];
        $values = [];
        foreach ($params as $name => $items) {
            $name = StringUtils::scrub((string) $name);
            if (!isset($values[$name])) {
                $names[] = $name;
            }
            $values[$name] = implode(',', array_map(StringUtils::scrub(...), $items));
        }

        return new self(self::hashMapOrder($names), $values);
    }

    /**
     * 参数表为空（删除敏感键之前判断，与 CollUtil.isEmpty 一致）。
     */
    public function isEmpty(): bool
    {
        return $this->names === [];
    }

    /**
     * 删除默认与 extra 里的敏感键后的 JSON 对象（Jackson 输出）。
     *
     * @param list<string> $extraKeys
     */
    public function toJson(array $extraKeys): string
    {
        $parts = [];
        foreach ($this->names as $name) {
            if (!SanitizeKeys::isSanitizeKey($name, $extraKeys)) {
                $parts[] = StringUtils::quote($name) . ':' . StringUtils::quote($this->values[$name]);
            }
        }

        return '{' . implode(',', $parts) . '}';
    }

    /**
     * 访问日志的 request_params（ApiAccessLogFilter#buildApiAccessLog）：query、body 都是 JSON 字符串或 null。
     *
     * @param list<string> $extraKeys
     */
    public function accessRequestParams(string $body, array $extraKeys): string
    {
        $query = $this->isEmpty() ? 'null' : StringUtils::quote($this->toJson($extraKeys));

        return '{"query":' . $query . ',"body":' . self::bodyJson($body, $extraKeys) . '}';
    }

    /**
     * 错误日志的 request_params（GlobalExceptionHandler#buildExceptionLog）：query 是 JSON 对象（没有参数时为 {}）。
     *
     * @param list<string> $extraKeys
     */
    public function errorRequestParams(string $body, array $extraKeys): string
    {
        return '{"query":' . $this->toJson($extraKeys) . ',"body":' . self::bodyJson($body, $extraKeys) . '}';
    }

    /**
     * @param list<string> $extraKeys
     */
    private static function bodyJson(string $body, array $extraKeys): string
    {
        $sanitized = JacksonSanitizer::sanitize($body, $extraKeys);

        return $sanitized === null ? 'null' : StringUtils::quote($sanitized);
    }

    /**
     * Java HashMap 的遍历顺序：容量从 16 起按负载因子 0.75 翻倍，桶号是 hashCode 扰动（h ^ h >>> 16）后取低位。
     *
     * @param list<string> $names
     * @return list<string>
     */
    private static function hashMapOrder(array $names): array
    {
        $capacity = 16;
        while (count($names) > intdiv($capacity * 3, 4)) {
            $capacity *= 2;
        }
        $mask = $capacity - 1;
        $entries = [];
        foreach ($names as $index => $name) {
            $hash = StringUtils::hashCode($name);
            $entries[] = [($hash ^ ($hash >> 16)) & $mask, $index, $name];
        }
        usort($entries, static fn(array $a, array $b): int => [$a[0], $a[1]] <=> [$b[0], $b[1]]);

        return array_column($entries, 2);
    }
}
