<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 按 Hutool MailUtil.send（Angus Mail SMTPTransport）的流程投递一封 HTML 邮件，命令与应答的处理照 Go `mail/smtp.go`
 * （net/smtp）：连接（隐式 TLS 时握手）→ EHLO（失败时 HELO）→ 服务端支持时 STARTTLS → 服务端声明 AUTH 或 AUTH=LOGIN 时
 * 认证（见 pickAuth）→ MAIL、RCPT（收件、抄送、密送）、DATA → QUIT（失败不影响结果）。每一步按账号的 timeout 限时，整次
 * 发送不超过 10 分钟（不小于单步时限）。用 PHP 流，不引入依赖。
 */
final class SmtpSender
{
    /** 账号 timeout 为 0 时每一步的时限（毫秒；Java 不限制）。 */
    public const int DEFAULT_STEP_MILLIS = 60_000;

    /** 一次发送的总时限（毫秒），不小于单步时限。 */
    public const int MAX_SEND_MILLIS = 600_000;

    /** 邮件已被接收后等 QUIT 应答的上限（毫秒，不超过单步时限）。 */
    public const int QUIT_MILLIS = 5_000;

    /** 邮件日志 send_message_id 列的宽度。 */
    public const int MESSAGE_ID_LIMIT = 255;

    /**
     * 投递一封邮件，返回 Message-ID；失败时抛 SmtpSendException（「SMTP 阶段 + 归一化原因」）。
     */
    public static function send(SmtpOptions $options, SmtpAccount $account, SmtpEnvelope $envelope): string
    {
        $step = $account->timeoutMillis > 0 ? $account->timeoutMillis : self::DEFAULT_STEP_MILLIS;
        $total = max(self::MAX_SEND_MILLIS, $step);
        $deadline = microtime(true) + $total / 1000;
        $stage = '连接';
        $conn = null;
        try {
            $conn = SmtpConnection::open($account->host, $account->port, $step / 1000, $deadline, $options->caFile);
            if ($account->ssl) {
                $conn->startTls();
            }
            $conn->readResponse(220);
            $localName = self::localName($options);
            $ext = self::hello($conn, $localName);
            if (!$account->ssl && $account->startTls && $ext !== null && array_key_exists('STARTTLS', $ext)) {
                $stage = 'STARTTLS ';
                $conn->cmd(220, 'STARTTLS');
                $conn->startTls();
                $ext = self::ehlo($conn, $localName);
            }
            $hasAuth = $ext !== null && array_key_exists('AUTH', $ext);
            $loginHack = $ext !== null && array_key_exists('AUTH=LOGIN', $ext);
            if ($hasAuth || $loginHack) {
                $stage = '认证';
                $mechanism = self::pickAuth($hasAuth, $ext['AUTH'] ?? '', $loginHack);
                self::authenticate($conn, $mechanism, $account->username, $account->password);
            }
            $stage = '投递';
            $messageId = self::newMessageId($localName);
            $data = self::buildMessage($envelope, $messageId);
            $mailFrom = 'MAIL FROM:<' . $envelope->from . '>';
            if ($ext !== null && array_key_exists('8BITMIME', $ext)) {
                $mailFrom .= ' BODY=8BITMIME';
            }
            if ($ext !== null && array_key_exists('SMTPUTF8', $ext)) {
                $mailFrom .= ' SMTPUTF8';
            }
            self::validateLine($envelope->from);
            $conn->cmd(250, $mailFrom);
            foreach ([$envelope->to, $envelope->cc, $envelope->bcc] as $list) {
                foreach ($list as $rcpt) {
                    self::validateLine($rcpt);
                    $conn->cmd(25, 'RCPT TO:<' . $rcpt . '>');
                }
            }
            $conn->cmd(354, 'DATA');
            $conn->write(self::dotEncode($data));
            $conn->readResponse(250);
            // 邮件已被接收：QUIT 只短暂等待，失败不影响结果
            $conn->setStep(min($step, self::QUIT_MILLIS) / 1000);
            try {
                $conn->cmd(221, 'QUIT');
            } catch (SmtpFailure) {
            }

            return $messageId;
        } catch (SmtpFailure $e) {
            if (microtime(true) >= $deadline) {
                throw new SmtpSendException('SMTP ' . $stage . '超时（整体超过 ' . $total . ' 毫秒）');
            }

            throw new SmtpSendException('SMTP ' . $stage . ($e->timeout ? '超时（' . $step . ' 毫秒）' : '失败：' . $e->reason));
        } finally {
            $conn?->close();
        }
    }

