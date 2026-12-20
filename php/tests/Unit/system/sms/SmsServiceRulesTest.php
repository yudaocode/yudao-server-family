<?php

declare(strict_types=1);

namespace tests\Unit\system\sms;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\web\AfterResponse;
use app\system\sms\client\ChannelException;
use app\system\sms\client\JavaError;
use app\system\sms\SmsLogDO;
use app\system\sms\SmsSendService;
use app\system\sms\SmsTemplateDO;
use PHPUnit\Framework\TestCase;
use Psr\Log\AbstractLogger;
use think\App;
use think\event\HttpEnd;

/**
 * 短信服务里不依赖数据库的规则：模板参数组装、日志里验证码的脱敏、验证码范围配置、后台发送的异常文案与响应后任务。
 */
final class SmsServiceRulesTest extends TestCase
{
    public function testBuildTemplateParamsKeepsTemplateOrder(): void
    {
        $params = (object) ['b' => 2, 'a' => 'x', 'extra' => true];
        self::assertSame([['a', 'x'], ['b', 2]], SmsSendService::buildTemplateParams(self::template('["a","b"]'), $params));
        self::assertSame([], SmsSendService::buildTemplateParams(self::template('[]'), null));
    }

    public function testBuildTemplateParamsMissingKey(): void
    {
        foreach ([(object) ['a' => 1], (object) ['a' => 1, 'b' => null]] as $params) {
            try {
                SmsSendService::buildTemplateParams(self::template('["a","b"]'), $params);
                self::fail('缺参数应报 1_002_013_001');
            } catch (ServiceException $e) {
                self::assertSame(1_002_013_001, $e->errorCode);
                self::assertSame('模板参数(b)缺失', $e->errorMsg);
            }
        }
    }

    public function testBuildTemplateParamsSystemErrors(): void
    {
        foreach ([['["a"]', null], [null, (object) []]] as [$keys, $params]) {
            try {
                SmsSendService::buildTemplateParams(self::template($keys), $params);
                self::fail('应按系统异常');
            } catch (ServiceException $e) {
                self::fail('应按系统异常，得到业务异常 ' . $e->errorMsg);
            } catch (\RuntimeException) {
                self::addToAssertionCount(1);
            }
        }
    }

    public function testMaskStoredCodeOnlyForSceneTemplates(): void
    {
        $params = (object) ['code' => 1234, 'name' => 'n'];
        [$masked, $content] = SmsLogDO::maskStoredCode('admin-sms-login', $params, '验证码 1234，有效期 1234 秒');
        self::assertSame('******', $masked?->code);
        self::assertSame('n', $masked->name);
        self::assertSame('验证码 ******，有效期 ****** 秒', $content);
        self::assertSame(1234, $params->code, '不改调用方的参数对象');

        [$same, $text] = SmsLogDO::maskStoredCode('e2e_custom', $params, '验证码 1234');
        self::assertSame($params, $same);
        self::assertSame('验证码 1234', $text);

        [$already, $text] = SmsLogDO::maskStoredCode('user-sms-login', (object) ['code' => '******'], '验证码 ******');
        self::assertSame('******', $already?->code);
        self::assertSame('验证码 ******', $text);

        self::assertSame([null, 'x'], SmsLogDO::maskStoredCode('admin-sms-login', null, 'x'));
    }

    public function testSmsCodeRange(): void
    {
        self::assertSame([100000, 999999], YudaoConfig::parseSmsCodeRange('', ''));
        self::assertSame([0, 9], YudaoConfig::parseSmsCodeRange('0', '9'));
        self::assertSame([1111, 999999], YudaoConfig::parseSmsCodeRange('+1111', ''));
        $config = YudaoConfig::fromEnv([
            'YUDAO_DATABASE_URL' => 'mysql://root:p@db:3306/x',
            'YUDAO_REDIS_URL' => 'redis://cache:6379/0',
            'YUDAO_SMS_CODE_BEGIN' => '9999',
            'YUDAO_SMS_CODE_END' => '9999',
        ]);
        self::assertSame([9999, 9999], [$config->smsCodeBegin, $config->smsCodeEnd]);

        foreach ([['-1', ''], ['1.5', ''], ['', 'abc'], ['10', '9'], ['', '1000000']] as [$begin, $end]) {
            try {
                YudaoConfig::parseSmsCodeRange($begin, $end);
                self::fail('应拒绝 ' . $begin . ' ~ ' . $end);
            } catch (\RuntimeException $e) {
                self::assertStringContainsString('YUDAO_SMS_CODE_', $e->getMessage());
            }
        }
    }

    public function testRootCauseMessageHidesUnknownExceptionText(): void
    {
        self::assertSame('签名错误', SmsSendService::rootCauseMessage(new ChannelException('签名错误')));
        self::assertSame(\RuntimeException::class, SmsSendService::rootCauseMessage(new \RuntimeException('https://secret.example/?k=v')));
        self::assertSame('IllegalArgumentException: x', SmsSendService::rootCauseMessage(JavaError::illegalArgument('x')));
    }

    public function testAfterResponseRunsOnHttpEndAndIsolatesFailures(): void
    {
        $logger = new class extends AbstractLogger {
            /** @var list<array{0: string, 1: array<mixed>}> */
            public array $records = [];

            public function log($level, \Stringable|string $message, array $context = []): void
            {
                $this->records[] = [(string) $message, $context];
            }
        };
        $app = new App();
        $after = new AfterResponse($app, $logger);
        $ran = [];
        $after->defer('first', static function () use (&$ran): void {
            $ran[] = 'first';

            throw new \RuntimeException('含参数的消息');
        });
        $after->defer('second', static function () use (&$ran, $after): void {
            $ran[] = 'second';
            $after->defer('nested', static function () use (&$ran): void {
                $ran[] = 'nested';
            });
        });
        self::assertSame(2, $after->pending());
        self::assertSame([], $ran);

        $app->event->trigger(HttpEnd::class);
        self::assertSame(['first', 'second', 'nested'], $ran);
        self::assertSame(0, $after->pending());
        self::assertSame([['[afterResponse][后台任务异常]', ['task' => 'first', 'exception' => \RuntimeException::class]]], $logger->records);
    }

    private static function template(?string $params): SmsTemplateDO
    {
        return new SmsTemplateDO(1, 1, 0, 'tpl', '模板', '内容', $params, null, 'api', 1, 'DEBUG_DING_TALK', null);
    }
}
