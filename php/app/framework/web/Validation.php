<?php

declare(strict_types=1);

namespace app\framework\web;

use app\framework\exception\ServiceException;
use think\Validate;

/**
 * 用 ThinkValidate 执行 Java Bean Validation 约束：每条约束是返回 true 或错误文案的闭包，文案取自 Java VO 的注解。
 *
 * 失败时 msg 是「请求参数不正确:」加首个违规的文案：按字段声明顺序、字段内按约束声明顺序取第一个（Java 不保证这个
 * 顺序，记在「与 Java 的差异」，共用 E2E 只断言单字段失败）。闭包在空值时也会执行，null 是否合法由各约束自己决定
 * （与 Hibernate Validator 一样，除 NotNull、NotEmpty、NotBlank 外 null 都合法）。
 */
final class Validation
{
    /**
     * @param array<string, mixed> $data
     * @param array<string, list<\Closure>> $rules 字段名 → 约束
     */
    public static function check(array $data, array $rules): void
    {
        $validate = new Validate();
        $validate->rule($rules);
        if (!$validate->check($data)) {
            $error = $validate->getError();
            if (is_array($error)) {
                $error = (string) reset($error);
            }

            throw ServiceException::invalidParam((string) $error);
        }
    }

    /** @NotNull */
    public static function notNull(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => $value !== null ? true : $message;
    }

    /** @NotEmpty（字符串）：null 与空串违规。 */
    public static function notEmpty(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value !== null && $value !== '') ? true : $message;
    }

    /** @NotBlank：null 与只有空白（Java Character#isWhitespace）违规。 */
    public static function notBlank(string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value !== null
            && preg_match('/^[\s\x{1C}-\x{1F}]*$/u', (string) $value) !== 1) ? true : $message;
    }

    /** @Length / @Size（字符串）：按 Java String#length 的 UTF-16 码元计数，null 合法。 */
    public static function length(int $min, int $max, string $message): \Closure
    {
        return static function (mixed $value) use ($min, $max, $message): bool|string {
            if ($value === null) {
                return true;
            }
            $length = self::utf16Length((string) $value);

            return ($length >= $min && $length <= $max) ? true : $message;
        };
    }

    /** @Pattern：整串匹配（Matcher#matches），null 合法。正则用 `\z` 结尾，PHP 的 `$` 会放过结尾的换行。 */
    public static function pattern(string $regex, string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value === null
            || preg_match($regex, (string) $value) === 1) ? true : $message;
    }

    /**
     * @InEnum：取值必须在列表里，null 合法。
     *
     * @param list<int|string> $values
     */
    public static function in(array $values, string $message): \Closure
    {
        return static fn(mixed $value): bool|string => ($value === null || in_array($value, $values, true)) ? true : $message;
    }

    /**
     * @AssertTrue：按整个请求对象判断。
     *
     * @param \Closure(array<string, mixed>): bool $predicate
     */
    public static function assertTrue(\Closure $predicate, string $message): \Closure
    {
        return static fn(mixed $value, array $data): bool|string => $predicate($data) ? true : $message;
    }

    public static function utf16Length(string $value): int
    {
        $length = 0;
        foreach (mb_str_split($value, 1, 'UTF-8') as $char) {
            $length += mb_ord($char, 'UTF-8') > 0xFFFF ? 2 : 1;
        }

        return $length;
    }
}
