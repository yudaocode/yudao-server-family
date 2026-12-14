<?php

declare(strict_types=1);

namespace app\system\mail\jsoup;

/**
 * 对应 Jsoup TokenData（Go jpBuf）：has 区分「没有数据」与「空串」。
 */
final class Buf
{
    public bool $has = false;
    public string $buf = '';

    public function reset(): void
    {
        $this->has = false;
        $this->buf = '';
    }

    public function set(string $s): void
    {
        $this->has = true;
        $this->buf = $s;
    }

    public function append(string $s): void
    {
        $this->has = true;
        $this->buf .= $s;
    }

    public function appendCp(int $cp): void
    {
        $this->has = true;
        $this->buf .= Jsoup::codePointString($cp);
    }
}
