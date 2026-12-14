<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 令牌与原始数据的脱敏（同 Go social/provider/sanitize.go、Rust service.rs）：凭据字段不保存、不返回，超过列宽的
 * 原始数据存 {"truncated":true}，不存截断后不合法的半个 JSON。
 */
final class SocialSanitize
{
    /** 原始数据列（raw_token_info、raw_user_info）保存的最大字符数。 */
    public const int RAW_INFO_MAX_CHARS = 1024;

    public const string TRUNCATED_JSON = '{"truncated":true}';

    /** 令牌与原始数据里不保存、不返回的凭据字段（比较时忽略大小写与下划线），与 Go、Rust 同一张表。 */
    private const array CREDENTIAL_KEYS = [
        'accesstoken', 'refreshtoken', 'idtoken', 'accesscode', 'code', 'oauthtoken',
        'oauthtokensecret', 'sessionkey', 'mackey', 'userticket', 'token', 'secret',
    ];

    public static function isCredentialKey(string $key): bool
    {
        return in_array(mb_strtolower(str_replace('_', '', $key), 'UTF-8'), self::CREDENTIAL_KEYS, true);
    }

    /**
     * 递归去掉凭据字段，返回新值，不修改入参。
     */
    public static function scrub(mixed $value): mixed
    {
        if ($value instanceof JsonObject) {
            $copy = new JsonObject();
            foreach ($value->entries as $key => $item) {
                if (!self::isCredentialKey((string) $key)) {
                    $copy->entries[$key] = self::scrub($item);
                }
            }

            return $copy;
        }
        if (is_array($value)) {
            return array_map(self::scrub(...), $value);
        }

        return $value;
    }

    /**
     * 超过列宽（RAW_INFO_MAX_CHARS 个字符）时返回 {"truncated":true}。
     */
    public static function fitColumn(string $text): string
    {
        return mb_strlen($text, 'UTF-8') > self::RAW_INFO_MAX_CHARS ? self::TRUNCATED_JSON : $text;
    }

    /**
     * 保存用的用户数据 JSON（raw_user_info）：递归去掉凭据字段，键按字节序（fastjson JSONObject 为 HashMap 顺序，同
     * Go、Rust 取排序），null 为 "null"，超过列宽存 {"truncated":true}。
     */
    public static function rawUserInfoJson(mixed $value): string
    {
        try {
            return self::fitColumn(SocialJson::encode(self::scrub($value)));
        } catch (\JsonException|\InvalidArgumentException) {
            return self::TRUNCATED_JSON;
        }
    }

    /**
     * 返回给管理端的原始数据：是合法 JSON 时去掉凭据字段，否则为 null（库里可能有 Java 写入的完整令牌）。
     */
    public static function scrubJson(string $text): ?string
    {
        try {
            return SocialJson::encode(self::scrub(SocialJson::decode($text)));
        } catch (\UnexpectedValueException|\JsonException|\InvalidArgumentException) {
            return null;
        }
    }
}
