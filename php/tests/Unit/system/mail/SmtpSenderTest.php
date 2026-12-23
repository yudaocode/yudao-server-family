<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

use app\system\mail\smtp\MailHeaders;
use app\system\mail\smtp\SmtpAccount;
use app\system\mail\smtp\SmtpConnection;
use app\system\mail\smtp\SmtpEnvelope;
use app\system\mail\smtp\SmtpFailure;
use app\system\mail\smtp\SmtpMonotonicClock;
use app\system\mail\smtp\SmtpOptions;
use app\system\mail\smtp\SmtpSender;
use app\system\mail\smtp\SmtpSendException;
use PHPUnit\Framework\TestCase;

/**
 * SMTP 投递（同 Go smtp_test.go）：每个用例另起本机的假服务端进程（tests/fixtures/system/mail/fake_smtp.php），证书为测试时
 * 生成的自签名证书（127.0.0.1 与 localhost）。Go 的取消用例没有对应：PHP 的后台发送不随停止服务取消。
 */
final class SmtpSenderTest extends TestCase
{
    private static string $dir = '';
    private static string $certFile = '';
    private static string $caFile = '';

    /** @var list<resource> */
    private array $processes = [];

    public static function setUpBeforeClass(): void
    {
        self::$dir = sys_get_temp_dir() . '/smtp-test-' . bin2hex(random_bytes(6));
        mkdir(self::$dir, 0o700);
        $config = self::$dir . '/openssl.cnf';
        file_put_contents($config, "[req]\ndistinguished_name=dn\n[dn]\n[v3]\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n"
            . "basicConstraints=critical,CA:TRUE\nkeyUsage=digitalSignature,keyCertSign\nextendedKeyUsage=serverAuth\n");
        $options = ['config' => $config, 'digest_alg' => 'sha256'];
        $key = openssl_pkey_new(['private_key_type' => OPENSSL_KEYTYPE_EC, 'curve_name' => 'prime256v1'] + $options);
        self::assertNotFalse($key);
        $csr = openssl_csr_new(['commonName' => 'fake smtp'], $key, $options);
        self::assertNotFalse($csr);
        self::assertNotTrue($csr);
        $cert = openssl_csr_sign($csr, null, $key, 1, ['x509_extensions' => 'v3'] + $options);
        self::assertNotFalse($cert);
        self::assertTrue(openssl_x509_export($cert, $certPem));
        self::assertTrue(openssl_pkey_export($key, $keyPem, null, $options));
        self::$certFile = self::$dir . '/server.pem';
        self::$caFile = self::$dir . '/ca.pem';
        file_put_contents(self::$certFile, $certPem . $keyPem);
        file_put_contents(self::$caFile, $certPem);
    }

    public static function tearDownAfterClass(): void
    {
        foreach (glob(self::$dir . '/*') ?: [] as $file) {
            unlink($file);
        }
        rmdir(self::$dir);
    }

    protected function tearDown(): void
    {
        foreach ($this->processes as $process) {
            proc_terminate($process);
            proc_close($process);
        }
        $this->processes = [];
    }

    /**
     * 起一个假服务端，返回端口与日志文件。
     *
     * @param array<string, mixed> $config
     * @return array{0: int, 1: string}
     */
    private function server(array $config = []): array
    {
        $id = bin2hex(random_bytes(6));
        $portFile = self::$dir . '/' . $id . '.port';
        $logFile = self::$dir . '/' . $id . '.log';
        $configFile = self::$dir . '/' . $id . '.json';
        file_put_contents($configFile, json_encode(['portFile' => $portFile, 'logFile' => $logFile, 'cert' => self::$certFile] + $config, JSON_THROW_ON_ERROR));
        $script = __DIR__ . '/../../../fixtures/system/mail/fake_smtp.php';
        $process = proc_open([PHP_BINARY, $script, $configFile], [0 => ['file', '/dev/null', 'r'], 1 => ['file', '/dev/null', 'w'], 2 => ['file', '/dev/null', 'w']], $pipes);
        self::assertIsResource($process);
        $this->processes[] = $process;
        for ($i = 0; $i < 200 && !is_file($portFile); ++$i) {
            usleep(20_000);
        }
        self::assertFileExists($portFile, '假服务端没有启动');

        return [(int) file_get_contents($portFile), $logFile];
    }

