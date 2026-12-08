<?php

declare(strict_types=1);

namespace app\system\sms\client;

use app\system\sms\SmsConstants;

/**
 * 按渠道编码创建客户端（Java SmsClientFactoryImpl#createSmsClient），参数断言与异常文案同 Java 各构造函数。
 */
final class SmsClients
{
    public static function create(string $code, ?string $apiKey, ?string $apiSecret, ?string $signature, ?string $callbackUrl, SmsClientOptions $options): SmsClient
    {
        if (!in_array($code, SmsConstants::CHANNELS, true)) {
            // Java：Assert.notNull(channelEnum, String.format("渠道类型(%s) 为空", channelEnum))，此时 channelEnum 为 null
            throw JavaError::illegalArgument('渠道类型(null) 为空');
        }
        if ($code === SmsConstants::CHANNEL_TENCENT) {
            // 腾讯云先断言 apiSecret，再断言 apiKey
            $secret = self::assertNotEmpty($apiSecret, 'apiSecret 不能为空');
            $key = self::assertNotEmpty($apiKey, 'apiKey 不能为空');
            if (JavaLang::splitSpaceLength(JavaLang::trim($key)) !== 2) {
                throw JavaError::illegalArgument('腾讯云短信 apiKey 配置格式错误，请配置 为[secretId sdkAppId]');
            }

            return new TencentSmsClient($key, $secret, $signature, $callbackUrl, $options);
        }
        $key = self::assertNotEmpty($apiKey, 'apiKey 不能为空');
        $secret = self::assertNotEmpty($apiSecret, 'apiSecret 不能为空');

        return match ($code) {
            SmsConstants::CHANNEL_ALIYUN => new AliyunSmsClient($key, $secret, $signature, $callbackUrl, $options),
            SmsConstants::CHANNEL_HUAWEI => JavaLang::splitSpaceLength(JavaLang::trim($key)) !== 2
                ? throw JavaError::illegalArgument('华为云短信 apiKey 配置格式错误，请配置 为[accessKeyId sender]')
                : new HuaweiSmsClient($key, $secret, $signature, $callbackUrl, $options),
            SmsConstants::CHANNEL_QINIU => new QiniuSmsClient($key, $secret, $signature, $callbackUrl, $options),
            default => new DebugDingTalkSmsClient($key, $secret, $signature, $callbackUrl, $options),
        };
    }

    /**
     * Hutool Assert.notEmpty(String, message)：null 与空串都不行。
     */
    private static function assertNotEmpty(?string $value, string $message): string
    {
        if ($value === null || $value === '') {
            throw JavaError::illegalArgument($message);
        }

        return $value;
    }
}
