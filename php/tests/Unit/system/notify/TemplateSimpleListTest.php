<?php

declare(strict_types=1);

namespace tests\Unit\system\notify;

use app\system\mail\MailTemplateDO;
use app\system\notify\NotifyTemplateDO;
use app\system\sms\SmsTemplateDO;
use PHPUnit\Framework\TestCase;

final class TemplateSimpleListTest extends TestCase
{
    /**
     * 精简列表不输出 params，但 Java 查出整行时 JacksonTypeHandler 会解析这一列，坏数据报错。
     */
    public function testInvalidParamsColumnFails(): void
    {
        $row = [
            'id' => 1, 'type' => 1, 'status' => 0, 'code' => 'c', 'name' => 'n', 'content' => '', 'remark' => null, 'create_time' => null,
            'nickname' => '', 'title' => '', 'account_id' => 1, 'api_template_id' => '', 'channel_id' => 1, 'channel_code' => '',
        ];
        $zone = new \DateTimeZone('Asia/Shanghai');
        foreach ([NotifyTemplateDO::class, SmsTemplateDO::class, MailTemplateDO::class] as $class) {
            foreach (['["a",1,null]', 'null', '', null] as $params) {
                self::assertSame(['id' => 1, 'name' => 'n', 'code' => 'c'], $class::fromRow(['params' => $params] + $row, $zone)->toSimpleRespVO());
            }
            foreach (['[{}]', '{bad'] as $params) {
                try {
                    $class::fromRow(['params' => $params] + $row, $zone)->toSimpleRespVO();
                } catch (\UnexpectedValueException|\JsonException) {
                    continue;
                }
                self::fail("{$class} 接受了 {$params}");
            }
        }
    }
}
