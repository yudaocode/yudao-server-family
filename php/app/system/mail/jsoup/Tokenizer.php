<?php

declare(strict_types=1);

namespace app\system\mail\jsoup;

/**
 * 对应 Jsoup Tokeniser、TokeniserState 与 CharacterReader（Go jpTokenizer）。输入按 Go 的 []rune 转成码点数组，
 * 非法 UTF-8 字节各自成为 U+FFFD。
 */
final class Tokenizer
{
    public const DATA = 0;
    public const DATA_WHITESPACE = 1;
    public const CHAR_REF_IN_DATA = 2;
    public const RCDATA = 3;
    public const CHAR_REF_IN_RCDATA = 4;
    public const RAWTEXT = 5;
    public const SCRIPT_DATA = 6;
    public const PLAINTEXT = 7;
    public const TAG_OPEN = 8;
    public const END_TAG_OPEN = 9;
    public const TAG_NAME = 10;
    public const RCDATA_LT = 11;
    public const RCDATA_END_TAG_OPEN = 12;
    public const RCDATA_END_TAG_NAME = 13;
    public const RAWTEXT_LT = 14;
    public const RAWTEXT_END_TAG_OPEN = 15;
    public const RAWTEXT_END_TAG_NAME = 16;
    public const SCRIPT_LT = 17;
    public const SCRIPT_END_TAG_OPEN = 18;
    public const SCRIPT_END_TAG_NAME = 19;
    public const SCRIPT_ESCAPE_START = 20;
    public const SCRIPT_ESCAPE_START_DASH = 21;
    public const SCRIPT_ESCAPED = 22;
    public const SCRIPT_ESCAPED_DASH = 23;
    public const SCRIPT_ESCAPED_DASH_DASH = 24;
    public const SCRIPT_ESCAPED_LT = 25;
    public const SCRIPT_ESCAPED_END_TAG_OPEN = 26;
    public const SCRIPT_ESCAPED_END_TAG_NAME = 27;
    public const SCRIPT_DOUBLE_ESCAPE_START = 28;
    public const SCRIPT_DOUBLE_ESCAPED = 29;
    public const SCRIPT_DOUBLE_ESCAPED_DASH = 30;
    public const SCRIPT_DOUBLE_ESCAPED_DASH_DASH = 31;
    public const SCRIPT_DOUBLE_ESCAPED_LT = 32;
    public const SCRIPT_DOUBLE_ESCAPE_END = 33;
    public const BEFORE_ATTR_NAME = 34;
    public const ATTR_NAME = 35;
    public const AFTER_ATTR_NAME = 36;
    public const BEFORE_ATTR_VALUE = 37;
    public const ATTR_VALUE_DOUBLE = 38;
    public const ATTR_VALUE_SINGLE = 39;
    public const ATTR_VALUE_UNQUOTED = 40;
    public const AFTER_ATTR_VALUE_QUOTED = 41;
    public const SELF_CLOSING = 42;
    public const BOGUS_COMMENT = 43;
    public const MARKUP_DECL_OPEN = 44;
    public const PI_OPEN = 45;
    public const PI_TARGET = 46;
    public const AFTER_PI_TARGET = 47;
    public const PI_DATA = 48;
    public const PI_QUESTIONABLE = 49;
    public const COMMENT_START = 50;
    public const COMMENT_START_DASH = 51;
    public const COMMENT = 52;
    public const COMMENT_END_DASH = 53;
    public const COMMENT_END = 54;
    public const COMMENT_END_BANG = 55;
    public const DOCTYPE = 56;
    public const BEFORE_DOCTYPE_NAME = 57;
    public const DOCTYPE_NAME = 58;
    public const AFTER_DOCTYPE_NAME = 59;
    public const AFTER_DOCTYPE_PUBLIC_KEYWORD = 60;
    public const BEFORE_DOCTYPE_PUBLIC_ID = 61;
    public const DOCTYPE_PUBLIC_ID_DOUBLE = 62;
    public const DOCTYPE_PUBLIC_ID_SINGLE = 63;
    public const AFTER_DOCTYPE_PUBLIC_ID = 64;
    public const BETWEEN_PUB_AND_SYS = 65;
    public const AFTER_DOCTYPE_SYSTEM_KEYWORD = 66;
    public const BEFORE_DOCTYPE_SYSTEM_ID = 67;
    public const DOCTYPE_SYSTEM_ID_DOUBLE = 68;
    public const DOCTYPE_SYSTEM_ID_SINGLE = 69;
    public const AFTER_DOCTYPE_SYSTEM_ID = 70;
    public const BOGUS_DOCTYPE = 71;
    public const CDATA_SECTION = 72;

    /** CharacterReader.EOF：输入里真有 U+FFFF 时同样被当作 EOF */
    public const EOF = 0xFFFF;
    private const NUL = 0;
    private const REPL = 0xFFFD;
    private const REPL_STR = "\u{FFFD}";

    private const TAB = 0x09;
    private const LF = 0x0A;
    private const FF = 0x0C;
    private const CR = 0x0D;
    private const SP = 0x20;
    private const BANG = 0x21;
    private const DQ = 0x22;
    private const AMP = 0x26;
    private const SQ = 0x27;
    private const DASH = 0x2D;
    private const SLASH = 0x2F;
    private const SEMI = 0x3B;
    private const LT = 0x3C;
    private const EQ = 0x3D;
    private const GT = 0x3E;
    private const QMARK = 0x3F;
    private const RSQB = 0x5D;
    private const UNDERSCORE = 0x5F;

    private const WS = [0x09 => true, 0x0A => true, 0x0C => true, 0x0D => true, 0x20 => true];
    private const DATA_STOP = [0x26 => true, 0x3C => true, 0 => true];
    private const TAG_NAME_STOP = [0x09 => true, 0x0A => true, 0x0D => true, 0x0C => true, 0x20 => true,
        0x2F => true, 0x3E => true];
    private const ATTR_NAME_STOP = [0x09 => true, 0x0A => true, 0x0C => true, 0x0D => true, 0x20 => true,
        0x22 => true, 0x27 => true, 0x2F => true, 0x3C => true, 0x3D => true, 0x3E => true, 0x3F => true];
    private const ATTR_UNQUOTED_STOP = [0 => true, 0x09 => true, 0x0A => true, 0x0C => true, 0x0D => true,
        0x20 => true, 0x22 => true, 0x26 => true, 0x27 => true, 0x3C => true, 0x3D => true, 0x3E => true,
        0x60 => true];

    /** Tokeniser.win1252Extensions（0x80 起 32 项） */
    private const WIN1252 = [
        0x20AC, 0x0081, 0x201A, 0x0192, 0x201E, 0x2026, 0x2020, 0x2021,
        0x02C6, 0x2030, 0x0160, 0x2039, 0x0152, 0x008D, 0x017D, 0x008F,
        0x0090, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2013, 0x2014,
        0x02DC, 0x2122, 0x0161, 0x203A, 0x0153, 0x009D, 0x017E, 0x0178,
    ];

    /** @var list<int> 码点 */
    private array $in;
    /** @var list<int> 第 i 个码点在 $src 里的字节偏移（共 len+1 项） */
    private array $off;
    /** 按码点重新编码的输入（非法字节已换成 U+FFFD） */
    private string $src;
    private int $len;
    private int $pos = 0;

    public int $state = self::DATA;
    private ?Token $emitPending = null;
    public Token $charPending;
    private Token $tagPending;
    private Token $commentPending;
    private Token $doctypePending;
    private Token $piPending;
    private string $lastStartTag = '';
    private bool $hasLastStart = false;
    private Buf $dataBuffer;

    public function __construct(string $input, private readonly TreeBuilder $tb)
    {
        $this->decode($input);
        $this->charPending = new Token(Token::CHAR);
        $this->tagPending = new Token(Token::START);
        $this->commentPending = new Token(Token::COMMENT);
        $this->doctypePending = new Token(Token::DOCTYPE);
        $this->piPending = new Token(Token::COMMENT);
        $this->dataBuffer = new Buf();
    }