    /**
     * @return array{commands: list<string>, data: string, user: string, pass: string, tls: bool}
     */
    private static function log(string $logFile): array
    {
        /** @var array{commands: list<string>, data: string, user: string, pass: string, tls: bool} */
        return json_decode((string) file_get_contents($logFile), true, 512, JSON_THROW_ON_ERROR);
    }

    private static function account(int $port, int $timeout = 2000, bool $ssl = false, bool $startTls = false, string $password = 'p'): SmtpAccount
    {
        return new SmtpAccount('127.0.0.1', $port, 'u', $password, $ssl, $startTls, $timeout);
    }

    private static function envelope(string $subject = '标题 <b>&', string $fromName = '芋道 测试'): SmtpEnvelope
    {
        return new SmtpEnvelope(
            $fromName,
            'from@example.com',
            ['a@example.com', 'b@example.com'],
            ['c@example.com'],
            ['secret@example.com'],
            $subject,
            '<p>你好，' . str_repeat('内容', 50) . '</p>',
            new \DateTimeImmutable('2026-12-06 10:00:00', new \DateTimeZone('UTC')),
        );
    }

    private static function failure(\Closure $call): string
    {
        try {
            $call();
        } catch (SmtpSendException $e) {
            return $e->getMessage();
        }
        self::fail('应发送失败');
    }

    /**
     * 解析邮件头（展开折行），返回小写名称 → 值。
     *
     * @return array<string, string>
     */
    private static function headers(string $data): array
    {
        [$head] = explode("\r\n\r\n", $data, 2);
        $headers = [];
        foreach (explode("\r\n", (string) preg_replace('/\r\n[ \t]/', ' ', $head)) as $line) {
            [$name, $value] = explode(':', $line, 2);
            $headers[strtolower($name)] = ltrim($value);
        }

        return $headers;
    }

    /**
     * 服务端声明 8BITMIME、SMTPUTF8 时，MAIL FROM 同 Java（Angus Mail 默认配置）不带对应参数。
     */
    public function testMailFromHasNoExtensionParameters(): void
    {
        [$port, $logFile] = $this->server(['ehlo' => ['8BITMIME', 'SMTPUTF8']]);
        SmtpSender::send(new SmtpOptions(localName: 'test'), self::account($port), self::envelope());
        self::assertSame(['EHLO test', 'MAIL FROM:<from@example.com>'], array_slice(self::log($logFile)['commands'], 0, 2));
    }

    public function testSendPlainWithLoginAuth(): void
    {
        [$port, $logFile] = $this->server();
        $id = SmtpSender::send(new SmtpOptions(localName: 'test'), self::account($port, password: 'p@ss'), self::envelope());
        self::assertMatchesRegularExpression('/^<[0-9a-f]{32}@test>$/', $id);
        $log = self::log($logFile);
        self::assertSame(['u', 'p@ss', false], [$log['user'], $log['pass'], $log['tls']]);
        $rcpts = array_values(array_filter($log['commands'], static fn(string $c): bool => str_starts_with($c, 'RCPT TO:')));
        self::assertSame(['RCPT TO:<a@example.com>', 'RCPT TO:<b@example.com>', 'RCPT TO:<c@example.com>', 'RCPT TO:<secret@example.com>'], $rcpts);
        self::assertSame('EHLO test', $log['commands'][0]);
        self::assertContains('MAIL FROM:<from@example.com>', $log['commands']);
        self::assertSame('QUIT', $log['commands'][count($log['commands']) - 1]);
        $headers = self::headers($log['data']);
        self::assertSame('标题 <b>&', mb_decode_mimeheader($headers['subject']));
        self::assertSame('芋道 测试 <from@example.com>', mb_decode_mimeheader($headers['from']));
        self::assertSame('a@example.com, b@example.com', $headers['to']);
        self::assertSame('c@example.com', $headers['cc']);
        self::assertArrayNotHasKey('bcc', $headers);
        self::assertSame($id, $headers['message-id']);
        self::assertSame('Sun, 06 Dec 2026 10:00:00 +0000', $headers['date']);
        self::assertStringNotContainsString('secret@', $log['data']);
        self::assertSame(1, preg_match('/boundary="([^"]+)"/', $headers['content-type'], $boundary));
        $parts = explode('--' . ($boundary[1] ?? ''), $log['data']);
        [$partHead, $partBody] = explode("\r\n\r\n", $parts[1], 2);
        self::assertSame("\r\nContent-Type: text/html; charset=UTF-8\r\nContent-Transfer-Encoding: base64", $partHead);
        foreach (explode("\r\n", trim($partBody)) as $line) {
            self::assertLessThanOrEqual(76, strlen($line));
        }
        self::assertSame(self::envelope()->html, base64_decode(str_replace("\r\n", '', $partBody), true));
        self::assertSame("--\r\n", $parts[2]);
    }

