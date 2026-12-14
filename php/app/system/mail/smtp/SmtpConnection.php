<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 一条 SMTP 连接（PHP 流）：按行读写、应答解析照 Go `net/textproto` 的 ReadResponse（多行应答、期望码按位数前缀匹配）。
 *
 * 时限照 Go `mail/smtp.go`：整封截止（deadline）与当前步骤截止（beginStep 起算）都是同一单调时钟上的绝对时刻，每一次
 * fread、fwrite 之前都按两者中较早的一个重新计算剩余时间并设给流；剩余不足时不再发起 I/O、直接按超时结束。TLS 握手
 * 在非阻塞模式下逐轮推进、每轮按同一截止等待（阻塞握手只认建连时的超时，见 startTls）。多行应答、分块读取、部分写入
 * 与握手的循环因此不会超过截止。错误一律转成 SmtpFailure（归一化原因，不含服务端原文）。
 */
final class SmtpConnection
{
    /** 一行应答的上限，超过按应答无法解析。 */
    private const int MAX_LINE = 1 << 20;

    /** 一条应答（含多行应答的全部续行）最多的行数与累计字节（含各行的换行），超出按应答无法解析，不再读后续的行。 */
    private const int MAX_REPLY_LINES = 1000;
    private const int MAX_REPLY_BYTES = 1 << 20;

    /** 剩余时间不足 1 微秒（stream_set_timeout 的精度）按已到截止。 */
    private const float MIN_WAIT = 0.000_001;

    private string $buffer = '';

    /** 当前步骤的截止（时钟上的绝对时刻）。 */
    private float $stepEnd;

    /**
     * @param resource $stream
     */
    private function __construct(
        private $stream,
        private readonly SmtpClock $clock,
        private readonly float $stepSeconds,
        private readonly float $deadline,
    ) {
        $this->stepEnd = $clock->now() + $stepSeconds;
    }

    /**
     * 建立 TCP 连接（限时为单步时限与整封剩余时间中较小的一个；整封已到截止时不连接）。连接后开始第一步（隐式 TLS
     * 握手与问候语）。TLS 的校验项（证书链与主机名、系统信任库或 caFile、TLS 1.2 起）放在流的上下文里，隐式 TLS 与
     * STARTTLS 共用。
     */
    public static function open(string $host, int $port, float $stepSeconds, float $deadline, string $caFile, SmtpClock $clock): self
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
        $timeout = min($stepSeconds, $deadline - $clock->now());
        if ($timeout < self::MIN_WAIT) {
            throw SmtpFailure::timeout();
        }
        $stream = @stream_socket_client($target, $errno, $error, $timeout, STREAM_CLIENT_CONNECT, $context);
        if ($stream === false) {
            throw self::connectFailure((int) $errno, (string) $error);
        }