    /** 对应 Go 的 []rune(input)：非法字节（utf8.DecodeRune 返回 RuneError、宽度 1）各自成为 U+FFFD。 */
    private function decode(string $input): void
    {
        $in = [];
        $off = [];
        if (mb_check_encoding($input, 'UTF-8')) {
            $u = unpack('N*', mb_convert_encoding($input, 'UTF-32BE', 'UTF-8'));
            $o = 0;
            foreach ($u === false ? [] : $u as $cp) {
                $cp = (int) $cp;
                $in[] = $cp;
                $off[] = $o;
                $o += $cp < 0x80 ? 1 : ($cp < 0x800 ? 2 : ($cp < 0x10000 ? 3 : 4));
            }
            $off[] = $o;
            $this->src = $input;
        } else {
            $src = '';
            $n = \strlen($input);
            for ($i = 0; $i < $n;) {
                [$cp, $w] = self::decodeRune($input, $i, $n);
                $off[] = \strlen($src);
                $in[] = $cp;
                $src .= $cp === self::REPL && $w === 1 ? self::REPL_STR : substr($input, $i, $w);
                $i += $w;
            }
            $off[] = \strlen($src);
            $this->src = $src;
        }
        $this->in = $in;
        $this->off = $off;
        $this->len = \count($in);
    }

    /**
     * 照 Go utf8.DecodeRuneInString：拒绝过长编码、代理项与超出 U+10FFFF 的值。
     *
     * @return array{int, int}
     */
    private static function decodeRune(string $s, int $i, int $n): array
    {
        $b0 = \ord($s[$i]);
        if ($b0 < 0x80) {
            return [$b0, 1];
        }
        [$need, $lo, $hi, $cp] = match (true) {
            $b0 >= 0xC2 && $b0 <= 0xDF => [1, 0x80, 0xBF, $b0 & 0x1F],
            $b0 === 0xE0 => [2, 0xA0, 0xBF, $b0 & 0x0F],
            $b0 === 0xED => [2, 0x80, 0x9F, $b0 & 0x0F],
            $b0 >= 0xE1 && $b0 <= 0xEF => [2, 0x80, 0xBF, $b0 & 0x0F],
            $b0 === 0xF0 => [3, 0x90, 0xBF, $b0 & 0x07],
            $b0 === 0xF4 => [3, 0x80, 0x8F, $b0 & 0x07],
            $b0 >= 0xF1 && $b0 <= 0xF3 => [3, 0x80, 0xBF, $b0 & 0x07],
            default => [0, 0, 0, 0],
        };
        if ($need === 0 || $i + $need >= $n) {
            return [self::REPL, 1];
        }
        $b1 = \ord($s[$i + 1]);
        if ($b1 < $lo || $b1 > $hi) {
            return [self::REPL, 1];
        }
        $cp = ($cp << 6) | ($b1 & 0x3F);
        for ($k = 2; $k <= $need; $k++) {
            $b = \ord($s[$i + $k]);
            if ($b < 0x80 || $b > 0xBF) {
                return [self::REPL, 1];
            }
            $cp = ($cp << 6) | ($b & 0x3F);
        }
        return [$cp, $need + 1];
    }

    // ----- CharacterReader -----

    private function isEmpty(): bool
    {
        return $this->pos >= $this->len;
    }

    private function cur(): int
    {
        if ($this->pos >= $this->len || $this->pos < 0) {
            return self::EOF;
        }
        return $this->in[$this->pos];
    }

    private function consume(): int
    {
        $c = $this->cur();
        $this->pos++;
        return $c;
    }

    private function unconsume(): void
    {
        $this->pos--;
    }

    private function advance(): void
    {
        $this->pos++;
    }

    private function matches(int $c): bool
    {
        return $this->pos < $this->len && $this->in[$this->pos] === $c;
    }

    private static function isAlpha(int $c): bool
    {
        return ($c >= 0x61 && $c <= 0x7A) || ($c >= 0x41 && $c <= 0x5A);
    }

    private static function isDigit(int $c): bool
    {
        return $c >= 0x30 && $c <= 0x39;
    }

    private static function isHex(int $c): bool
    {
        return self::isDigit($c) || ($c >= 0x61 && $c <= 0x66) || ($c >= 0x41 && $c <= 0x46);
    }

    private function matchesAsciiAlpha(): bool
    {
        return $this->pos < $this->len && self::isAlpha($this->in[$this->pos]);
    }

    private function matchesDigit(): bool
    {
        return $this->pos < $this->len && self::isDigit($this->in[$this->pos]);
    }

    /** seq 只含 ASCII。 */
    private function matchesSeq(string $seq, bool $fold): bool
    {
        $i = $this->pos;
        $n = \strlen($seq);
        for ($k = 0; $k < $n; $k++) {
            if ($i >= $this->len) {
                return false;
            }
            $x = $this->in[$i];
            $c = \ord($seq[$k]);
            if ($x !== $c) {
                if (!$fold) {
                    return false;
                }
                if ($x >= 0x41 && $x <= 0x5A) {
                    $x += 0x20;
                }
                if ($c >= 0x41 && $c <= 0x5A) {
                    $c += 0x20;
                }
                if ($x !== $c) {
                    return false;
                }
            }
            $i++;
        }
        return true;
    }

    private function matchConsume(string $seq): bool
    {
        if ($this->matchesSeq($seq, false)) {
            $this->pos += \strlen($seq);
            return true;
        }
        return false;
    }

    private function matchConsumeIgnoreCase(string $seq): bool
    {
        if ($this->matchesSeq($seq, true)) {
            $this->pos += \strlen($seq);
            return true;
        }
        return false;
    }

    private function take(int $start, int $p): string
    {
        $this->pos = $p;
        if ($p > $start) {
            return substr($this->src, $this->off[$start], $this->off[$p] - $this->off[$start]);
        }
        return '';
    }

    private function charAt(int $i): string
    {
        return substr($this->src, $this->off[$i], $this->off[$i + 1] - $this->off[$i]);
    }

    /**
     * 读取不在 stop 里的连续字符。
     *
     * @param array<int, true> $stop
     */
    private function consumeNotIn(array $stop): string
    {
        $start = $this->pos;
        $p = $start;
        $in = $this->in;
        $len = $this->len;
        while ($p < $len && !isset($stop[$in[$p]])) {
            $p++;
        }
        return $this->take($start, $p);
    }

    private function consumeWs(): string
    {
        $start = $this->pos;
        $p = $start;
        while ($p < $this->len && isset(self::WS[$this->in[$p]])) {
            $p++;
        }
        return $this->take($start, $p);
    }

    private function consumeDigits(): string
    {
        $start = $this->pos;
        $p = $start;
        while ($p < $this->len && self::isDigit($this->in[$p])) {
            $p++;
        }
        return $this->take($start, $p);
    }

    private function consumeHexDigits(): string
    {
        $start = $this->pos;
        $p = $start;
        while ($p < $this->len && self::isHex($this->in[$p])) {
            $p++;
        }
        return $this->take($start, $p);
    }

    private function consumeLetterSequence(): string
    {
        $start = $this->pos;
        $p = $start;
        while ($p < $this->len && self::isAlpha($this->in[$p])) {
            $p++;
        }
        return $this->take($start, $p);
    }

    private function consumeLetterThenDigitSequence(): string
    {
        $start = $this->pos;
        $p = $start;
        while ($p < $this->len && self::isAlpha($this->in[$p])) {
            $p++;
        }
        while ($p < $this->len && self::isDigit($this->in[$p])) {
            $p++;
        }
        return $this->take($start, $p);
    }

    private static function chr(int $c): string
    {
        if ($c < 0x80) {
            return \chr($c);
        }
        $s = mb_chr($c, 'UTF-8');
        return $s === false ? self::REPL_STR : $s;
    }

    // ----- Tokeniser 本体 -----

    public function transition(int $s): void
    {
        $this->state = $s;
    }

