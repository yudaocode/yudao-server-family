<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 一条 SMTP 连接（PHP 流）：按行读写、应答解析照 Go `net/textproto` 的 ReadResponse（多行应答、期望码按位数前缀匹配），
 * 每次读写前把流的时限设为单步时限与整体截止时间中较早的一个。错误一律转成 SmtpFailure（归一化原因，不含服务端原文）。
 */
final class SmtpConnection
{
    /** 一行应答的上限，超过按应答无法解析。 */
    private const int MAX_LINE = 1 << 20;

    private string $buffer = '';

    /**
     * @param resource $stream
     */
    private function __construct(
        private $stream,
        private float $stepSeconds,
        private readonly float $deadline,
    ) {}

    /**
     * 建立 TCP 连接（连接本身限时一步）。TLS 的校验项（证书链与主机名、系统信任库或 caFile、TLS 1.2 起）放在流的上下文里，
     * 隐式 TLS 与 STARTTLS 共用。
     */
    public static function open(string $host, int $port, float $stepSeconds, float $deadline, string $caFile): self
    {
        $ssl = [
            'verify_peer' => true, 'verify_peer_name' => true, 'allow_self_signed' => false, 'peer_name' => $host,
            'SNI_enabled' => true, 'disable_compression' => true,
        ];
        if ($caFile !== '') {
            $ssl['cafile'] = $caFile;
        }
        $context = stream_context_create(['ssl' => $ssl]);
        $target = 'tcp://' . (str_contains($host, ':') ? '[' . $host . ']' : $host) . ':' . $port;
        $errno = 0;
        $error = '';
        $timeout = max(0.001, min($stepSeconds, $deadline - microtime(true)));
        $stream = @stream_socket_client($target, $errno, $error, $timeout, STREAM_CLIENT_CONNECT, $context);
        if ($stream === false) {
            throw self::connectFailure((int) $errno, (string) $error);
        }

        return new self($stream, $stepSeconds, $deadline);
    }

    private static function connectFailure(int $errno, string $error): SmtpFailure
    {
        return match (true) {
            $errno === 111 => new SmtpFailure('服务器拒绝连接'),
            $errno === 110 || str_contains($error, 'timed out') => SmtpFailure::timeout(),
            $errno === 104 => new SmtpFailure(SmtpFailure::CLOSED),
            str_contains($error, 'getaddrinfo') || str_contains($error, 'php_network_getaddresses') => new SmtpFailure('无法解析服务器地址'),
            default => new SmtpFailure('无法连接服务器'),
        };
    }

    /**
     * 后续每一步的时限（QUIT 收尾时调短）。
     */
    public function setStep(float $stepSeconds): void
    {
        $this->stepSeconds = $stepSeconds;
    }

    private function arm(): void
    {
        $limit = max(0.001, min($this->stepSeconds, $this->deadline - microtime(true)));
        $seconds = (int) floor($limit);
        stream_set_timeout($this->stream, $seconds, (int) (($limit - $seconds) * 1_000_000));
    }

    /**
     * TLS 握手（隐式 TLS 连接后、STARTTLS 应答后）。证书链或主机名校验失败、超时、其它握手失败分别归类。
     */
    public function startTls(): void
    {
        $this->arm();
        $messages = [];
        set_error_handler(static function (int $level, string $message) use (&$messages): bool {
            $messages[] = $message;

            return true;
        });
        try {
            $ok = stream_socket_enable_crypto($this->stream, true, STREAM_CRYPTO_METHOD_TLSv1_2_CLIENT | STREAM_CRYPTO_METHOD_TLSv1_3_CLIENT);
        } finally {
            restore_error_handler();
        }
        if ($ok === true) {
            return;
        }
        $text = implode("\n", $messages);
        if (stream_get_meta_data($this->stream)['timed_out']) {
            throw SmtpFailure::timeout();
        }
        if (str_contains($text, 'certificate verify failed') || str_contains($text, 'did not match expected')) {
            throw new SmtpFailure('服务器证书校验失败');
        }

        throw new SmtpFailure('TLS 握手失败');
    }