    public function testAuthMechanisms(): void
    {
        $cases = [
            [['AUTH PLAIN'], 'AUTH PLAIN', ''],
            [['AUTH=LOGIN', 'AUTH CRAM-MD5 LOGIN'], 'AUTH LOGIN', ''],
            [['SIZE 100'], '', ''], // 没有 AUTH 扩展：不认证
            [['AUTH CRAM-MD5'], '', 'SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证'],
            // Angus Mail 2.0.5 实跑（Go output/go/mail-smtp-probe）：同时声明 AUTH 时 AUTH=LOGIN 让 LOGIN 优先于 PLAIN；
            // 只声明 AUTH=LOGIN 时认证失败、不投递
            [['AUTH PLAIN', 'AUTH=LOGIN'], 'AUTH LOGIN', ''],
            [['AUTH=LOGIN'], '', 'SMTP 认证失败：服务器没有声明 LOGIN 或 PLAIN 认证'],
            // 扩展名不分大小写（Angus Mail SMTPTransport 以 toUpperCase(Locale.ENGLISH) 作键，javap 核对 2.0.5）
            [['auth PLAIN'], 'AUTH PLAIN', ''],
            [['Auth=Login', 'aUtH plain'], 'AUTH LOGIN', ''],
        ];
        foreach ($cases as [$ehlo, $want, $error]) {
            [$port, $logFile] = $this->server(['ehlo' => $ehlo]);
            $got = '';
            try {
                SmtpSender::send(new SmtpOptions(), self::account($port), self::envelope());
            } catch (SmtpSendException $e) {
                $got = $e->getMessage();
            }
            $auth = '';
            $mailed = false;
            foreach (self::log($logFile)['commands'] as $command) {
                if (str_starts_with($command, 'AUTH')) {
                    $auth = implode(' ', array_slice(explode(' ', $command), 0, 2));
                }
                $mailed = $mailed || str_starts_with($command, 'MAIL');
            }
            self::assertSame([$want, $error, $error === ''], [$auth, $got, $mailed], implode('|', $ehlo));
        }
    }

    /**
     * PLAIN 收到额外的 334 时终止认证、不投递（Java PlainAuthenticator#doAuth 抛「PLAIN asked for more」）；同 Go 回 `*`
     * 取消，Java 直接断开连接，两者都不再发 MAIL。
     */
    public function testPlainChallengeAborts(): void
    {
        [$port, $logFile] = $this->server(['ehlo' => ['AUTH PLAIN'], 'plainChallenge' => true]);
        self::assertSame('SMTP 认证失败：服务器对 PLAIN 认证要求继续应答', self::failure(static fn() => SmtpSender::send(new SmtpOptions(), self::account($port), self::envelope())));
        foreach (self::log($logFile)['commands'] as $command) {
            self::assertFalse(str_starts_with($command, 'MAIL') || $command === '', $command);
        }
    }

    /**
     * QUIT 不应答时按较短的时限收尾，结果仍是成功。
     */
    public function testQuitStallStillSucceeds(): void
    {
        [$port] = $this->server(['stall' => 'QUIT']);
        $start = microtime(true);
        SmtpSender::send(new SmtpOptions(), self::account($port, 300), self::envelope());
        self::assertLessThan(1.0, microtime(true) - $start);
    }

    public function testNewMessageId(): void
    {
        foreach ([
            ['mail-host.example', '@mail-host.example>'],
            ['', '@localhost>'],
            ['bad_host', '@localhost>'],
            ['主机', '@localhost>'],
            [str_repeat('a', 220), '@' . str_repeat('a', 220) . '>'],
            [str_repeat('a', 221), '@localhost>'],
        ] as [$host, $suffix]) {
            $id = SmtpSender::newMessageId($host);
            self::assertStringStartsWith('<', $id);
            self::assertStringEndsWith($suffix, $id);
            self::assertLessThanOrEqual(SmtpSender::MESSAGE_ID_LIMIT, strlen($id));
        }
    }