    private function advanceTransition(int $s): void
    {
        $this->state = $s;
        $this->pos++;
    }

    /** 对应 Tokeniser#read：返回下一个令牌；排队的标记要等已缓冲的文本先返回。 */
    public function read(): Token
    {
        while ($this->emitPending === null) {
            $this->step();
        }
        $token = $this->emitPending;
        if ($token !== $this->charPending && $this->charPending->data->has) {
            return $this->charPending;
        }
        $this->emitPending = null;
        return $token;
    }

    /** 对应 Tokeniser#readWhitespace：先把前导空白单独作为一个字符令牌。 */
    public function readWhitespace(): Token
    {
        if ($this->state === self::DATA && $this->emitPending === null) {
            $this->transition(self::DATA_WHITESPACE);
        }
        return $this->read();
    }

    private function emitCharacters(): void
    {
        $this->emitPending = $this->charPending;
    }

    private function emitToken(Token $tok): void
    {
        $this->emitPending = $tok;
        if ($tok->typ === Token::START) {
            $this->lastStartTag = $tok->norm;
            $this->hasLastStart = true;
        }
    }

    private function emitStr(string $s): void
    {
        if ($s === '') {
            return;
        }
        $this->charPending->data->append($s);
    }

    private function emitRune(int $c): void
    {
        $this->charPending->data->append(self::chr($c));
        if ($c === self::NUL) {
            $this->charPending->hasNull = true;
        }
    }

    /**
     * @param list<int> $cps
     */
    private function emitCps(array $cps): void
    {
        if ($cps[0] === 0) {
            $this->charPending->hasNull = true;
        }
        foreach ($cps as $cp) {
            $this->charPending->data->appendCp($cp);
        }
    }

    private function emitTagPending(): void
    {
        $this->tagPending->finaliseTag();
        $this->emitToken($this->tagPending);
    }

    private function createTagPending(bool $start): void
    {
        $this->tagPending = new Token($start ? Token::START : Token::END);
    }

    private function createCommentPending(): void
    {
        $this->commentPending = new Token(Token::COMMENT);
    }

    private function createBogusCommentPending(): void
    {
        $this->commentPending = new Token(Token::COMMENT);
        $this->commentPending->bogus = true;
    }

    private function emitCommentPending(): void
    {
        $this->emitToken($this->commentPending);
    }

    private function createDoctypePending(): void
    {
        $this->doctypePending = new Token(Token::DOCTYPE);
    }

    private function emitDoctypePending(): void
    {
        $this->emitToken($this->doctypePending);
    }

    private function createPiPending(): void
    {
        $this->piPending = new Token(Token::COMMENT);
        $this->piPending->isPI = true;
    }

    private function emitPiPending(): void
    {
        $this->emitToken($this->piPending);
    }

    private function emitEof(): void
    {
        $this->emitToken(new Token(Token::EOF));
    }

    private function createTempBuffer(): void
    {
        $this->dataBuffer->reset();
    }

    private function isCdataAllowed(): bool
    {
        return $this->tb->hasCurrentElement() && $this->tb->currentElNs() !== Node::NS_HTML;
    }

    private function isAppropriateEndTagToken(): bool
    {
        return $this->hasLastStart && $this->tagPending->norm === $this->lastStartTag;
    }

    private function isAppropriateEndTagPrefix(int $next): bool
    {
        if (!$this->hasLastStart) {
            return false;
        }
        $cand = $this->tagPending->norm;
        $n = \strlen($cand);
        if ($next >= 0x41 && $next <= 0x5A) {
            $next += 0x20;
        }
        return $n < \strlen($this->lastStartTag) && str_starts_with($this->lastStartTag, $cand)
            && \ord($this->lastStartTag[$n]) === $next;
    }

    /** 对应 Tokeniser#ignoreLeadingLf：吞掉 pre、listing、textarea 开始标签后的第一个换行（含解码为 LF 的引用）。 */
    public function ignoreLeadingLf(): void
    {
        if ($this->matches(self::CR) || $this->matches(self::LF)) {
            if ($this->consume() === self::CR) {
                $this->matchConsume("\n");
            }
        } elseif ($this->matches(self::AMP)) {
            $cps = $this->peekCharRef();
            if ($cps === null || \count($cps) !== 1 || $cps[0] !== self::LF) {
                return;
            }
            $this->advance();
            $this->charRef(0, false);
        }
    }

    /**
     * 在当前 '&' 处试探字符引用，不移动位置。
     *
     * @return list<int>|null
     */
    private function peekCharRef(): ?array
    {
        $saved = $this->pos;
        $this->pos++;
        $cps = $this->charRef(0, false);
        $this->pos = $saved;
        return $cps;
    }

    private function isWhitespaceReference(): bool
    {
        $cps = $this->peekCharRef();
        if ($cps === null) {
            return false;
        }
        foreach ($cps as $cp) {
            if (!Jsoup::isWs($cp)) {
                return false;
            }
        }
        return true;
    }

    /**
     * 对应 Tokeniser#consumeCharacterReference：调用时 '&' 已经消费；成功返回解码出的 1 或 2 个码点，失败返回 null 并回到
     * '&' 之后。
     *
     * @return list<int>|null
     */
    private function charRef(int $additional, bool $inAttribute): ?array
    {
        if ($this->isEmpty()) {
            return null;
        }
        if ($additional !== 0 && $additional === $this->cur()) {
            return null;
        }
        $c = $this->in[$this->pos];
        if (isset(self::WS[$c]) || $c === self::LT || $c === self::AMP) {
            return null;
        }
        $mark = $this->pos;
        if ($this->matchConsume('#')) {
            $hex = $this->matchConsumeIgnoreCase('X');
            if ($hex) {
                $numRef = $this->consumeHexDigits();
                $base = 16;
            } else {
                $numRef = $this->consumeDigits();
                $base = 10;
            }
            if ($numRef === '') {
                $this->pos = $mark;
                return null;
            }
            $this->matchConsume(';');
            $val = self::parseInt($numRef, $base);
            if ($val === null || $val > 0x10FFFF || $val === 0) {
                return [self::REPL];
            }
            if ($val >= 0x80 && $val < 0x80 + \count(self::WIN1252)) {
                $val = self::WIN1252[$val - 0x80];
            }
            return [$val];
        }
        $nameRef = $this->consumeLetterThenDigitSequence();
        $looksLegit = $this->matches(self::SEMI);
        $found = isset(Jsoup::BASE_ENTITIES[$nameRef]);
        $cps = null;
        if (!$found) {
            $s = Jsoup::entityCodepoints($nameRef);
            if ($s !== null && $looksLegit) {
                $found = true;
                $cps = $s;
            }
        }
        if (!$found) {
            $this->pos = $mark;
            if ($inAttribute) {
                return null;
            }
            $prefix = Jsoup::findBasePrefix($nameRef);
            if ($prefix === '') {
                return null;
            }
            $this->matchConsume($prefix);
            $nameRef = $prefix;
        }
        if ($inAttribute && ($this->matchesAsciiAlpha() || $this->matchesDigit() || $this->matches(self::EQ))) {
            $this->pos = $mark;
            return null;
        }
        $this->matchConsume(';');
        if ($cps === null) {
            $cps = Jsoup::entityCodepoints($nameRef) ?? '';
        }
        $u = unpack('N*', mb_convert_encoding($cps, 'UTF-32BE', 'UTF-8'));
        $out = [];
        foreach ($u === false ? [] : $u as $cp) {
            $out[] = (int) $cp;
        }
        return $out === [] ? null : $out;
    }

    /** 对应 Integer.valueOf(s, base)：溢出视为无效。 */
    private static function parseInt(string $s, int $base): ?int
    {
        $v = 0;
        $n = \strlen($s);
        for ($i = 0; $i < $n; $i++) {
            $c = \ord($s[$i]);
            if ($c >= 0x30 && $c <= 0x39) {
                $d = $c - 0x30;
            } elseif ($c >= 0x61 && $c <= 0x66) {
                $d = $c - 0x61 + 10;
            } else {
                $d = $c - 0x41 + 10;
            }
            $v = $v * $base + $d;
            if ($v > 0x7FFFFFFF) {
                return null;
            }
        }
        return $v;
    }

