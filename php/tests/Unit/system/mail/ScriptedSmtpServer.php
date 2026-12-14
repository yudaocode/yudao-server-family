<?php

declare(strict_types=1);

namespace tests\Unit\system\mail;

/**
 * 进程内按脚本应答的 SMTP 服务端（经 ScriptedSmtpStream 作为客户端的流），时间由受控时钟表示：读到一段应答时时钟前进
 * 该段的耗时；没有可读的应答时（stall）时钟前进最近一次设给流的时限并返回空串，相当于等到超时。记录每次 I/O 前设给流的时限、读写
 * 次数与收到的命令。只实现投递用到的命令：EHLO、STARTTLS、AUTH PLAIN、`*`、MAIL、RCPT、DATA、QUIT。
 */
final class ScriptedSmtpServer
{
    /** @var list<string> 收到的命令行 */
    public array $commands = [];

    /** @var list<float> 每次读写前设给流的时限（秒） */
    public array $timeouts = [];

    public int $reads = 0;
    public int $writes = 0;

    /** 已接受的写入字节数 */
    public int $accepted = 0;

    /** @var list<array{0: string, 1: float}> 待读的应答段与读到时时钟前进的秒数 */
    private array $queue = [];

    private string $input = '';
    private bool $dataMode = false;
    private bool $closed = false;
    private bool $partial = false;

    /**
     * @param list<string> $ehlo EHLO 的扩展行
     * @param array<string, string> $reject 命令 → 应答（替代正常应答）
     * @param array<string, float> $cost 命令 → 读到其应答时时钟前进的秒数（DATA 结束的应答用 `.`）
     * @param array<string, string> $extra 命令 → 紧跟在应答后、同一段里多发的原始字节
     * @param string $stall 收到该命令后不再应答
     * @param int $writeChunk 每次写入最多接受的字节数，0 不限
     * @param float $writeCost 每次接受写入时时钟前进的秒数
     */
    public function __construct(
        public readonly ControlledClock $clock = new ControlledClock(),
        private readonly array $ehlo = ['AUTH PLAIN'],
        private readonly array $reject = [],
        private readonly array $cost = [],
        private readonly array $extra = [],
        private readonly string $stall = '',
        private readonly int $writeChunk = 0,
        private readonly float $writeCost = 0.0,
        bool $greet = true,
    ) {
        if ($greet) {
            $this->queue('220 fake ESMTP' . "\r\n");
        }
    }

    /**
     * 追加一段待读的应答。
     */
    public function queue(string $text, float $cost = 0.0): void
    {
        $this->queue[] = [$text, $cost];
    }

    public function read(int $count): string
    {
        ++$this->reads;
        if ($this->queue === []) {
            if (!$this->closed) {
                $this->clock->advance($this->timeouts === [] ? 1000.0 : $this->timeouts[count($this->timeouts) - 1]);
            }

            return '';
        }
        [$text, $cost] = $this->queue[0];
        $this->clock->advance($cost);
        if (strlen($text) > $count) {
            $this->queue[0] = [substr($text, $count), 0.0];

            return substr($text, 0, $count);
        }
        array_shift($this->queue);

        return $text;
    }

    public function write(string $data): int
    {
        // 部分写入之后的下一次底层写入返回 0：PHP 的 fwrite 随即返回已写的字节数，客户端自己的循环再发起下一次 fwrite
        if ($this->partial) {
            $this->partial = false;

            return 0;
        }
        ++$this->writes;
        $n = $this->writeChunk > 0 ? min($this->writeChunk, strlen($data)) : strlen($data);
        $this->partial = $n < strlen($data);
        $this->clock->advance($this->writeCost);
        $this->accepted += $n;
        $this->input .= substr($data, 0, $n);
        while (($newline = strpos($this->input, "\n")) !== false) {
            $line = rtrim(substr($this->input, 0, $newline), "\r");
            $this->input = substr($this->input, $newline + 1);
            $this->handle($line);
        }

        return $n;
    }

    public function eof(): bool
    {
        return $this->closed && $this->queue === [];
    }

    private function handle(string $line): void
    {
        if ($this->dataMode) {
            if ($line === '.') {
                $this->dataMode = false;
                $this->reply('.', '250 queued');
            }

            return;
        }
        $this->commands[] = $line;
        $verb = strtoupper(explode(' ', $line, 2)[0]);
        if ($this->stall !== '' && $verb === $this->stall) {
            return;
        }
        if (isset($this->reject[$verb])) {
            $this->reply($verb, $this->reject[$verb]);

            return;
        }
        $last = count($this->ehlo);
        match ($verb) {
            'EHLO' => $this->reply($verb, implode("\r\n", array_map(
                static fn(int $i, string $item): string => '250' . ($i === $last ? ' ' : '-') . $item,
                array_keys(['fake', ...$this->ehlo]),
                ['fake', ...$this->ehlo],
            ))),
            'STARTTLS' => $this->reply($verb, '220 ready'),
            'AUTH' => $this->reply($verb, '235 ok'),
            '*' => $this->reply($verb, '501 cancelled'),
            'MAIL', 'RCPT' => $this->reply($verb, '250 ok'),
            'DATA' => $this->startData(),
            'QUIT' => $this->quit(),
            default => $this->reply($verb, '502 unknown'),
        };
    }

    private function reply(string $key, string $text): void
    {
        $this->queue($text . "\r\n" . ($this->extra[$key] ?? ''), $this->cost[$key] ?? 0.0);
    }

    private function startData(): void
    {
        $this->dataMode = true;
        $this->reply('DATA', '354 go');
    }

    private function quit(): void
    {
        $this->reply('QUIT', '221 bye');
        $this->closed = true;
    }
}
