<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

use app\framework\web\Validation;
use app\system\mail\HutoolEmail;
use app\system\mail\MailAccountDO;
use app\system\mail\MailLogDO;
use app\system\mail\MailSendService;
use app\system\mail\MailTemplateService;
use PHPUnit\Framework\TestCase;

/**
 * 邮件的纯逻辑（同 Go email_test.go、service_test.go 的 TestSMTPAccountOfDefaults）：Hutool isEmail 对照、收件人列拆分、
 * 参数名解析、标题反转义、账号回退与收件人去重。
 */
final class MailRulesTest extends TestCase
{
    /**
     * 期望值来自 Hutool 5.8.48 Validator.isEmail 实跑（Go output/go/mail-email-probe，JDK 17）；样本里的 `\uXXXX` 是一个
     * UTF-16 码元（没有代理对）。
     */
    public function testIsEmailMatchesHutool(): void
    {
        $lines = file(__DIR__ . '/../../../fixtures/system/mail/hutool_is_email.tsv', FILE_IGNORE_NEW_LINES);
        self::assertIsArray($lines);
        $count = 0;
        $valid = 0;
        $wrong = [];
        foreach ($lines as $line) {
            [$want, $input] = explode("\t", $line, 2);
            $value = (string) preg_replace_callback('/\\\\u([0-9a-fA-F]{4})/', static fn(array $m): string => mb_chr((int) hexdec($m[1]), 'UTF-8'), $input);
            if ((HutoolEmail::isEmail($value) ? 'true' : 'false') !== $want) {
                $wrong[] = $input;
            }
            ++$count;
            if ($want === 'true') {
                ++$valid;
            }
        }
        self::assertSame([], array_slice($wrong, 0, 10));
        self::assertSame([5039, 279], [$count, $valid]);
    }

    public function testSplitMails(): void
    {
        self::assertSame(['a@b.c', 'x@y.z'], MailLogDO::splitMails(" a@b.c ,,\u{3000}x@y.z ,"));
        self::assertSame([], MailLogDO::splitMails(''));
        self::assertNull(MailLogDO::splitMails(null));
        // U+200C、U+180E 按 hutool CharUtil.isBlankChar 去掉；U+0085、U+200B 不算空白（Go output/go/oauth2-probe 实跑）
        self::assertSame(['a@b.c', "\u{0085}p@q.r\u{200B}"], MailLogDO::splitMails("\u{200C}\u{180E}a@b.c\u{200C},\u{0085}p@q.r\u{200B}"));
        self::assertTrue(Validation::isHutoolBlank("\u{200C}\u{180E}\u{3000}"));
        self::assertFalse(Validation::isHutoolBlank("\u{200B}"));
    }

    public function testParseTitleAndContentParams(): void
    {
        self::assertSame(['a', 'b', 'a', 'c', 'd'], MailTemplateService::parseTitleAndContentParams('{a}{b}{a}', '{c}{b}{c}{d}'));
    }

    public function testFormatMailTitle(): void
    {
        // 依次替换：&amp;lt; 先成 &lt; 再成 <；&nbsp; 为普通空格
        self::assertSame('<b> \'"', MailSendService::formatMailTitle('&amp;lt;b&gt;&nbsp;&#39;&quot;', new \stdClass()));
        $params = new \stdClass();
        $params->name = '张三';
        self::assertSame('你好 张三 <', MailSendService::formatMailTitle('你好 {name} &amp;lt;', $params));
    }

    /**
     * Hutool MailAccount#defaultIfEmpty：用户名、主机按 StrUtil.isBlank 判空后回退到发件邮箱。
     */
    public function testSmtpAccountDefaults(): void
    {
        $account = new MailAccountDO(1, 'sender@example.com', " \u{3000}", 'p', "\u{00A0}", 25, true, false, 100, null);
        $smtp = $account->smtpAccount();
        self::assertSame(['sender@example.com', 'smtp.example.com', 'p', 25, 100, true, false], [$smtp->username, $smtp->host, $smtp->password, $smtp->port, $smtp->timeoutMillis, $smtp->ssl, $smtp->startTls]);
        $account = new MailAccountDO(1, 'sender@example.com', "u\u{200B}", 'p', 'mail.example.com', 25, false, true, 0, null);
        $smtp = $account->smtpAccount();
        self::assertSame(["u\u{200B}", 'mail.example.com'], [$smtp->username, $smtp->host]);
    }

    public function testMailSetKeepsFirstValidOccurrence(): void
    {
        self::assertSame(['a@b.cn', 'to@example.com'], MailSendService::mailSet(['a@b.cn', 'bad', null, 'to@example.com', 'a@b.cn', 'a@b']));
    }
}