    private function readCharRef(int $next): void
    {
        $c = $this->charRef(0, false);
        if ($c === null) {
            $this->emitRune(self::AMP);
        } else {
            $this->emitCps($c);
        }
        $this->transition($next);
    }

    private function readRawData(int $adv): void
    {
        $c = $this->cur();
        if ($c === self::LT) {
            $this->advanceTransition($adv);
        } elseif ($c === self::NUL) {
            $this->advance();
            $this->emitRune(self::REPL);
        } elseif ($c === self::EOF) {
            $this->emitEof();
        } else {
            $this->emitStr($this->consumeNotIn([self::LT => true, self::NUL => true]));
        }
    }

    private function readEndTag(int $endTagNameState, int $textState): void
    {
        if ($this->matchesAsciiAlpha()) {
            $this->createTagPending(false);
            $this->transition($endTagNameState);
        } else {
            $this->emitStr('</');
            $this->transition($textState);
        }
    }

    private static function isCustomEndTagNameChar(int $c): bool
    {
        return $c !== self::LT && $c !== self::SLASH && $c !== self::GT && !Jsoup::isWs($c);
    }

    private function handleDataEndTag(int $elseTransition): void
    {
        if ($this->matchesAsciiAlpha()) {
            $this->tagPending->appendTagName($this->consumeLetterSequence());
            return;
        }
        if (!$this->isEmpty()) {
            $c = $this->cur();
            if (self::isCustomEndTagNameChar($c) && $this->isAppropriateEndTagPrefix($c)) {
                $this->advance();
                $this->tagPending->appendTagName(self::chr($c));
                return;
            }
        }
        if ($this->isAppropriateEndTagToken() && !$this->isEmpty()) {
            switch ($this->cur()) {
                case self::TAB:
                case self::LF:
                case self::CR:
                case self::FF:
                case self::SP:
                    $this->advance();
                    $this->transition(self::BEFORE_ATTR_NAME);
                    return;
                case self::SLASH:
                    $this->advance();
                    $this->transition(self::SELF_CLOSING);
                    return;
                case self::GT:
                    $this->advance();
                    $this->emitTagPending();
                    $this->transition(self::DATA);
                    return;
            }
        }
        $this->emitStr('</');
        $this->emitStr($this->tagPending->name->buf);
        $this->transition($elseTransition);
    }

    private function handleDataDoubleEscapeTag(int $primary, int $fallback): void
    {
        if ($this->matchesAsciiAlpha()) {
            $name = $this->consumeLetterSequence();
            $this->dataBuffer->append(strtolower($name));
            $this->emitStr($name);
            return;
        }
        $c = $this->consume();
        switch ($c) {
            case self::TAB:
            case self::LF:
            case self::CR:
            case self::FF:
            case self::SP:
            case self::SLASH:
            case self::GT:
                $this->transition($this->dataBuffer->buf === 'script' ? $primary : $fallback);
                $this->emitRune($c);
                break;
            default:
                $this->unconsume();
                $this->transition($fallback);
        }
    }

    private static function isHtmlPiTargetChar(int $c): bool
    {
        return ($c >= 0x41 && $c <= 0x5A) || ($c >= 0x61 && $c <= 0x7A) || ($c >= 0x30 && $c <= 0x39)
            || $c === self::DASH || $c === self::UNDERSCORE;
    }

