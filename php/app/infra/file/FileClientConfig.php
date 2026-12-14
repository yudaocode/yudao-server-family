<?php

declare(strict_types=1);

namespace app\infra\file;

use app\framework\apilog\JavaText;
use app\framework\exception\ServiceException;
use app\framework\web\IncompleteJsonObject;
use app\framework\web\JavaJson;
use app\framework\web\JsonBigInteger;
use app\framework\web\JsonBody;
use app\framework\web\UrlSpec;

/**
 * 一个文件存储器的配置（Java FileClientConfig 的某个子类）。值为 null、string、int（Integer）或 bool。
 *
 * 写库与响应按 Jackson：先写完整类名 `@class`，再按 Java 字段声明顺序写全部字段（null 也写）。请求里的 `config`
 * （Map）按 hutool `JSONUtil.toBean` 的转换规则转成配置类（未知键与 `@class` 忽略，字段名区分大小写），转换失败
 * （NumberFormatException）按系统异常。用例来自 Java 实跑（tests/fixtures/infra/file/，同 Go testdata）。
 */
final readonly class FileClientConfig
{
    public const int STORAGE_DB = 1;
    public const int STORAGE_LOCAL = 10;
    public const int STORAGE_FTP = 11;
    public const int STORAGE_SFTP = 12;
    public const int STORAGE_S3 = 20;

    private const string CLASS_PREFIX = 'cn.iocoder.yudao.module.infra.framework.file.core.client.';

    /**
     * storage → [完整类名, [字段名 => 类型]]，字段按 Java 声明顺序；类型 string、int（Integer）、bool（Boolean）。
     */
    private const array CLASSES = [
        self::STORAGE_DB => [self::CLASS_PREFIX . 'db.DBFileClientConfig', ['domain' => 'string']],
        self::STORAGE_LOCAL => [self::CLASS_PREFIX . 'local.LocalFileClientConfig', [
            'basePath' => 'string', 'domain' => 'string',
        ]],
        self::STORAGE_FTP => [self::CLASS_PREFIX . 'ftp.FtpFileClientConfig', [
            'basePath' => 'string', 'domain' => 'string', 'host' => 'string', 'port' => 'int',
            'username' => 'string', 'password' => 'string', 'mode' => 'string',
        ]],
        self::STORAGE_SFTP => [self::CLASS_PREFIX . 'sftp.SftpFileClientConfig', [
            'basePath' => 'string', 'domain' => 'string', 'host' => 'string', 'port' => 'int',
            'username' => 'string', 'password' => 'string',
        ]],
        self::STORAGE_S3 => [self::CLASS_PREFIX . 's3.S3FileClientConfig', [
            'endpoint' => 'string', 'domain' => 'string', 'bucket' => 'string', 'accessKey' => 'string',
            'accessSecret' => 'string', 'enablePathStyleAccess' => 'bool', 'enablePublicAccess' => 'bool',
            'region' => 'string',
        ]],
    ];

    /** hutool BooleanUtil.TRUE_SET。 */
    private const array HUTOOL_TRUE = ['true', 'yes', 'y', 't', 'ok', '1', 'on', '是', '对', '真', '對', '√'];

    /**
     * @param array<string, string|int|bool|null> $values 按字段声明顺序
     */
    private function __construct(
        public int $storage,
        public string $className,
        public array $values,
    ) {}

    /**
     * FileConfigServiceImpl#parseClientConfig：请求里的 config 按 storage 的配置类转换并校验。storage 不在
     * FileStorageEnum 里时 Java getByStorage 为 null 后 NPE，按系统异常。
     */
    public static function fromRequest(int $storage, \stdClass $raw): self
    {
        $config = self::fromMap($storage, $raw);
        $violation = $config->violation();
        if ($violation !== null) {
            throw ServiceException::invalidParam($violation);
        }

        return $config;
    }

    /**
     * 只做 hutool JSONUtil.toBean 的转换、不校验（转换失败按系统异常）。
     */
    public static function fromMap(int $storage, \stdClass $raw): self
    {
        if (!isset(self::CLASSES[$storage])) {
            throw new \RuntimeException('未知的文件存储器 ' . $storage);
        }

        return self::convert($storage, $raw);
    }

    /**
     * FileConfigDO.FileClientConfigTypeHandler#parse：按 `@class` 的完整类名取配置类；不认识时兼容老版本包路径，按最后
     * 一个 `.` 之后的类名取；都取不到、或不是 JSON 对象时报错（读取该行的接口按系统异常）。
     */
    public static function fromStored(string $text): self
    {
        try {
            $raw = JsonBody::decode('application/json', $text);
        } catch (\Throwable) {
            throw new \RuntimeException('文件配置 JSON 无法解析');
        }
        if ($raw instanceof IncompleteJsonObject) {
            throw new \RuntimeException('文件配置 JSON 无法解析');
        }
        $type = property_exists($raw, '@class') && is_string($raw->{'@class'}) ? $raw->{'@class'} : '';
        $storage = null;
        foreach (self::CLASSES as $candidate => [$name]) {
            if ($name === $type) {
                $storage = $candidate;
            }
        }
        if ($storage === null) {
            $dot = strrpos($type, '.');
            $simple = $dot === false ? '' : substr($type, $dot + 1);
            foreach (self::CLASSES as $candidate => [$name]) {
                if ($simple !== '' && str_ends_with($name, '.' . $simple)) {
                    $storage = $candidate;
                }
            }
        }
        if ($storage === null) {
            throw new \RuntimeException('文件配置缺少或不认识 FileClientConfig 类型');
        }

        return self::convert($storage, $raw);
    }

    public function string(string $name): ?string
    {
        $value = $this->values[$name] ?? null;

        return is_string($value) ? $value : null;
    }

    public function int(string $name): ?int
    {
        $value = $this->values[$name] ?? null;

        return is_int($value) ? $value : null;
    }

    public function bool(string $name): ?bool
    {
        $value = $this->values[$name] ?? null;

        return is_bool($value) ? $value : null;
    }

    /**
     * Jackson 输出（写库）：`@class` 在前，其余字段按声明顺序，null 照常输出。
     */
    public function toJson(): string
    {
        return JavaJson::encode($this->toArray());
    }

    /**
     * @return array<string, string|int|bool|null>
     */
    public function toArray(): array
    {
        return ['@class' => $this->className] + $this->values;
    }

    /**
     * ValidationUtils#validate 对配置类的校验，返回第一条违规的文案（Hibernate 的违规集合没有固定顺序，这里按字段声明
     * 顺序取第一条，同 Go），全部通过时为 null。@URL 对 null 与空串视为合法。
     */
    public function violation(): ?string
    {
        $notEmpty = fn(string $name, string $message): ?string => ($this->string($name) ?? '') === '' ? $message : null;
        $notNull = fn(string $name, string $message): ?string => ($this->values[$name] ?? null) === null ? $message : null;
        $url = function (string $name, string $message): ?string {
            $value = $this->string($name) ?? '';

            return $value !== '' && !UrlSpec::isValid($value) ? $message : null;
        };
        $checks = match ($this->storage) {
            self::STORAGE_DB => [$notEmpty('domain', 'domain 不能为空'), $url('domain', 'domain 必须是 URL 格式')],
            self::STORAGE_LOCAL => [
                $notEmpty('basePath', '基础路径不能为空'), $notEmpty('domain', 'domain 不能为空'),
                $url('domain', 'domain 必须是 URL 格式'),
            ],
            self::STORAGE_FTP, self::STORAGE_SFTP => [
                $notEmpty('basePath', '基础路径不能为空'), $notEmpty('domain', 'domain 不能为空'),
                $url('domain', 'domain 必须是 URL 格式'), $notEmpty('host', 'host 不能为空'),
                $notNull('port', 'port 不能为空'), $notEmpty('username', '用户名不能为空'),
                $notEmpty('password', '密码不能为空'),
                $this->storage === self::STORAGE_FTP ? $notEmpty('mode', '连接模式不能为空') : null,
            ],
            default => [
                $notNull('endpoint', 'endpoint 不能为空'), $url('domain', 'domain 必须是 URL 格式'),
                $notNull('bucket', 'bucket 不能为空'), $notNull('accessKey', 'accessKey 不能为空'),
                $notNull('accessSecret', 'accessSecret 不能为空'),
                $notNull('enablePathStyleAccess', 'enablePathStyleAccess 不能为空'),
                $notNull('enablePublicAccess', '是否公开访问不能为空'),
                // @AssertTrue isDomainValid：七牛的 endpoint 必须配置 domain
                str_contains($this->string('endpoint') ?? '', 'qiniucs.com') && ($this->string('domain') ?? '') === ''
                    ? 'domain 不能为空' : null,
            ],
        };
        foreach ($checks as $message) {
            if ($message !== null) {
                return $message;
            }
        }

        return null;
    }

    private static function convert(int $storage, \stdClass $raw): self
    {
        [$className, $fields] = self::CLASSES[$storage];
        $values = [];
        foreach ($fields as $name => $type) {
            $value = property_exists($raw, $name) ? $raw->{$name} : null;
            $values[$name] = $value === null ? null : match ($type) {
                'string' => self::convertString($value),
                'int' => self::convertInt($value),
                default => self::convertBool($value),
            };
        }

        return new self($storage, $className, $values);
    }

    /**
     * String：字符串原样；布尔转文本；整数照写（-0 读成 0）；小数先由 Jackson 读成 Double、按 Double#toString 写出，
     * hutool 再读成 BigDecimal、转字符串用 BigDecimal#toString；溢出的 Double 写成 Infinity；对象、数组转紧凑 JSON。
     */
    private static function convertString(mixed $value): string
    {
        return match (true) {
            is_string($value) => $value,
            is_bool($value) => $value ? 'true' : 'false',
            is_int($value) => (string) $value,
            $value instanceof JsonBigInteger => $value->digits,
            is_float($value) => is_infinite($value) ? JavaText::doubleString($value)
                : ($value == 0.0 ? '0.0' : self::bigDecimalString(JavaText::doubleString($value))),
            default => self::compactJson($value),
        };
    }

    /**
     * Java `new BigDecimal(text).toString()`，text 是 Double#toString 的输出：未标度值是去掉小数点的全部数字，标度是
     * 小数位数减去指数；标度不小于 0 且调整指数不小于 -6 时用定点写法，否则写成 `d.dddE±n`。
     */
    public static function bigDecimalString(string $text): string
    {
        $sign = '';
        if (str_starts_with($text, '-')) {
            [$sign, $text] = ['-', substr($text, 1)];
        }
        [$mantissa, $exponentText] = array_pad(explode('E', $text, 2), 2, '');
        $exponent = $exponentText === '' ? 0 : (int) $exponentText;
        [$whole, $fraction] = array_pad(explode('.', $mantissa, 2), 2, '');
        $digits = ltrim($whole . $fraction, '0');
        if ($digits === '') {
            $digits = '0';
        }
        $scale = strlen($fraction) - $exponent;
        $adjusted = strlen($digits) - 1 - $scale;
        if ($scale >= 0 && $adjusted >= -6) {
            if ($scale === 0) {
                return $sign . $digits;
            }
            if (strlen($digits) <= $scale) {
                $digits = str_repeat('0', $scale - strlen($digits) + 1) . $digits;
            }

            return $sign . substr($digits, 0, -$scale) . '.' . substr($digits, -$scale);
        }
        $result = $digits[0] . (strlen($digits) > 1 ? '.' . substr($digits, 1) : '');

        return $sign . $result . ($adjusted >= 0 ? 'E+' . $adjusted : 'E' . $adjusted);
    }

    /**
     * Integer：数字取 int（整数按低 32 位，小数向零截断、越界取边界）；布尔 1/0；字符串 hutool 去空白后为空是 null，
     * `0x` 开头按十六进制，含 e/E 报错，其余先按 Integer#parseInt、再按 DecimalFormat 取开头的数字；对象、数组报错。
     */
    private static function convertInt(mixed $value): ?int
    {
        if (is_bool($value)) {
            return $value ? 1 : 0;
        }
        if (is_int($value)) {
            return self::lowInt32((string) $value);
        }
        if ($value instanceof JsonBigInteger) {
            return self::lowInt32($value->digits);
        }
        if (is_float($value)) {
            return self::javaDoubleToInt($value);
        }
        if (!is_string($value)) {
            throw new \RuntimeException('NumberFormatException');
        }
        $text = self::hutoolTrim($value);
        if ($text === '') {
            return null;
        }
        if (strlen($text) >= 2 && strtolower(substr($text, 0, 2)) === '0x') {
            return self::parseJavaHexInt(substr($text, 2)) ?? throw new \RuntimeException('NumberFormatException');
        }
        if (str_contains($text, 'e') || str_contains($text, 'E')) {
            throw new \RuntimeException('NumberFormatException');
        }

        return UrlSpec::parseJavaInt($text) ?? self::decimalFormatInt($text);
    }

    /**
     * 十进制整数（可带 `-`）的低 32 位按有符号 int 解释（Long / BigInteger#intValue）。
     */
    private static function lowInt32(string $digits): int
    {
        $negative = str_starts_with($digits, '-');
        $low = 0;
        foreach (str_split(ltrim($digits, '+-')) as $digit) {
            $low = ($low * 10 + (int) $digit) % 4294967296;
        }
        if ($negative && $low !== 0) {
            $low = 4294967296 - $low;
        }

        return $low >= 2147483648 ? $low - 4294967296 : $low;
    }

    /**
     * Java `(int) double`：向零截断，越界取边界，NaN 为 0。
     */
    private static function javaDoubleToInt(float $value): int
    {
        return match (true) {
            is_nan($value) => 0,
            $value >= 2147483647.0 => 2147483647,
            $value <= -2147483648.0 => -2147483648,
            default => (int) $value,
        };
    }

    /**
     * Integer.parseInt(text, 16)：可带一个正负号，数字是十六进制（含全角字母数字与 Unicode 十进制数字），超出范围失败。
     */
    private static function parseJavaHexInt(string $text): ?int
    {
        $chars = mb_str_split($text, 1, 'UTF-8');
        $negative = false;
        if ($chars !== [] && ($chars[0] === '+' || $chars[0] === '-')) {
            $negative = $chars[0] === '-';
            array_shift($chars);
        }
        if ($chars === []) {
            return null;
        }
        $value = 0;
        foreach ($chars as $char) {
            $digit = self::javaHexDigit($char);
            if ($digit === null) {
                return null;
            }
            $value = $value * 16 + $digit;
            if ($value > 2147483648) {
                return null;
            }
        }
        $value = $negative ? -$value : $value;

        return $value > 2147483647 ? null : $value;
    }

    private static function javaHexDigit(string $char): ?int
    {
        $digit = UrlSpec::javaDigit($char);
        if ($digit !== null) {
            return $digit;
        }
        $code = mb_ord($char, 'UTF-8');

        return match (true) {
            $code >= 0x61 && $code <= 0x66 => $code - 0x61 + 10,
            $code >= 0x41 && $code <= 0x46 => $code - 0x41 + 10,
            $code >= 0xFF41 && $code <= 0xFF46 => $code - 0xFF41 + 10,
            $code >= 0xFF21 && $code <= 0xFF26 => $code - 0xFF21 + 10,
            default => null,
        };
    }

    /**
     * hutool NumberUtil.parseNumber（NumberFormat.getInstance().parse）后取 intValue：可选的 `-`，数字（可夹 `,` 分组），
     * 可选的 `.` 与小数；只取开头能解析的部分，一个数字都没有时报错。整数且在 long 范围内时按 Long（取低 32 位），
     * 否则按 Double（向零截断、越界取边界）。
     */
    private static function decimalFormatInt(string $text): int
    {
        $chars = mb_str_split($text, 1, 'UTF-8');
        $i = 0;
        $negative = false;
        if (($chars[0] ?? '') === '-') {
            $negative = true;
            $i++;
        }
        $integer = '';
        $fraction = '';
        $digits = 0;
        for ($n = count($chars); $i < $n; $i++) {
            if ($chars[$i] === ',') {
                continue;
            }
            $digit = UrlSpec::javaDigit($chars[$i]);
            if ($digit === null) {
                break;
            }
            $integer .= $digit;
            $digits++;
        }
        if (($chars[$i] ?? '') === '.') {
            for ($i++, $n = count($chars); $i < $n; $i++) {
                $digit = UrlSpec::javaDigit($chars[$i]);
                if ($digit === null) {
                    break;
                }
                $fraction .= $digit;
                $digits++;
            }
        }
        if ($digits === 0) {
            throw new \RuntimeException('NumberFormatException');
        }
        $whole = ltrim($integer, '0');
        $whole = $whole === '' ? '0' : $whole;
        if (trim($fraction, '0') === '' && (strlen($whole) < 19 || (strlen($whole) === 19 && strcmp($whole, '9223372036854775807') <= 0))) {
            return self::lowInt32(($negative ? '-' : '') . $whole);
        }
        $float = (float) ($whole . '.' . $fraction . '0');

        return self::javaDoubleToInt($negative ? -$float : $float);
    }

    /**
     * Boolean：数字非 0 为 true；字符串 hutool 去空白、转小写后在 BooleanUtil 的真值表里为 true，否则 false；对象、数组为 false。
     */
    private static function convertBool(mixed $value): bool
    {
        return match (true) {
            is_bool($value) => $value,
            is_int($value) => $value !== 0,
            is_float($value) => $value != 0.0,
            $value instanceof JsonBigInteger => trim($value->digits, '-0') !== '',
            is_string($value) => in_array(mb_strtolower(self::hutoolTrim($value), 'UTF-8'), self::HUTOOL_TRUE, true),
            default => false,
        };
    }

    /**
     * hutool StrUtil.trim：去掉首尾的空白字符（CharUtil.isBlankChar：Character.isWhitespace、isSpaceChar，以及 U+FEFF、
     * U+202A、U+0000、U+3164、U+2800、U+200C、U+180E）。
     */
    private static function hutoolTrim(string $text): string
    {
        $blank = '[\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Zs}\p{Zl}\p{Zp}\x{FEFF}\x{202A}\x{0000}\x{3164}\x{2800}\x{200C}\x{180E}]';
        $trimmed = preg_replace('/^' . $blank . '+|' . $blank . '+\z/u', '', $text);

        return $trimmed ?? $text;
    }

    /**
     * 字符串字段收到对象、数组时的紧凑 JSON（同 Go 实现：数字照写、不做 Long 转字符串，超出 64 位的整数写原文）。
     */
    private static function compactJson(mixed $value): string
    {
        $flags = JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_PRESERVE_ZERO_FRACTION | JSON_THROW_ON_ERROR;
        if ($value instanceof JsonBigInteger) {
            return $value->digits;
        }
        if ($value instanceof \stdClass) {
            $parts = [];
            foreach (get_object_vars($value) as $key => $item) {
                $parts[] = json_encode((string) $key, $flags) . ':' . self::compactJson($item);
            }

            return '{' . implode(',', $parts) . '}';
        }
        if (is_array($value)) {
            return '[' . implode(',', array_map(self::compactJson(...), $value)) . ']';
        }

        return json_encode($value, $flags);
    }
}