    /**
     * EHLO 用的本机名：指定的优先，其次主机名（含空白时不用），都没有时为 localhost。
     */
    public static function localName(SmtpOptions $options): string
    {
        if ($options->localName !== '') {
            return $options->localName;
        }
        $name = gethostname();
        if (is_string($name) && $name !== '' && strpbrk($name, " \r\n") === false) {
            return $name;
        }

        return 'localhost';
    }

    /**
     * net/smtp Client#hello：EHLO 失败时改用 HELO（没有扩展）。
     *
     * @return array<string, string>|null
     */
    private static function hello(SmtpConnection $conn, string $localName): ?array
    {
        self::validateLine($localName);
        try {
            return self::ehlo($conn, $localName);
        } catch (SmtpFailure) {
            $conn->cmd(250, 'HELO ' . $localName);

            return null;
        }
    }

    /**
     * EHLO 的扩展：第一行之后每行按第一个空格拆成名称与参数，名称保持服务端的大小写（net/smtp 不折叠，查找时用大写名）。
     *
     * @return array<string, string>
     */
    private static function ehlo(SmtpConnection $conn, string $localName): array
    {
        [, $message] = $conn->cmd(250, 'EHLO ' . $localName);
        $ext = [];
        $lines = explode("\n", $message);
        if (count($lines) > 1) {
            foreach (array_slice($lines, 1) as $line) {
                $parts = explode(' ', $line, 2);
                $ext[$parts[0]] = $parts[1] ?? '';
            }
        }

        return $ext;
    }

    /**
     * SMTPTransport#authenticate：按 LOGIN、PLAIN 的顺序取第一个服务端支持的机制（DIGEST-MD5、NTLM、XOAUTH2 没有实现）。
     * 服务端支持指 AUTH 扩展的参数里有它（不区分大小写）；LOGIN 另外兼容只写成 `AUTH=LOGIN` 的旧服务端，但前提是也声明了
     * AUTH 扩展，只声明 `AUTH=LOGIN` 时认证失败、不再投递（Go 实跑 output/go/mail-smtp-probe）。明文连接上同样认证。
     */
    public static function pickAuth(bool $hasAuth, string $mechanisms, bool $loginHack): string
    {
        if (!$hasAuth) {
            throw new SmtpFailure(SmtpFailure::AUTH_NO_MECHANISM);
        }
        $offered = preg_split('/\s+/', strtoupper($mechanisms), -1, PREG_SPLIT_NO_EMPTY);
        $offered = $offered === false ? [] : $offered;
        if (in_array('LOGIN', $offered, true) || $loginHack) {
            return 'LOGIN';
        }
        if (in_array('PLAIN', $offered, true)) {
            return 'PLAIN';
        }

        throw new SmtpFailure(SmtpFailure::AUTH_NO_MECHANISM);
    }

    /**
     * net/smtp Client#Auth：334 的挑战按 Base64 解码后交给机制，235 结束；其它应答、机制报错时回 `*` 取消并 QUIT。PLAIN
     * 在首个命令里带上凭据，服务端再回 334 时终止（PlainAuthenticator#doAuth 抛「PLAIN asked for more」）。
     */
    private static function authenticate(SmtpConnection $conn, string $mechanism, string $username, string $password): void
    {
        $initial = $mechanism === 'PLAIN' ? base64_encode("\0" . $username . "\0" . $password) : '';
        $step = 0;
        // 读写本身的失败（超时、断开、应答无法解析）直接返回；应答码不对、挑战无法解码、机制报错时先取消认证
        [$code, $message] = $conn->cmd(0, trim('AUTH ' . $mechanism . ' ' . $initial));
        while (true) {
            $failure = null;
            $response = '';
            if ($code === 334) {
                if (base64_decode($message, true) === false) {
                    $failure = new SmtpFailure(SmtpFailure::NETWORK);
                }
            } elseif ($code !== 235) {
                $failure = SmtpFailure::reply($code);
            }
            if ($failure === null) {
                if ($code !== 334) {
                    return;
                }
                if ($mechanism === 'PLAIN') {
                    $failure = new SmtpFailure(SmtpFailure::AUTH_PLAIN_CHALLENGE);
                } else {
                    ++$step;
                    if ($step > 2) {
                        $failure = new SmtpFailure(SmtpFailure::AUTH_LOGIN_EXTRA_REPLY);
                    } else {
                        $response = $step === 1 ? $username : $password;
                    }
                }
            }
            if ($failure !== null) {
                self::abortAuth($conn);

                throw $failure;
            }
            [$code, $message] = $conn->cmd(0, base64_encode($response));
        }
    }