    /**
     * 期望值取自 Hutool 6.0.0-M22 + Angus Mail 2.0.5 实跑的 DATA（Go output/go/mail-smtp-probe）。中文主题的编码字切分与
     * Java 不同（Java 按二分切分），只比较解码结果与行宽。
     */
    public function testHeaderFoldingMatchesJavaMail(): void
    {
        $to = array_map(static fn(int $i): string => 'receiver-number-' . $i . '@mail.example.org', range(0, 5));
        self::assertSame("receiver-number-0@mail.example.org, receiver-number-1@mail.example.org,\r\n"
            . "\treceiver-number-2@mail.example.org,\r\n\treceiver-number-3@mail.example.org,\r\n"
            . "\treceiver-number-4@mail.example.org,\r\n\treceiver-number-5@mail.example.org", MailHeaders::addressList(strlen('To: '), $to));
        self::assertSame('cc-a@example.org, cc-receiver-with-long-name@sub.example.org', MailHeaders::addressList(strlen('Cc: '), ['cc-a@example.org', 'cc-receiver-with-long-name@sub.example.org']));
        self::assertSame('=?UTF-8?B?6IqL6YGT6YCa55+l5Lit5b+D?= <sender@example.com>', MailHeaders::addressList(strlen('From: '), [MailHeaders::address('芋道通知中心', 'sender@example.com')]));
        self::assertSame(
            "A very long plain ASCII subject line that goes on and on to exceed\r\n seventy six characters for folding",
            MailHeaders::subject('A very long plain ASCII subject line that goes on and on to exceed seventy six characters for folding'),
        );
        self::assertSame('"a \"b\", c" <x@example.com>', MailHeaders::address('a "b", c', 'x@example.com'));
        $subject = '这是一封很长的中文主题，用来观察 MIME 编码后的折行方式，包含 ASCII words and 标点！还有更多的中文内容继续延长主题长度';
        $header = MailHeaders::subject($subject);
        $lines = explode("\r\n", 'Subject: ' . $header);
        foreach ($lines as $i => $line) {
            self::assertLessThanOrEqual(MailHeaders::LINE_LIMIT, strlen($line));
            if ($i > 0) {
                self::assertStringStartsWith(' ', $line);
            }
        }
        self::assertGreaterThanOrEqual(3, count($lines));
        self::assertSame($subject, mb_decode_mimeheader(str_replace("\r\n", '', $header)));
    }

    public function testStartTlsAndImplicitTls(): void
    {
        $trusted = new SmtpOptions(caFile: self::$caFile);
        [$port, $logFile] = $this->server(['ehlo' => ['STARTTLS', 'AUTH PLAIN']]);
        SmtpSender::send($trusted, self::account($port, 3000, startTls: true), self::envelope());
        $log = self::log($logFile);
        self::assertSame([true, 'u'], [$log['tls'], $log['user']]);
        // 升级后重新 EHLO
        self::assertSame(2, count(array_filter($log['commands'], static fn(string $c): bool => str_starts_with($c, 'EHLO'))));
        // 没开 starttlsEnable：服务端支持也不升级
        [$port, $logFile] = $this->server(['ehlo' => ['STARTTLS', 'AUTH PLAIN']]);
        SmtpSender::send($trusted, self::account($port, 3000), self::envelope());
        self::assertFalse(self::log($logFile)['tls']);
        [$port, $logFile] = $this->server(['implicit' => true]);
        SmtpSender::send($trusted, self::account($port, 3000, ssl: true), self::envelope());
        self::assertTrue(self::log($logFile)['tls']);
        // 不信任的证书：连接阶段失败
        [$port] = $this->server(['implicit' => true]);
        self::assertSame('SMTP 连接失败：服务器证书校验失败', self::failure(static fn() => SmtpSender::send(new SmtpOptions(), self::account($port, 3000, ssl: true), self::envelope())));
        // STARTTLS 时不信任的证书
        [$port] = $this->server(['ehlo' => ['STARTTLS', 'AUTH PLAIN']]);
        self::assertSame('SMTP STARTTLS 失败：服务器证书校验失败', self::failure(static fn() => SmtpSender::send(new SmtpOptions(), self::account($port, 3000, startTls: true), self::envelope())));
    }