    /**
     * 发一条命令并读应答（textproto Conn#Cmd + ReadResponse）。
     *
     * @return array{0: int, 1: string}
     */
    public function cmd(int $expectCode, string $line): array
    {
        $this->write($line . "\r\n");

        return $this->readResponse($expectCode);
    }

    /**
     * textproto Reader#ReadResponse：首行的应答码不符合期望时报应答错误；多行应答里格式不对或应答码不同的行并入消息、
     * 继续读到同一应答码的最后一行。首行格式不对按应答无法解析。
     *
     * @return array{0: int, 1: string}
     */
    public function readResponse(int $expectCode): array
    {
        $this->arm();
        [$code, $continued, $message, $mismatch] = self::parseCodeLine($this->readLine(), $expectCode);
        while ($continued) {
            $line = $this->readLine();
            try {
                [$code2, $continued, $more] = self::parseCodeLine($line, 0);
            } catch (SmtpFailure) {
                $code2 = -1;
                $more = '';
            }
            if ($code2 !== $code) {
                $message .= "\n" . rtrim($line, "\r\n");
                $continued = true;

                continue;
            }
            $message .= "\n" . $more;
        }
        if ($mismatch) {
            throw SmtpFailure::reply($code);
        }

        return [$code, $message];
    }

    /**
     * @return array{0: int, 1: bool, 2: string, 3: bool}
     */
    private static function parseCodeLine(string $line, int $expectCode): array
    {
        if (strlen($line) < 4 || ($line[3] !== ' ' && $line[3] !== '-')) {
            throw new SmtpFailure(SmtpFailure::PROTOCOL);
        }
        $digits = substr($line, 0, 3);
        // strconv.Atoi：可带正负号的十进制；小于 100 时同样无法解析
        if (preg_match('/^[+-]?\d+\z/', $digits) !== 1 || (int) $digits < 100) {
            throw new SmtpFailure(SmtpFailure::PROTOCOL);
        }
        $code = (int) $digits;
        $mismatch = (1 <= $expectCode && $expectCode < 10 && intdiv($code, 100) !== $expectCode)
            || (10 <= $expectCode && $expectCode < 100 && intdiv($code, 10) !== $expectCode)
            || (100 <= $expectCode && $expectCode < 1000 && $code !== $expectCode);

        return [$code, $line[3] === '-', substr($line, 4), $mismatch];
    }

    /**
     * 读一行（去掉结尾的 CRLF 或 LF）；连接关闭时末尾不完整的一行照样返回，之后报连接被关闭。
     */
    private function readLine(): string
    {
        while (true) {
            $newline = strpos($this->buffer, "\n");
            if ($newline !== false) {
                $line = substr($this->buffer, 0, $newline);
                $this->buffer = substr($this->buffer, $newline + 1);

                return str_ends_with($line, "\r") ? substr($line, 0, -1) : $line;
            }
            if (strlen($this->buffer) > self::MAX_LINE) {
                throw new SmtpFailure(SmtpFailure::PROTOCOL);
            }
            $chunk = @fread($this->stream, 8192);
            if ($chunk === false || $chunk === '') {
                if (stream_get_meta_data($this->stream)['timed_out']) {
                    throw SmtpFailure::timeout();
                }
                if (feof($this->stream)) {
                    if ($this->buffer !== '') {
                        $line = $this->buffer;
                        $this->buffer = '';

                        return $line;
                    }

                    throw new SmtpFailure(SmtpFailure::CLOSED);
                }

                throw new SmtpFailure(SmtpFailure::NETWORK);
            }
            $this->buffer .= $chunk;
        }
    }

    /**
     * 写入全部数据；超时或写失败时报错。
     */
    public function write(string $data): void
    {
        $this->arm();
        $length = strlen($data);
        $written = 0;
        while ($written < $length) {
            $n = @fwrite($this->stream, substr($data, $written));
            if ($n === false || $n === 0) {
                if (stream_get_meta_data($this->stream)['timed_out']) {
                    throw SmtpFailure::timeout();
                }

                throw new SmtpFailure(SmtpFailure::NETWORK);
            }
            $written += $n;
        }
    }

    public function close(): void
    {
        if (is_resource($this->stream)) {
            fclose($this->stream);
        }
    }
}