    /**
     * 取消认证并结束会话（net/smtp：cmd(501, "*") 后 Quit），失败不影响报告的原因。
     */
    private static function abortAuth(SmtpConnection $conn): void
    {
        try {
            $conn->cmd(501, '*');
        } catch (SmtpFailure) {
        }
        try {
            $conn->cmd(221, 'QUIT');
        } catch (SmtpFailure) {
        }
    }

    /**
     * net/smtp validateLine：命令参数不能含 CR、LF。
     */
    private static function validateLine(string $line): void
    {
        if (strpbrk($line, "\r\n") !== false) {
            throw new SmtpFailure(SmtpFailure::NETWORK);
        }
    }

    /**
     * textproto DotWriter：单独的 LF 改成 CRLF，行首的 `.` 加倍，末尾补齐 CRLF 后以 `.` 行结束。
     */
    private static function dotEncode(string $data): string
    {
        $data = (string) preg_replace('/(?<!\r)\n/', "\r\n", $data);
        $data = (string) preg_replace('/^\./m', '..', $data);
        if ($data !== '' && !str_ends_with($data, "\r\n")) {
            $data .= "\r\n";
        }

        return $data . ".\r\n";
    }

    /**
     * `<随机串@本机名>`：与 JavaMail 一样取本机名（EHLO 用的同一个，Java 为 `<哈希.序号.毫秒@本机名>`）。本机名含字母、
     * 数字、`-`、`.` 以外的字符或总长超过 send_message_id 列宽时用 localhost，避免服务端已接收而写库失败。
     */
    public static function newMessageId(string $host): string
    {
        $id = bin2hex(random_bytes(16));
        if (preg_match('/^[A-Za-z0-9.-]+\z/', $host) !== 1 || strlen('<' . $id . '@' . $host . '>') > self::MESSAGE_ID_LIMIT) {
            $host = 'localhost';
        }

        return '<' . $id . '@' . $host . '>';
    }

    /**
     * 组装 MIME：multipart/mixed 里一段 UTF-8 的 text/html（Base64），对应 Hutool Mail 的 HTML 正文；主题与发件人名称按
     * RFC 2047 编码，From、To、Cc、Subject 按 JavaMail 的规则折行（MailHeaders），密送不写进邮件头。
     */
    public static function buildMessage(SmtpEnvelope $envelope, string $messageId): string
    {
        $boundary = '----=_Part_' . bin2hex(random_bytes(12));
        $out = '';
        $header = static function (string $name, string $value) use (&$out): void {
            $out .= $name . ': ' . $value . "\r\n";
        };
        $header('Date', $envelope->date->format('D, d M Y H:i:s O'));
        $header('From', MailHeaders::addressList(strlen('From: '), [MailHeaders::address($envelope->fromName, $envelope->from)]));
        if ($envelope->to !== []) {
            $header('To', MailHeaders::addressList(strlen('To: '), $envelope->to));
        }
        if ($envelope->cc !== []) {
            $header('Cc', MailHeaders::addressList(strlen('Cc: '), $envelope->cc));
        }
        $header('Message-ID', $messageId);
        $header('Subject', MailHeaders::subject($envelope->subject));
        $header('MIME-Version', '1.0');
        $header('Content-Type', "multipart/mixed; \r\n\tboundary=\"" . $boundary . '"'); // 与 Java 一样把 boundary 折到下一行
        $out .= "\r\n--" . $boundary . "\r\n";
        $header('Content-Type', 'text/html; charset=UTF-8');
        $header('Content-Transfer-Encoding', 'base64');
        $out .= "\r\n";
        $encoded = base64_encode($envelope->html);
        if ($encoded !== '') {
            $out .= implode("\r\n", str_split($encoded, 76)) . "\r\n";
        }

        return $out . '--' . $boundary . "--\r\n";
    }
}