    public function testLowerCaseStartTlsFollowsConfiguredTlsPath(): void
    {
        // RFC 5321 第 2.4 节：EHLO 关键字不分大小写；Angus Mail 2.0.5 SMTPTransport 以 toUpperCase(Locale.ENGLISH) 作键
        $trusted = new SmtpOptions(caFile: self::$caFile);
        [$port, $logFile] = $this->server(['ehlo' => ['starttls', 'auth PLAIN']]);
        SmtpSender::send($trusted, self::account($port, 3000, startTls: true), self::envelope());
        $log = self::log($logFile);
        self::assertTrue($log['tls'], '小写 starttls 仍升级为 TLS');
        $commands = array_map(static fn(string $c): string => explode(' ', $c, 2)[0], $log['commands']);
        self::assertSame(['EHLO', 'STARTTLS', 'EHLO', 'AUTH', 'MAIL', 'RCPT', 'RCPT', 'RCPT', 'RCPT', 'DATA', 'QUIT'], $commands);
        self::assertSame('u', $log['user']);
        self::assertNotSame('', $log['data']);
        // 账号没开 starttlsEnable：小写声明同样不升级，认证照常
        [$port, $logFile] = $this->server(['ehlo' => ['starttls', 'auth PLAIN']]);
        SmtpSender::send($trusted, self::account($port, 3000), self::envelope());
        $log = self::log($logFile);
        self::assertFalse($log['tls']);
        self::assertNotContains('STARTTLS', $log['commands']);
        self::assertSame('u', $log['user']);
    }

    public function testStartTlsHandshakeStopsAtDeadline(): void
    {
        // 服务端只完成 TCP 连接、不回 TLS 握手：握手按步骤截止与整封截止中较早的一个结束，不按连接时的超时（5 秒）
        $server = stream_socket_server('tcp://127.0.0.1:0');
        self::assertIsResource($server);
        $name = (string) stream_socket_get_name($server, false);
        $port = (int) substr($name, (int) strrpos($name, ':') + 1);
        $clock = new SmtpMonotonicClock();
        foreach (['整封截止' => [5.0, 0.4], '步骤截止' => [0.4, 600.0]] as $label => [$step, $total]) {
            $client = stream_socket_client('tcp://127.0.0.1:' . $port, $errno, $error, 5);
            self::assertIsResource($client);
            $connection = SmtpConnection::wrap($client, $clock, $step, $clock->now() + $total);
            $start = $clock->now();
            try {
                $connection->startTls();
                self::fail('握手应超时');
            } catch (SmtpFailure $e) {
                self::assertTrue($e->timeout, $label);
            } finally {
                $connection->close();
            }
            $elapsed = $clock->now() - $start;
            self::assertGreaterThanOrEqual(0.39, $elapsed, $label);
            self::assertLessThan(1.4, $elapsed, $label);
        }
        fclose($server);
    }

    public function testFailures(): void
    {
        $closed = stream_socket_server('tcp://127.0.0.1:0');
        self::assertIsResource($closed);
        $name = (string) stream_socket_get_name($closed, false);
        fclose($closed);
        $closedPort = (int) substr($name, (int) strrpos($name, ':') + 1);
        self::assertSame('SMTP 连接失败：服务器拒绝连接', self::failure(static fn() => SmtpSender::send(new SmtpOptions(), self::account($closedPort, 500), self::envelope())));
        foreach ([
            '认证被拒' => [['reject' => ['AUTH' => '535 bad credentials']], 'SMTP 认证失败：服务器永久拒绝，应答码 535'],
            '收件人被拒' => [['reject' => ['RCPT' => '550 no such user']], 'SMTP 投递失败：服务器永久拒绝，应答码 550'],
            '暂时拒绝' => [['reject' => ['MAIL' => '451 try later']], 'SMTP 投递失败：服务器暂时拒绝，应答码 451'],
            '应答无法解析' => [['reject' => ['EHLO' => 'hello', 'HELO' => 'hello']], 'SMTP 连接失败：服务器应答无法解析'],
            'DATA 超时' => [['stall' => 'DATA'], 'SMTP 投递超时（500 毫秒）'],
        ] as $name => [$config, $want]) {
            [$port] = $this->server($config);
            self::assertSame($want, self::failure(static fn() => SmtpSender::send(new SmtpOptions(), self::account($port, 500), self::envelope())), $name);
        }
    }

    public function testBuildMessageEncodesHeaders(): void
    {
        $data = SmtpSender::buildMessage(self::envelope("a\r\nBcc: evil@example.com", ''), '<id@example.com>');
        $headers = self::headers($data);
        self::assertArrayNotHasKey('bcc', $headers);
        self::assertSame('from@example.com', $headers['from']);
        self::assertStringStartsWith('=?UTF-8?B?', $headers['subject']);
        self::assertSame("a\r\nBcc: evil@example.com", base64_decode(substr($headers['subject'], 10, -2), true));
    }
}