    /** 执行当前状态的一次读取，对应 TokeniserState#read。 */
    private function step(): void
    {
        switch ($this->state) {
            case self::DATA:
                $c = $this->cur();
                if ($c === self::AMP) {
                    $this->advanceTransition(self::CHAR_REF_IN_DATA);
                } elseif ($c === self::LT) {
                    $this->advanceTransition(self::TAG_OPEN);
                } elseif ($c === self::NUL) {
                    $this->emitRune($this->consume());
                } elseif ($c === self::EOF) {
                    $this->emitEof();
                } else {
                    $this->emitStr($this->consumeNotIn(self::DATA_STOP));
                }
                break;
            case self::DATA_WHITESPACE:
                $c = $this->cur();
                if (Jsoup::isWs($c)) {
                    $this->emitStr($this->consumeWs());
                } elseif ($c === self::AMP && $this->isWhitespaceReference()) {
                    $this->advance();
                    $this->emitCps($this->charRef(0, false) ?? [self::REPL]);
                } else {
                    $this->transition(self::DATA);
                    if ($c !== self::NUL && $this->charPending->data->has) {
                        $this->emitCharacters();
                    }
                }
                break;
            case self::CHAR_REF_IN_DATA:
                $this->readCharRef(self::DATA);
                break;
            case self::RCDATA:
                $c = $this->cur();
                if ($c === self::AMP) {
                    $this->advanceTransition(self::CHAR_REF_IN_RCDATA);
                } elseif ($c === self::LT) {
                    $this->advanceTransition(self::RCDATA_LT);
                } elseif ($c === self::NUL) {
                    $this->advance();
                    $this->emitRune(self::REPL);
                } elseif ($c === self::EOF) {
                    $this->emitEof();
                } else {
                    $this->emitStr($this->consumeNotIn(self::DATA_STOP));
                }
                break;
            case self::CHAR_REF_IN_RCDATA:
                $this->readCharRef(self::RCDATA);
                break;
            case self::RAWTEXT:
                $this->readRawData(self::RAWTEXT_LT);
                break;
            case self::SCRIPT_DATA:
                $this->readRawData(self::SCRIPT_LT);
                break;
            case self::PLAINTEXT:
                $c = $this->cur();
                if ($c === self::NUL) {
                    $this->advance();
                    $this->emitRune(self::REPL);
                } elseif ($c === self::EOF) {
                    $this->emitEof();
                } else {
                    $this->emitStr($this->consumeNotIn([self::NUL => true]));
                }
                break;
            case self::TAG_OPEN:
                $c = $this->cur();
                if ($c === self::BANG) {
                    $this->advanceTransition(self::MARKUP_DECL_OPEN);
                } elseif ($c === self::SLASH) {
                    $this->advanceTransition(self::END_TAG_OPEN);
                } elseif ($c === self::QMARK) {
                    $this->advanceTransition(self::PI_OPEN);
                } elseif ($this->matchesAsciiAlpha()) {
                    $this->createTagPending(true);
                    $this->transition(self::TAG_NAME);
                } else {
                    $this->emitRune(self::LT);
                    $this->transition(self::DATA);
                }
                break;
            case self::END_TAG_OPEN:
                if ($this->isEmpty()) {
                    $this->emitStr('</');
                    $this->transition(self::DATA);
                } elseif ($this->matchesAsciiAlpha()) {
                    $this->createTagPending(false);
                    $this->transition(self::TAG_NAME);
                } elseif ($this->matches(self::GT)) {
                    $this->advanceTransition(self::DATA);
                } else {
                    $this->createBogusCommentPending();
                    $this->transition(self::BOGUS_COMMENT);
                }
                break;
            case self::TAG_NAME:
                $this->tagPending->appendTagName($this->consumeNotIn(self::TAG_NAME_STOP));
                $c = $this->consume();
                switch ($c) {
                    case self::TAB:
                    case self::LF:
                    case self::CR:
                    case self::FF:
                    case self::SP:
                        $this->transition(self::BEFORE_ATTR_NAME);
                        break;
                    case self::SLASH:
                        $this->transition(self::SELF_CLOSING);
                        break;
                    case self::GT:
                        $this->emitTagPending();
                        $this->transition(self::DATA);
                        break;
                    case self::NUL:
                        $this->tagPending->appendTagName(self::REPL_STR);
                        break;
                    case self::EOF:
                        $this->transition(self::DATA);
                        break;
                    default:
                        $this->tagPending->appendTagName(self::chr($c));
                }
                break;
            case self::RCDATA_LT:
                if ($this->matches(self::SLASH)) {
                    $this->advanceTransition(self::RCDATA_END_TAG_OPEN);
                } else {
                    $this->emitRune(self::LT);
                    $this->transition(self::RCDATA);
                }
                break;
            case self::RCDATA_END_TAG_OPEN:
                $this->readEndTag(self::RCDATA_END_TAG_NAME, self::RCDATA);
                break;
            case self::RCDATA_END_TAG_NAME:
                $this->handleDataEndTag(self::RCDATA);
                break;
            case self::RAWTEXT_LT:
                if ($this->matches(self::SLASH)) {
                    $this->advanceTransition(self::RAWTEXT_END_TAG_OPEN);
                } else {
                    $this->emitRune(self::LT);
                    $this->transition(self::RAWTEXT);
                }
                break;
            case self::RAWTEXT_END_TAG_OPEN:
                $this->readEndTag(self::RAWTEXT_END_TAG_NAME, self::RAWTEXT);
                break;
            case self::RAWTEXT_END_TAG_NAME:
                $this->handleDataEndTag(self::RAWTEXT);
                break;
            case self::SCRIPT_LT:
                $c = $this->cur();
                if ($c === self::SLASH) {
                    $this->advance();
                    $this->transition(self::SCRIPT_END_TAG_OPEN);
                } elseif ($c === self::BANG) {
                    $this->advance();
                    $this->emitStr('<!');
                    $this->transition(self::SCRIPT_ESCAPE_START);
                } else {
                    $this->emitRune(self::LT);
                    $this->transition(self::SCRIPT_DATA);
                }
                break;
            case self::SCRIPT_END_TAG_OPEN:
                $this->readEndTag(self::SCRIPT_END_TAG_NAME, self::SCRIPT_DATA);
                break;
            case self::SCRIPT_END_TAG_NAME:
                $this->handleDataEndTag(self::SCRIPT_DATA);
                break;
            case self::SCRIPT_ESCAPE_START:
                if ($this->matches(self::DASH)) {
                    $this->emitRune(self::DASH);
                    $this->advanceTransition(self::SCRIPT_ESCAPE_START_DASH);
                } else {
                    $this->transition(self::SCRIPT_DATA);
                }
                break;
            case self::SCRIPT_ESCAPE_START_DASH:
                if ($this->matches(self::DASH)) {
                    $this->emitRune(self::DASH);
                    $this->advanceTransition(self::SCRIPT_ESCAPED_DASH_DASH);
                } else {
                    $this->transition(self::SCRIPT_DATA);
                }
                break;
            case self::SCRIPT_ESCAPED:
                if ($this->isEmpty()) {
                    $this->transition(self::DATA);
                    return;
                }
                $c = $this->cur();
                if ($c === self::DASH) {
                    $this->emitRune(self::DASH);
                    $this->advanceTransition(self::SCRIPT_ESCAPED_DASH);
                } elseif ($c === self::LT) {
                    $this->advanceTransition(self::SCRIPT_ESCAPED_LT);
                } elseif ($c === self::NUL) {
                    $this->advance();
                    $this->emitRune(self::REPL);
                } else {
                    $this->emitStr($this->consumeNotIn([self::DASH => true, self::LT => true, self::NUL => true]));
                }
                break;
            case self::SCRIPT_ESCAPED_DASH:
                if ($this->isEmpty()) {
                    $this->transition(self::DATA);
                    return;
                }
                $c = $this->consume();
                if ($c === self::DASH) {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_ESCAPED_DASH_DASH);
                } elseif ($c === self::LT) {
                    $this->transition(self::SCRIPT_ESCAPED_LT);
                } elseif ($c === self::NUL) {
                    $this->emitRune(self::REPL);
                    $this->transition(self::SCRIPT_ESCAPED);
                } else {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_ESCAPED);
                }
                break;
            case self::SCRIPT_ESCAPED_DASH_DASH:
                if ($this->isEmpty()) {
                    $this->transition(self::DATA);
                    return;
                }
                $c = $this->consume();
                if ($c === self::DASH) {
                    $this->emitRune($c);
                } elseif ($c === self::LT) {
                    $this->transition(self::SCRIPT_ESCAPED_LT);
                } elseif ($c === self::GT) {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_DATA);
                } elseif ($c === self::NUL) {
                    $this->emitRune(self::REPL);
                    $this->transition(self::SCRIPT_ESCAPED);
                } else {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_ESCAPED);
                }
                break;
            case self::SCRIPT_ESCAPED_LT:
                if ($this->matchesAsciiAlpha()) {
                    $this->createTempBuffer();
                    $this->dataBuffer->append(strtolower($this->charAt($this->pos)));
                    $this->emitRune(self::LT);
                    $this->emitRune($this->cur());
                    $this->advanceTransition(self::SCRIPT_DOUBLE_ESCAPE_START);
                } elseif ($this->matches(self::SLASH)) {
                    $this->advanceTransition(self::SCRIPT_ESCAPED_END_TAG_OPEN);
                } else {
                    $this->emitRune(self::LT);
                    $this->transition(self::SCRIPT_ESCAPED);
                }
                break;
            case self::SCRIPT_ESCAPED_END_TAG_OPEN:
                $this->readEndTag(self::SCRIPT_ESCAPED_END_TAG_NAME, self::SCRIPT_ESCAPED);
                break;
            case self::SCRIPT_ESCAPED_END_TAG_NAME:
                $this->handleDataEndTag(self::SCRIPT_ESCAPED);
                break;
            case self::SCRIPT_DOUBLE_ESCAPE_START:
                $this->handleDataDoubleEscapeTag(self::SCRIPT_DOUBLE_ESCAPED, self::SCRIPT_ESCAPED);
                break;
            case self::SCRIPT_DOUBLE_ESCAPED:
                $c = $this->cur();
                if ($c === self::DASH) {
                    $this->emitRune($c);
                    $this->advanceTransition(self::SCRIPT_DOUBLE_ESCAPED_DASH);
                } elseif ($c === self::LT) {
                    $this->emitRune($c);
                    $this->advanceTransition(self::SCRIPT_DOUBLE_ESCAPED_LT);
                } elseif ($c === self::NUL) {
                    $this->advance();
                    $this->emitRune(self::REPL);
                } elseif ($c === self::EOF) {
                    $this->transition(self::DATA);
                } else {
                    $this->emitStr($this->consumeNotIn([self::DASH => true, self::LT => true, self::NUL => true]));
                }
                break;
            case self::SCRIPT_DOUBLE_ESCAPED_DASH:
                $c = $this->consume();
                if ($c === self::DASH) {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED_DASH_DASH);
                } elseif ($c === self::LT) {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED_LT);
                } elseif ($c === self::NUL) {
                    $this->emitRune(self::REPL);
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED);
                } elseif ($c === self::EOF) {
                    $this->transition(self::DATA);
                } else {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED);
                }
                break;
            case self::SCRIPT_DOUBLE_ESCAPED_DASH_DASH:
                $c = $this->consume();
                if ($c === self::DASH) {
                    $this->emitRune($c);
                } elseif ($c === self::LT) {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED_LT);
                } elseif ($c === self::GT) {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_DATA);
                } elseif ($c === self::NUL) {
                    $this->emitRune(self::REPL);
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED);
                } elseif ($c === self::EOF) {
                    $this->transition(self::DATA);
                } else {
                    $this->emitRune($c);
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED);
                }
                break;
            case self::SCRIPT_DOUBLE_ESCAPED_LT:
                if ($this->matches(self::SLASH)) {
                    $this->emitRune(self::SLASH);
                    $this->createTempBuffer();
                    $this->advanceTransition(self::SCRIPT_DOUBLE_ESCAPE_END);
                } else {
                    $this->transition(self::SCRIPT_DOUBLE_ESCAPED);
                }
                break;
            case self::SCRIPT_DOUBLE_ESCAPE_END:
                $this->handleDataDoubleEscapeTag(self::SCRIPT_ESCAPED, self::SCRIPT_DOUBLE_ESCAPED);
                break;
            case self::BEFORE_ATTR_NAME:
                $c = $this->consume();
                switch ($c) {
                    case self::TAB:
                    case self::LF:
                    case self::CR:
                    case self::FF:
                    case self::SP:
                        break;
                    case self::SLASH:
                        $this->transition(self::SELF_CLOSING);
                        break;
                    case self::GT:
                        $this->emitTagPending();
                        $this->transition(self::DATA);
                        break;
                    case self::NUL:
                        $this->unconsume();
                        $this->tagPending->newAttribute();
                        $this->transition(self::ATTR_NAME);
                        break;
                    case self::EOF:
                        $this->transition(self::DATA);
                        break;
                    case self::DQ:
                    case self::SQ:
                    case self::EQ:
                        $this->tagPending->newAttribute();
                        $this->tagPending->attrName->append(self::chr($c));
                        $this->transition(self::ATTR_NAME);
                        break;
                    default:
                        $this->tagPending->newAttribute();
                        $this->unconsume();
                        $this->transition(self::ATTR_NAME);
                }
                break;
            case self::ATTR_NAME:
                $name = $this->consumeNotIn(self::ATTR_NAME_STOP);
                $this->tagPending->attrName->append(str_replace("\0", self::REPL_STR, $name));
                $c = $this->consume();
                switch ($c) {
                    case self::TAB:
                    case self::LF:
                    case self::CR:
                    case self::FF:
                    case self::SP:
                        $this->transition(self::AFTER_ATTR_NAME);
                        break;
                    case self::SLASH:
                        $this->transition(self::SELF_CLOSING);
                        break;
                    case self::EQ:
                        $this->transition(self::BEFORE_ATTR_VALUE);
                        break;
                    case self::GT:
                        $this->emitTagPending();
                        $this->transition(self::DATA);
                        break;
                    case self::EOF:
                        $this->transition(self::DATA);
                        break;
                    default: // " ' < ? 以及其它：并入属性名
                        $this->tagPending->attrName->append(self::chr($c));
                }
                break;
            case self::AFTER_ATTR_NAME:
                $c = $this->consume();
                switch ($c) {
                    case self::TAB:
                    case self::LF:
                    case self::CR:
                    case self::FF:
                    case self::SP:
                        break;
                    case self::SLASH:
                        $this->transition(self::SELF_CLOSING);
                        break;
                    case self::EQ:
                        $this->transition(self::BEFORE_ATTR_VALUE);
                        break;
                    case self::GT:
                        $this->emitTagPending();
                        $this->transition(self::DATA);
                        break;
                    case self::NUL:
                        $this->tagPending->attrName->append(self::REPL_STR);
                        $this->transition(self::ATTR_NAME);
                        break;
                    case self::EOF:
                        $this->transition(self::DATA);
                        break;
                    case self::DQ:
                    case self::SQ:
                    case self::LT:
                        $this->tagPending->newAttribute();
                        $this->tagPending->attrName->append(self::chr($c));
                        $this->transition(self::ATTR_NAME);
                        break;
                    default:
                        $this->tagPending->newAttribute();
                        $this->unconsume();
                        $this->transition(self::ATTR_NAME);
                }
                break;
            case self::BEFORE_ATTR_VALUE:
                $c = $this->cur();
                switch ($c) {
                    case self::TAB:
                    case self::LF:
                    case self::CR:
                    case self::FF:
                    case self::SP:
                        $this->advance();
                        break;
                    case self::DQ:
                        $this->advance();
                        $this->transition(self::ATTR_VALUE_DOUBLE);
                        break;
                    case self::SQ:
                        $this->advance();
                        $this->transition(self::ATTR_VALUE_SINGLE);
                        break;
                    case self::EOF:
                        $this->emitEof();
                        $this->transition(self::DATA);
                        break;
                    case self::GT:
                        $this->advance();
                        $this->emitTagPending();
                        $this->transition(self::DATA);
                        break;
                    default:
                        $this->transition(self::ATTR_VALUE_UNQUOTED);
                }
                break;
            case self::ATTR_VALUE_DOUBLE:
                $this->quotedAttrValue(self::DQ);
                break;
            case self::ATTR_VALUE_SINGLE:
                $this->quotedAttrValue(self::SQ);
                break;
            case self::ATTR_VALUE_UNQUOTED:
                $v = $this->consumeNotIn(self::ATTR_UNQUOTED_STOP);
                if ($v !== '') {
                    $this->tagPending->attrValue->append($v);
                }
                $c = $this->consume();
                switch ($c) {
                    case self::TAB:
                    case self::LF:
                    case self::CR:
                    case self::FF:
                    case self::SP:
                        $this->transition(self::BEFORE_ATTR_NAME);
                        break;
                    case self::AMP:
                        $ref = $this->charRef(self::GT, true);
                        if ($ref !== null) {
                            $this->appendAttrCps($ref);
                        } else {
                            $this->tagPending->attrValue->append('&');
                        }
                        break;
                    case self::GT:
                        $this->emitTagPending();
                        $this->transition(self::DATA);
                        break;
                    case self::NUL:
                        $this->tagPending->attrValue->append(self::REPL_STR);
                        break;
                    case self::EOF:
                        $this->transition(self::DATA);
                        break;
                    default:
                        $this->tagPending->attrValue->append(self::chr($c));
                }
                break;
            case self::AFTER_ATTR_VALUE_QUOTED:
                $c = $this->consume();
                switch ($c) {
                    case self::TAB:
                    case self::LF:
                    case self::CR:
                    case self::FF:
                    case self::SP:
                        $this->transition(self::BEFORE_ATTR_NAME);
                        break;
                    case self::SLASH:
                        $this->transition(self::SELF_CLOSING);
                        break;
                    case self::GT:
                        $this->emitTagPending();
                        $this->transition(self::DATA);
                        break;
                    case self::EOF:
                        $this->transition(self::DATA);
                        break;
                    default:
                        $this->unconsume();
                        $this->transition(self::BEFORE_ATTR_NAME);
                }
                break;
            case self::SELF_CLOSING:
                $c = $this->consume();
                if ($c === self::GT) {
                    $this->tagPending->selfClosing = true;
                    $this->emitTagPending();
                    $this->transition(self::DATA);
                } elseif ($c === self::EOF) {
                    $this->transition(self::DATA);
                } else {
                    $this->unconsume();
                    $this->transition(self::BEFORE_ATTR_NAME);
                }
                break;
            case self::BOGUS_COMMENT:
                $this->commentPending->data->append($this->consumeNotIn([self::GT => true, self::NUL => true]));
                if ($this->cur() === self::NUL) {
                    $this->advance();
                    $this->commentPending->data->append(self::REPL_STR);
                    return;
                }
                $next = $this->cur();
                if ($next === self::GT || $next === self::EOF) {
                    $this->consume();
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                }
                break;
            case self::MARKUP_DECL_OPEN:
                if ($this->matchConsume('--')) {
                    $this->createCommentPending();
                    $this->transition(self::COMMENT_START);
                } elseif ($this->matchConsumeIgnoreCase('DOCTYPE')) {
                    $this->transition(self::DOCTYPE);
                } elseif ($this->matchConsume('[CDATA[')) {
                    if ($this->isCdataAllowed()) {
                        $this->createTempBuffer();
                        $this->transition(self::CDATA_SECTION);
                    } else {
                        $this->createBogusCommentPending();
                        $this->commentPending->data->append('[CDATA[');
                        $this->transition(self::BOGUS_COMMENT);
                    }
                } else {
                    $this->createBogusCommentPending();
                    $this->transition(self::BOGUS_COMMENT);
                }
                break;
            case self::PI_OPEN:
                if ($this->matchesAsciiAlpha() || $this->matches(self::UNDERSCORE)) {
                    $this->createPiPending();
                    $this->transition(self::PI_TARGET);
                } elseif ($this->isEmpty()) {
                    $this->emitEof();
                } else {
                    $this->createBogusCommentPending();
                    $this->commentPending->data->append('?');
                    $this->transition(self::BOGUS_COMMENT);
                }
                break;
            case self::PI_TARGET:
                $c = $this->cur();
                if (Jsoup::isWs($c) || $c === self::QMARK || $c === self::GT) {
                    $target = $this->piPending->target->buf;
                    if (Jsoup::equalFold($target, 'xml') || Jsoup::equalFold($target, 'xml-stylesheet')) {
                        $this->createBogusCommentPending();
                        $this->commentPending->data->append('?' . $target);
                        $this->transition(self::BOGUS_COMMENT);
                    } else {
                        $this->transition(self::AFTER_PI_TARGET);
                    }
                } elseif ($this->isEmpty()) {
                    $this->emitEof();
                } elseif (self::isHtmlPiTargetChar($c)) {
                    $this->piPending->target->append(self::chr($this->consume()));
                } else {
                    $this->createBogusCommentPending();
                    $this->commentPending->data->append('?' . $this->piPending->target->buf);
                    $this->transition(self::BOGUS_COMMENT);
                }
                break;
            case self::AFTER_PI_TARGET:
                if (Jsoup::isWs($this->cur())) {
                    $this->advance();
                } else {
                    $this->transition(self::PI_DATA);
                }
                break;
            case self::PI_DATA:
                $c = $this->cur();
                if ($c === self::QMARK) {
                    $this->advance();
                    $this->transition(self::PI_QUESTIONABLE);
                } elseif ($c === self::GT) {
                    $this->advance();
                    $this->transition(self::DATA);
                    $this->emitPiPending();
                } elseif ($this->isEmpty()) {
                    $this->emitEof();
                } else {
                    $this->piPending->data->append(self::chr($this->consume()));
                }
                break;
            case self::PI_QUESTIONABLE:
                if ($this->matches(self::GT)) {
                    $this->advance();
                    $this->transition(self::DATA);
                    $this->emitPiPending();
                } elseif ($this->isEmpty()) {
                    $this->emitEof();
                } else {
                    $this->piPending->data->append('?');
                    $this->transition(self::PI_DATA);
                }
                break;
            case self::COMMENT_START:
                $c = $this->consume();
                if ($c === self::DASH) {
                    $this->transition(self::COMMENT_START_DASH);
                } elseif ($c === self::NUL) {
                    $this->commentPending->data->append(self::REPL_STR);
                    $this->transition(self::COMMENT);
                } elseif ($c === self::GT || $c === self::EOF) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } else {
                    $this->unconsume();
                    $this->transition(self::COMMENT);
                }
                break;
            case self::COMMENT_START_DASH:
                $c = $this->cur();
                if ($c === self::DASH) {
                    $this->advance();
                    $this->transition(self::COMMENT_END);
                } elseif ($c === self::GT) {
                    $this->advance();
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } elseif ($c === self::EOF) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } else {
                    $this->commentPending->data->append('-');
                    $this->transition(self::COMMENT);
                }
                break;
            case self::COMMENT:
                $c = $this->cur();
                if ($c === self::DASH) {
                    $this->advanceTransition(self::COMMENT_END_DASH);
                } elseif ($c === self::NUL) {
                    $this->advance();
                    $this->commentPending->data->append(self::REPL_STR);
                } elseif ($c === self::EOF) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } else {
                    $this->commentPending->data->append($this->consumeNotIn([self::DASH => true, self::NUL => true]));
                }
                break;
            case self::COMMENT_END_DASH:
                $c = $this->consume();
                if ($c === self::DASH) {
                    $this->transition(self::COMMENT_END);
                } elseif ($c === self::NUL) {
                    $this->commentPending->data->append('-' . self::REPL_STR);
                    $this->transition(self::COMMENT);
                } elseif ($c === self::EOF) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } else {
                    $this->commentPending->data->append('-' . self::chr($c));
                    $this->transition(self::COMMENT);
                }
                break;
            case self::COMMENT_END:
                $c = $this->consume();
                if ($c === self::GT) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } elseif ($c === self::NUL) {
                    $this->commentPending->data->append('--' . self::REPL_STR);
                    $this->transition(self::COMMENT);
                } elseif ($c === self::BANG) {
                    $this->transition(self::COMMENT_END_BANG);
                } elseif ($c === self::DASH) {
                    $this->commentPending->data->append('-');
                } elseif ($c === self::EOF) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } else {
                    $this->commentPending->data->append('--' . self::chr($c));
                    $this->transition(self::COMMENT);
                }
                break;
            case self::COMMENT_END_BANG:
                $c = $this->consume();
                if ($c === self::DASH) {
                    $this->commentPending->data->append('--!');
                    $this->transition(self::COMMENT_END_DASH);
                } elseif ($c === self::GT) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } elseif ($c === self::NUL) {
                    $this->commentPending->data->append('--!' . self::REPL_STR);
                    $this->transition(self::COMMENT);
                } elseif ($c === self::EOF) {
                    $this->emitCommentPending();
                    $this->transition(self::DATA);
                } else {
                    $this->commentPending->data->append('--!' . self::chr($c));
                    $this->transition(self::COMMENT);
                }
                break;
            default:
                $this->stepDoctype();
        }
    }

    /** 对应 AttributeValue_doubleQuoted / singleQuoted。 */
    private function quotedAttrValue(int $quote): void
    {
        $v = $this->consumeNotIn([self::NUL => true, self::AMP => true, $quote => true]);
        if ($v !== '') {
            $this->tagPending->attrValue->append($v);
        } else {
            $this->tagPending->emptyAttrV = true;
        }
        $c = $this->consume();
        if ($c === $quote) {
            $this->transition(self::AFTER_ATTR_VALUE_QUOTED);
        } elseif ($c === self::AMP) {
            $ref = $this->charRef($quote, true);
            if ($ref !== null) {
                $this->appendAttrCps($ref);
            } else {
                $this->tagPending->attrValue->append('&');
            }
        } elseif ($c === self::NUL) {
            $this->tagPending->attrValue->append(self::REPL_STR);
        } elseif ($c === self::EOF) {
            $this->transition(self::DATA);
        } else {
            $this->tagPending->attrValue->append(self::chr($c));
        }
    }

    /**
     * @param list<int> $cps
     */
    private function appendAttrCps(array $cps): void
    {
        foreach ($cps as $cp) {
            $this->tagPending->attrValue->appendCp($cp);
        }
    }

    private function quirk(): void
    {
        $this->doctypePending->forceQuirks = true;
        $this->emitDoctypePending();
        $this->transition(self::DATA);
    }

    private function bogusDoctype(bool $unconsume): void
    {
        if ($unconsume) {
            $this->unconsume();
        }
        $this->doctypePending->forceQuirks = true;
        $this->transition(self::BOGUS_DOCTYPE);
    }

    private function stepDoctype(): void
    {
        $d = $this->doctypePending;
        switch ($this->state) {
            case self::DOCTYPE:
                $c = $this->cur();
                if (Jsoup::isWs($c)) {
                    $this->advanceTransition(self::BEFORE_DOCTYPE_NAME);
                } elseif ($c === self::EOF) {
                    $this->createDoctypePending();
                    $this->doctypePending->forceQuirks = true;
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } else {
                    $this->transition(self::BEFORE_DOCTYPE_NAME);
                }
                break;
            case self::BEFORE_DOCTYPE_NAME:
                if ($this->matchesAsciiAlpha()) {
                    $this->createDoctypePending();
                    $this->transition(self::DOCTYPE_NAME);
                    return;
                }
                $c = $this->cur();
                if (Jsoup::isWs($c)) {
                    $this->advance();
                } elseif ($c === self::NUL) {
                    $this->createDoctypePending();
                    $this->doctypePending->dtName->append(self::REPL_STR);
                    $this->advanceTransition(self::DOCTYPE_NAME);
                } elseif ($c === self::GT) {
                    $this->createDoctypePending();
                    $this->doctypePending->forceQuirks = true;
                    $this->advance();
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } elseif ($c === self::EOF) {
                    $this->createDoctypePending();
                    $this->doctypePending->forceQuirks = true;
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } else {
                    $this->createDoctypePending();
                    $this->doctypePending->dtName->append(self::chr($c));
                    $this->advanceTransition(self::DOCTYPE_NAME);
                }
                break;
            case self::DOCTYPE_NAME:
                if ($this->matchesAsciiAlpha()) {
                    $d->dtName->append($this->consumeLetterSequence());
                    return;
                }
                $c = $this->consume();
                if ($c === self::GT) {
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } elseif (Jsoup::isWs($c)) {
                    $this->transition(self::AFTER_DOCTYPE_NAME);
                } elseif ($c === self::NUL) {
                    $d->dtName->append(self::REPL_STR);
                } elseif ($c === self::EOF) {
                    $this->quirk();
                } else {
                    $d->dtName->append(self::chr($c));
                }
                break;
            case self::AFTER_DOCTYPE_NAME:
                if ($this->isEmpty()) {
                    $this->quirk();
                } elseif (isset(self::WS[$this->in[$this->pos]])) {
                    $this->advance();
                } elseif ($this->matches(self::GT)) {
                    $this->emitDoctypePending();
                    $this->advanceTransition(self::DATA);
                } elseif ($this->matchConsumeIgnoreCase('PUBLIC')) {
                    $d->pubSys = 'PUBLIC';
                    $this->transition(self::AFTER_DOCTYPE_PUBLIC_KEYWORD);
                } elseif ($this->matchConsumeIgnoreCase('SYSTEM')) {
                    $d->pubSys = 'SYSTEM';
                    $this->transition(self::AFTER_DOCTYPE_SYSTEM_KEYWORD);
                } else {
                    $d->forceQuirks = true;
                    $this->transition(self::BOGUS_DOCTYPE);
                }
                break;
            case self::AFTER_DOCTYPE_PUBLIC_KEYWORD:
                $c = $this->consume();
                if (Jsoup::isWs($c)) {
                    $this->transition(self::BEFORE_DOCTYPE_PUBLIC_ID);
                } elseif ($c === self::DQ) {
                    $this->transition(self::DOCTYPE_PUBLIC_ID_DOUBLE);
                } elseif ($c === self::SQ) {
                    $this->transition(self::DOCTYPE_PUBLIC_ID_SINGLE);
                } elseif ($c === self::GT || $c === self::EOF) {
                    $this->quirk();
                } else {
                    $this->bogusDoctype(true);
                }
                break;
            case self::BEFORE_DOCTYPE_PUBLIC_ID:
                $c = $this->consume();
                if (Jsoup::isWs($c)) {
                    break;
                }
                if ($c === self::DQ) {
                    $this->transition(self::DOCTYPE_PUBLIC_ID_DOUBLE);
                } elseif ($c === self::SQ) {
                    $this->transition(self::DOCTYPE_PUBLIC_ID_SINGLE);
                } elseif ($c === self::GT || $c === self::EOF) {
                    $this->quirk();
                } else {
                    $this->bogusDoctype(true);
                }
                break;
            case self::DOCTYPE_PUBLIC_ID_DOUBLE:
                $this->doctypeId($d->pubId, self::DQ, self::AFTER_DOCTYPE_PUBLIC_ID);
                break;
            case self::DOCTYPE_PUBLIC_ID_SINGLE:
                $this->doctypeId($d->pubId, self::SQ, self::AFTER_DOCTYPE_PUBLIC_ID);
                break;
            case self::AFTER_DOCTYPE_PUBLIC_ID:
                $c = $this->consume();
                if (Jsoup::isWs($c)) {
                    $this->transition(self::BETWEEN_PUB_AND_SYS);
                } elseif ($c === self::GT) {
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } elseif ($c === self::DQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_DOUBLE);
                } elseif ($c === self::SQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_SINGLE);
                } elseif ($c === self::EOF) {
                    $this->quirk();
                } else {
                    $this->bogusDoctype(true);
                }
                break;
            case self::BETWEEN_PUB_AND_SYS:
                $c = $this->consume();
                if (Jsoup::isWs($c)) {
                    break;
                }
                if ($c === self::GT) {
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } elseif ($c === self::DQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_DOUBLE);
                } elseif ($c === self::SQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_SINGLE);
                } elseif ($c === self::EOF) {
                    $this->quirk();
                } else { // 含 '['
                    $this->bogusDoctype(true);
                }
                break;
            case self::AFTER_DOCTYPE_SYSTEM_KEYWORD:
                $c = $this->consume();
                if (Jsoup::isWs($c)) {
                    $this->transition(self::BEFORE_DOCTYPE_SYSTEM_ID);
                } elseif ($c === self::GT || $c === self::EOF) {
                    $this->quirk();
                } elseif ($c === self::DQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_DOUBLE);
                } elseif ($c === self::SQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_SINGLE);
                } else {
                    $this->bogusDoctype(true);
                }
                break;
            case self::BEFORE_DOCTYPE_SYSTEM_ID:
                $c = $this->consume();
                if (Jsoup::isWs($c)) {
                    break;
                }
                if ($c === self::DQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_DOUBLE);
                } elseif ($c === self::SQ) {
                    $this->transition(self::DOCTYPE_SYSTEM_ID_SINGLE);
                } elseif ($c === self::GT || $c === self::EOF) {
                    $this->quirk();
                } else {
                    $this->bogusDoctype(true);
                }
                break;
            case self::DOCTYPE_SYSTEM_ID_DOUBLE:
                $this->doctypeId($d->sysId, self::DQ, self::AFTER_DOCTYPE_SYSTEM_ID);
                break;
            case self::DOCTYPE_SYSTEM_ID_SINGLE:
                $this->doctypeId($d->sysId, self::SQ, self::AFTER_DOCTYPE_SYSTEM_ID);
                break;
            case self::AFTER_DOCTYPE_SYSTEM_ID:
                $c = $this->consume();
                if (Jsoup::isWs($c)) {
                    break;
                }
                if ($c === self::GT) {
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } elseif ($c === self::EOF) {
                    $this->quirk();
                } else { // 含 '['：不强制怪异模式
                    $this->unconsume();
                    $this->transition(self::BOGUS_DOCTYPE);
                }
                break;
            case self::BOGUS_DOCTYPE:
                $c = $this->cur();
                if ($c === self::GT) {
                    $this->advance();
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } elseif ($c === self::EOF) {
                    $this->emitDoctypePending();
                    $this->transition(self::DATA);
                } else {
                    $this->advance();
                }
                break;
            case self::CDATA_SECTION:
                $this->dataBuffer->append($this->consumeNotIn([self::RSQB => true, self::NUL => true]));
                if ($this->cur() === self::NUL) {
                    $this->dataBuffer->append(self::chr($this->consume()));
                    return;
                }
                if ($this->matchConsume(']]>') || $this->isEmpty()) {
                    $tok = new Token(Token::CHAR);
                    $tok->isCData = true;
                    $s = $this->dataBuffer->buf;
                    $tok->data->set($s);
                    $tok->hasNull = str_contains($s, "\0");
                    $this->emitToken($tok);
                    $this->transition(self::DATA);
                } elseif ($this->matches(self::RSQB)) {
                    $this->dataBuffer->append(self::chr($this->consume()));
                }
                break;
        }
    }

    /** 对应 DoctypePublicIdentifier_*、DoctypeSystemIdentifier_* 四个引号状态。 */
    private function doctypeId(Buf $id, int $quote, int $after): void
    {
        $c = $this->consume();
        if ($c === $quote) {
            $this->transition($after);
        } elseif ($c === self::NUL) {
            $id->append(self::REPL_STR);
        } elseif ($c === self::GT || $c === self::EOF) {
            $this->doctypePending->forceQuirks = true;
            $this->emitDoctypePending();
            $this->transition(self::DATA);
        } else {
            $id->append(self::chr($c));
        }
    }
}