        return new self($stream, $clock, $stepSeconds, $deadline);
    }

    /**
     * 包装已建立的流并开始第一步（open 内部与单元测试的受控流使用）。
     *
     * @param resource $stream
     */
    public static function wrap($stream, SmtpClock $clock, float $stepSeconds, float $deadline): self
    {
        return new self($stream, $clock, $stepSeconds, $deadline);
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
     * 开始下一步（同 Go 每条命令前的 SetDeadline）：步骤截止为此刻加步骤时限（默认账号的单步时限，QUIT 收尾时传较短的
     * 时限）；仍受整封截止约束。
     */
    public function beginStep(?float $stepSeconds = null): void
    {
        $this->stepEnd = $this->clock->now() + ($stepSeconds ?? $this->stepSeconds);
    }

    /**
     * 一次 I/O 之前：按步骤截止与整封截止中较早的一个计算剩余时间设给流，返回这个截止；已到截止时不发起 I/O、按超时结束。
     */
    private function arm(): float
    {
        $end = min($this->stepEnd, $this->deadline);
        $limit = $end - $this->clock->now();
        if ($limit < self::MIN_WAIT) {
            throw SmtpFailure::timeout();
        }
        $seconds = (int) floor($limit);
        stream_set_timeout($this->stream, $seconds, (int) (($limit - $seconds) * 1_000_000));

        return $end;
    }

    /**
     * I/O 没有进展时是否因到时：流报告超时，或时钟已过本次截止。
     */
    private function timedOut(float $end): bool
    {
        return stream_get_meta_data($this->stream)['timed_out'] || $this->clock->now() >= $end;
    }

    /**
     * TLS 握手（隐式 TLS 连接后、STARTTLS 应答后）。证书链或主机名校验失败、超时、其它握手失败分别归类。
     *
     * 握手前本连接不能有已收到而未处理的明文：STARTTLS 的 220 之后服务端不应再发数据，留到握手之后会被当成加密通道里的
     * 应答（明文注入，CVE-2011-0411 一类）。readLine 每次 fread 最多取 8192 字节，220 之后同一批到达的字节会留在本对象的
     * 缓冲里；流自身的读缓冲另看 unread_bytes。两处有剩余时按应答无法解析终止（net/smtp 换用新的读取器、丢弃旧缓冲）。
     */
    public function startTls(): void
    {
        if ($this->buffer !== '' || stream_get_meta_data($this->stream)['unread_bytes'] > 0) {
            throw new SmtpFailure(SmtpFailure::PROTOCOL);
        }
        $end = $this->arm();
        $messages = [];
        set_error_handler(static function (int $level, string $message) use (&$messages): bool {
            $messages[] = $message;

            return true;
        });
        // 阻塞流上的握手不看 stream_set_timeout：ext/openssl 对客户端只按建连时传给 stream_socket_client 的超时等待
        // （实测截止剩 0.4 秒时等满建连的 5 秒）。改成非阻塞逐轮推进，每轮最多等到本次截止，到时按超时结束
        stream_set_blocking($this->stream, false);
        try {
            while (true) {
                $ok = stream_socket_enable_crypto($this->stream, true, STREAM_CRYPTO_METHOD_TLSv1_2_CLIENT | STREAM_CRYPTO_METHOD_TLSv1_3_CLIENT);
                if ($ok !== 0) {
                    break;
                }
                $left = $end - $this->clock->now();
                if ($left < self::MIN_WAIT) {
                    break;
                }
                // 只等可读：握手的写入几乎总能立刻进入发送缓冲；万一要等可写，最多 0.1 秒后再推进一轮
                $wait = min($left, 0.1);
                $read = [$this->stream];
                $write = null;
                $except = null;
                $seconds = (int) floor($wait);
                if (@stream_select($read, $write, $except, $seconds, (int) (($wait - $seconds) * 1_000_000)) === false) {
                    $ok = false;
                    break;
                }
            }
        } finally {
            restore_error_handler();
            if (is_resource($this->stream)) {
                stream_set_blocking($this->stream, true);
            }
        }
        if ($ok === true) {
            return;
        }
        $text = implode("\n", $messages);
        if ($ok === 0 || $this->timedOut($end)) {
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
        $first = $this->readLine();
        $lines = 1;
        $bytes = strlen($first) + 1;
        [$code, $continued, $message, $mismatch] = self::parseCodeLine($first, $expectCode);
        while ($continued) {
            $line = $this->readLine();
            $lines++;
            $bytes += strlen($line) + 1;
            if ($lines > self::MAX_REPLY_LINES || $bytes > self::MAX_REPLY_BYTES) {
                throw new SmtpFailure(SmtpFailure::PROTOCOL);
            }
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
     * 读一行（去掉结尾的 CRLF 或 LF）；连接关闭时末尾不完整的一行照样返回，之后报连接被关闭。每次 fread 前重新按剩余
     * 时间设流的时限。
     */
    private function readLine(): string
    {
        while (true) {
            $newline = strpos($this->buffer, "\n");
            if ($newline !== false) {
                // 换行可能落在后一次读到的块里：整行同样不能超过上限
                if ($newline > self::MAX_LINE) {
                    throw new SmtpFailure(SmtpFailure::PROTOCOL);
                }
                $line = substr($this->buffer, 0, $newline);
                $this->buffer = substr($this->buffer, $newline + 1);

                return str_ends_with($line, "\r") ? substr($line, 0, -1) : $line;
            }
            if (strlen($this->buffer) > self::MAX_LINE) {
                throw new SmtpFailure(SmtpFailure::PROTOCOL);
            }
            $end = $this->arm();
            $chunk = @fread($this->stream, 8192);
            if ($chunk === false || $chunk === '') {
                if ($this->timedOut($end)) {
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
     * 写入全部数据；超时或写失败时报错。部分写入时每次 fwrite 前重新按剩余时间设流的时限。
     */
    public function write(string $data): void
    {
        $length = strlen($data);
        $written = 0;
        while ($written < $length) {
            $end = $this->arm();
            $n = @fwrite($this->stream, substr($data, $written));
            if ($n === false || $n === 0) {
                if ($this->timedOut($end)) {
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
