<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

/**
 * 把 ScriptedSmtpServer 包成 PHP 流（用户态流包装器），供 SmtpConnection::wrap 使用；stream_set_timeout 设的时限记进
 * 服务端的 timeouts。
 */
final class ScriptedSmtpStream
{
    private const string PROTOCOL = 'scripted-smtp';

    /** @var array<string, ScriptedSmtpServer> */
    private static array $servers = [];

    /** @var resource|null */
    public $context;

    private ScriptedSmtpServer $server;

    /**
     * @return resource
     */
    public static function open(ScriptedSmtpServer $server)
    {
        if (!in_array(self::PROTOCOL, stream_get_wrappers(), true)) {
            stream_wrapper_register(self::PROTOCOL, self::class);
        }
        $id = bin2hex(random_bytes(6));
        self::$servers[$id] = $server;
        $stream = fopen(self::PROTOCOL . '://' . $id, 'r+');
        if ($stream === false) {
            throw new \RuntimeException('无法打开受控流');
        }

        return $stream;
    }

    public function stream_open(string $path, string $mode, int $options, ?string &$openedPath): bool
    {
        $id = substr($path, strlen(self::PROTOCOL) + 3);
        if (!isset(self::$servers[$id])) {
            return false;
        }
        $this->server = self::$servers[$id];
        unset(self::$servers[$id]);

        return true;
    }

    public function stream_read(int $count): string
    {
        return $this->server->read($count);
    }

    public function stream_write(string $data): int
    {
        return $this->server->write($data);
    }

    public function stream_eof(): bool
    {
        return $this->server->eof();
    }

    public function stream_set_option(int $option, int $arg1, ?int $arg2): bool
    {
        if ($option !== STREAM_OPTION_READ_TIMEOUT) {
            return false;
        }
        $this->server->timeouts[] = $arg1 + ($arg2 ?? 0) / 1_000_000;

        return true;
    }

    public function stream_close(): void {}
}
