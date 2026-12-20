<?php

declare(strict_types=1);

namespace app\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\json\JsonBody;
use app\framework\web\LocalDate;

/**
 * Servlet 参数表：自己解析原始 QUERY_STRING 与 application/x-www-form-urlencoded 请求体。
 *
 * 不用 $_GET / $_POST 及以它们为来源的框架取参：PHP 会把参数名里的点号和空格改成下划线（`a.b` 变成 `a_b`），
 * Vue3 qs `allowDots` 发出的点号写法就丢了（php/AGENTS.md 第 4 节）。参数名原样保留（含 `ids[0]` 这类下标），
 * 同名参数按出现顺序收集，`+` 解码为空格（Tomcat Parameters#processParameters）。
 */
final class Params
{
    /** 参数个数上限（Tomcat Connector maxParameterCount 默认 1000）。 */
    public const int MAX_PARAMETERS = 1000;

    /** 表单体上限（Tomcat maxPostSize 默认 2 MiB）。 */
    public const int MAX_FORM_BYTES = 2 * 1024 * 1024;

    /**
     * @param array<string, list<string>> $values 参数名 → 按出现顺序的取值
     */
    public function __construct(private readonly array $values) {}

    /**
     * 解析 `a=1&b=2&a=3` 形式的文本。超过参数个数上限时多出的参数丢弃（Tomcat 记日志后忽略）。
     */
    public static function parse(string $text): self
    {
        $values = [];
        $count = 0;
        if ($text === '') {
            return new self([]);
        }
        foreach (explode('&', $text) as $pair) {
            if ($pair === '') {
                continue;
            }
            if (++$count > self::MAX_PARAMETERS) {
                break;
            }
            $index = strpos($pair, '=');
            $name = urldecode($index === false ? $pair : substr($pair, 0, $index));
            $value = $index === false ? '' : urldecode(substr($pair, $index + 1));
            if ($name === '') {
                continue;
            }
            $values[$name][] = $value;
        }

        return new self($values);
    }

    /**
     * 查询串在前、请求体参数在后合并（Servlet getParameterValues 的顺序）。
     */
    public function merge(self $other): self
    {
        $values = $this->values;
        foreach ($other->values as $name => $items) {
            foreach ($items as $item) {
                $values[$name][] = $item;
            }
        }

        return new self($values);
    }

    public function has(string $name): bool
    {
        return isset($this->values[$name]);
    }

    /**
     * 第一个取值（Servlet getParameter），没有时为 null。
     */
    public function first(string $name): ?string
    {
        return $this->values[$name][0] ?? null;
    }

    /**
     * @return list<string>
     */
    public function all(string $name): array
    {
        return $this->values[$name] ?? [];
    }

    /**
     * @return array<string, list<string>>
     */
    public function toArray(): array
    {
        return $this->values;
    }

    /**
     * `@RequestParam String`（必填）：`name` 不存在时回退 `name[]`（requestValues）；都没有报「请求参数缺失:名」；多个
     * 同名值按 Spring 以逗号连接。
     */
    public function requiredString(string $name): string
    {
        $values = $this->requestValues($name);
        if ($values === []) {
            throw ServiceException::missingParam($name);
        }

        return implode(',', $values);
    }

    /**
     * `@RequestParam(required = false) String`：`name` 不存在时回退 `name[]`；都没有为 null。
     */
    public function optionalString(string $name): ?string
    {
        $values = $this->requestValues($name);

        return $values === [] ? null : implode(',', $values);
    }

    /**
     * `@RequestParam(defaultValue = …) String`：缺参或空串取默认值。
     */
    public function stringOrDefault(string $name, string $default): string
    {
        $value = $this->optionalString($name);

        return ($value === null || $value === '') ? $default : $value;
    }

    /**
     * `@RequestParam` 取值：`name` 完全不存在时回退读取 `name[]`（Spring 6.2
     * RequestParamMethodArgumentResolver#resolveName），两者都有时只用 `name`。
     *
     * @return list<string>
     */
    public function requestValues(string $name): array
    {
        return $this->values[$name] ?? $this->values[$name . '[]'] ?? [];
    }

    /**
     * `@RequestParam Long`（必填）：去掉全部空白后为空视同缺失（报「请求参数缺失:名」）；类型错误按 Spring
     * MethodArgumentTypeMismatchException 的文案。
     */
    public function requiredLong(string $name): int
    {
        $value = $this->optionalLong($name);
        if ($value === null) {
            throw ServiceException::missingParam($name);
        }

        return $value;
    }

    /**
     * `@RequestParam(required = false) Long`：多个值时取第一个；第一个转换失败时 Spring 回退为把 `String[]` 用 `,`
     * 连接后整体转换，报错文案按连接后的值。
     */
    public function optionalLong(string $name): ?int
    {
        $values = $this->requestValues($name);
        if ($values === []) {
            return null;
        }
        $trimmed = SpringNumbers::trimAllWhitespace($values[0]);
        if ($trimmed === '') {
            return null;
        }
        $value = SpringNumbers::parseInteger($trimmed, 64);
        if ($value !== null) {
            return $value;
        }
        if (count($values) === 1) {
            throw self::paramMismatch($name, 'java.lang.String', 'java.lang.Long', SpringNumbers::numberError($trimmed));
        }

        throw self::paramMismatch(
            $name,
            'java.lang.String[]',
            'java.lang.Long',
            SpringNumbers::numberError(SpringNumbers::trimAllWhitespace(implode(',', $values))),
        );
    }

    /**
     * `@RequestParam Integer`（必填）：规则同 requiredLong，范围是 int。
     */
    public function requiredInt(string $name): int
    {
        $values = $this->requestValues($name);
        $value = $values === [] ? null : self::convertInt($name, $values);
        if ($value === null) {
            throw ServiceException::missingParam($name);
        }

        return $value;
    }

    /**
     * `@RequestParam(required = false) Integer`。
     */
    public function optionalInt(string $name): ?int
    {
        $values = $this->requestValues($name);

        return $values === [] ? null : self::convertInt($name, $values);
    }

    /**
     * `@RequestParam(defaultValue = …) Integer`（Spring 6.2.19 实跑，同 Go `DefaultInt`）：转换得到 null 时套用默认值。
     * 缺参、只有一个值且去掉全部空白后为空、多个值且第一个是字面空串时取默认值；多个值且第一个只有空白时回退到逗号
     * 拼接后的整串转换（报 String[] 类型错误）；其余同 requiredInt。
     */
    public function intOrDefault(string $name, int $default): int
    {
        $values = $this->requestValues($name);
        if ($values === [] || (count($values) > 1 && $values[0] === '')) {
            return $default;
        }
        if (count($values) > 1 && SpringNumbers::trimAllWhitespace($values[0]) === '') {
            throw self::paramMismatch(
                $name,
                'java.lang.String[]',
                'java.lang.Integer',
                SpringNumbers::numberError(SpringNumbers::trimAllWhitespace(implode(',', $values))),
            );
        }

        return self::convertInt($name, $values) ?? $default;
    }

    /**
     * `@RequestParam(required = false) Boolean`：去空白后为空视同缺失；失败时按 CustomBooleanEditor 的文案（原值不去空白，
     * 多个值用 `,` 连接）。
     */
    public function optionalBool(string $name): ?bool
    {
        $values = $this->requestValues($name);
        if ($values === []) {
            return null;
        }
        try {
            return SpringNumbers::parseBool($values[0]);
        } catch (\InvalidArgumentException) {
            throw self::paramMismatch(
                $name,
                count($values) > 1 ? 'java.lang.String[]' : 'java.lang.String',
                'java.lang.Boolean',
                'Invalid boolean value [' . implode(',', $values) . ']',
            );
        }
    }

    /**
     * `@RequestParam List<Long>`：单个值按 `,` 拆分，多个值逐个转换；各段去掉全部空白后为空时是 null 成员。单个值为空串
     * （`ids=`）时是空集合。转换失败的文案按 Spring 6.2.19 实测（Go 已核对）：单个值报整个值，多个值报失败的那一个。
     */
    public function requiredLongList(string $name): LongList
    {
        $values = $this->requestValues($name);
        if ($values === []) {
            throw ServiceException::missingParam($name);
        }
        $single = count($values) === 1;
        $parts = $single ? ($values[0] === '' ? [] : explode(',', $values[0])) : $values;
        $result = [];
        $nullAt = -1;
        foreach ($parts as $part) {
            $trimmed = SpringNumbers::trimAllWhitespace($part);
            if ($trimmed === '') {
                if ($nullAt < 0) {
                    $nullAt = count($result);
                }
                continue;
            }
            $value = SpringNumbers::parseInteger($trimmed, 64);
            if ($value === null) {
                $failed = SpringNumbers::trimAllWhitespace($single ? $values[0] : $part);

                throw self::paramMismatch(
                    $name,
                    $single ? 'java.lang.String' : 'java.lang.String[]',
                    'java.util.List',
                    SpringNumbers::numberError($failed),
                );
            }
            $result[] = $value;
        }

        return new LongList($result, $nullAt);
    }

    /**
     * `@RequestParam List<String>`（同 Go `RequiredStringList`）：单个值按 `,` 拆分后各段按 Java String#trim 去掉首尾
     * 空白（StringToCollectionConverter），空串得到空集合；多个值逐个原样保留（ArrayToCollectionConverter）。缺参报
     * 「请求参数缺失:名」。
     *
     * @return list<string>
     */
    public function requiredStringList(string $name): array
    {
        $values = $this->requestValues($name);
        if ($values === []) {
            throw ServiceException::missingParam($name);
        }
        if (count($values) > 1) {
            return $values;
        }
        if ($values[0] === '') {
            return [];
        }

        return array_map(static fn(string $part): string => trim($part, "\x00..\x20"), explode(',', $values[0]));
    }

    /**
     * 查询对象的 String 字段（Spring 数据绑定）：不存在为 null；多个值用 `,` 连接；空串原样保留。
     */
    public function propString(string $name): ?string
    {
        $values = $this->requestValues($name);

        return $values === [] ? null : implode(',', $values);
    }

    /**
     * 查询对象的 Integer / Long 字段：去掉全部空白后为空按 null；类型不匹配报「请求参数不正确:Failed to convert ...」。
     */
    public function propInteger(string $name, int $bits): ?int
    {
        $values = $this->requestValues($name);
        if ($values === []) {
            return null;
        }
        $trimmed = SpringNumbers::trimAllWhitespace($values[0]);
        if ($trimmed === '') {
            return null;
        }
        $value = SpringNumbers::parseInteger($trimmed, $bits);
        if ($value === null) {
            throw self::propertyMismatch($name, $bits === 32 ? 'java.lang.Integer' : 'java.lang.Long', $trimmed);
        }

        return $value;
    }

    /**
     * 查询对象的 Boolean 字段。
     */
    public function propBool(string $name): ?bool
    {
        $values = $this->requestValues($name);
        if ($values === []) {
            return null;
        }
        try {
            return SpringNumbers::parseBool($values[0]);
        } catch (\InvalidArgumentException) {
            throw self::propertyMismatch($name, 'java.lang.Boolean', trim($values[0]));
        }
    }

    /**
     * 查询对象的单个 `LocalDateTime` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，Spring 6.2.19 DataBinder）：
     * 不存在、或全是 `Character.isWhitespace` 的空白（含全角空格，不含不间断空格与 U+FEFF）按 null；有文本时不去首尾空白，
     * 带空白的按类型错误；多个值取第一个；格式规则同 parseDateTime。错误信息里的注解按字段声明顺序列出
     * （唯一调用方任务日志分页的 beginTime、endTime 先 `@DateTimeFormat` 后 `@Schema`）。
     */
    public function propTime(string $name, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        $values = $this->requestValues($name);
        if ($values === [] || SpringNumbers::trimAllWhitespace($values[0]) === '') {
            return null;
        }
        $parsed = self::parseDateTime($values[0], $zone);
        if ($parsed === null) {
            throw ServiceException::invalidParam("Failed to convert property value of type 'java.lang.String' to required "
                . "type 'java.time.LocalDateTime' for property '" . $name . "'; Failed to convert from type "
                . '[java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat '
                . '@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDateTime] for value [' . $values[0] . ']');
        }

        return $parsed;
    }

    /**
     * 查询对象的 `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）：支持 Vue3 qs 的
     * `name[下标]`、重复的 `name`，以及单个值里用 `,` 分隔；按显式配置的时区解析，格式不对时回退 ISO
     * `LocalDateTime.parse`。Spring 绑定时转换数组的每一项（任一项格式不对都是绑定错误 400），Mapper 只用前两项，
     * 所以返回前两项，两端都可能为 null。
     *
     * @return array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}
     */
    public function propTimeRange(string $name, \DateTimeZone $zone): array
    {
        $result = [null, null];
        foreach ($this->rangeTexts($name) as $index => $text) {
            if (trim($text) === '') {
                continue;
            }
            $text = trim($text);
            $parsed = self::parseDateTime($text, $zone);
            if ($parsed === null) {
                throw ServiceException::invalidParam("Failed to convert property value of type 'java.lang.String[]' to required "
                    . "type 'java.time.LocalDateTime[]' for property '" . $name . "'; Failed to convert from type "
                    . '[java.lang.String] to type [@org.springframework.format.annotation.DateTimeFormat '
                    . 'java.time.LocalDateTime] for value [' . $text . ']');
            }
            if ($index === 0 || $index === 1) {
                $result[$index] = $parsed;
            }
        }

        return $result;
    }

    /**
     * 查询对象的单个 `LocalDate` 字段（代码生成非 BETWEEN 条件，`@Schema`、不带 `@DateTimeFormat`），照固定 Java 9be291b8 生成的
     * PageReqVO 经 Spring MVC 实测（php/AGENTS.md 第 13 节「代码生成」）：
     *
     * - 参数名带下标（`name[0]`、`name[x]`，`name[]` 除外）：BeanWrapper 要按下标自动扩展这个属性，LocalDate 没有无参构造器，
     *   抛 NullValueInNestedPathException，系统异常（与普通写法同时出现也是）。不能当作没传、返回全表。
     * - `name`（不存在时回退 `name[]`）有多个值时只转换第一个（ArrayToObjectConverter），其后的值不看；第一个是空白时为 null。
     * - 文本不去首尾空白，按 ISO `LocalDate.parse` 严格解析，只接受 `yyyy-MM-dd`；失败时来源类型是 `java.lang.String`（一个值）
     *   或 `java.lang.String[]`（多个值），目标类型带字段上的 `@Schema` 注解。
     *
     * Spring 默认格式化器先按请求区域的 SHORT 日期样式解析、失败才回退 ISO，区域样式的写法（如 en-US 的 `1/2/00`）这里不支持。
     */
    public function propDate(string $name): ?LocalDate
    {
        if ($this->indexedKeys($name) !== []) {
            throw new \RuntimeException("Invalid property '" . $name . "': Could not instantiate property type [java.time.LocalDate] "
                . 'to auto-grow nested property path');
        }
        $values = $this->requestValues($name);
        if ($values === [] || SpringNumbers::trimAllWhitespace($values[0]) === '') {
            return null;
        }

        return LocalDate::parse($values[0]) ?? throw ServiceException::invalidParam('Failed to convert property value of type '
            . (count($values) > 1 ? "'java.lang.String[]'" : "'java.lang.String'") . " to required type 'java.time.LocalDate' for "
            . "property '" . $name . "'; Failed to convert from type [java.lang.String] to type "
            . '[@io.swagger.v3.oas.annotations.media.Schema java.time.LocalDate] for value [' . $values[0] . ']');
    }

    /**
     * 查询对象的 `LocalDate[]` 字段（代码生成 BETWEEN 条件，`@Schema`、`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`），
     * 照固定 Java 9be291b8 生成的 PageReqVO 经 Spring MVC 实测。每一项先按该格式严格解析、只留日期，失败时照 Spring
     * TemporalAccessorParser 回退 ISO `LocalDate.parse`，所以纯日期与空格分隔的日期时间可以，`T` 分隔的写法按类型错误；
     * 空白项为 null。
     *
     * - `name`（不存在时回退 `name[]`）只有一个值：按 `,` 拆分、每项去首尾空白（StringToArrayConverter）；任一项失败时来源类型
     *   是 `java.lang.String`，值是整个原文。
     * - 多个值：逐项转换、不去空白；失败时来源类型是 `java.lang.String[]`，值是出错的那一项。
     * - `name[下标]`：设置数组的该项（不足时扩展），不去空白；失败时属性名带下标，目标类型带字段上的两个注解。下标不是
     *   Integer.parseInt 能解析的数、为负或不小于 256（DataBinder 的 autoGrowCollectionLimit）时，BeanWrapper 抛
     *   InvalidPropertyException，系统异常（与别的参数的先后、别的绑定错误都无关）。
     *
     * 应用顺序不看参数在请求里出现的先后，照 Spring（ServletRequestParameterPropertyValues 按参数名排序，WebDataBinder
     * 把没有 `name` 时的 `name[]` 改名后排到最后）：`name` 先整体设置，再按参数名的字典序设置各个下标；回退的 `name[]` 在下标
     * 之后整体替换，`name` 存在时 `name[]` 不用。转换失败在这个顺序上的第一个报出（固定 Java 9be291b8 生成的 PageReqVO 经
     * Spring MVC 实测，`tests/fixtures/framework/web/date_query/java_9be291b8_mixed.tsv`）。
     *
     * 任一项失败都是绑定错误 400；Mapper 只用前两项，所以返回前两项，两端都可能为 null。
     *
     * @return array{0: ?LocalDate, 1: ?LocalDate}
     */
    public function propDateRange(string $name): array
    {
        $indexed = $this->indexedKeys($name);
        foreach ($indexed as $key => $index) {
            if ($index < 0) {
                throw new \RuntimeException("Invalid property '" . $key . "': invalid array index");
            }
        }
        uksort($indexed, strcmp(...));
        $hasPlain = isset($this->values[$name]);
        $plain = $this->values[$hasPlain ? $name : $name . '[]'] ?? null;
        /** @var array<int, ?LocalDate> $dates */
        $dates = $hasPlain && $plain !== null ? $this->plainDates($name, $plain) : [];
        foreach ($indexed as $key => $index) {
            $text = $this->values[$key][0];
            $date = self::rangeDate($text);
            if ($date === false) {
                throw self::dateRangeMismatch(
                    'java.lang.String',
                    'java.time.LocalDate',
                    $key,
                    '@io.swagger.v3.oas.annotations.media.Schema @org.springframework.format.annotation.DateTimeFormat java.time.LocalDate',
                    $text,
                );
            }
            $dates[$index] = $date;
        }
        if (!$hasPlain && $plain !== null) {
            $dates = $this->plainDates($name, $plain);
        }

        return [$dates[0] ?? null, $dates[1] ?? null];
    }

    /**
     * propDateRange 不带下标的写法（`name` 或回退的 `name[]`）整体设置的数组。
     *
     * @param list<string> $items
     * @return array<int, ?LocalDate>
     */
    private function plainDates(string $name, array $items): array
    {
        $single = count($items) === 1;
        $dates = [];
        foreach ($single ? array_map('trim', explode(',', $items[0])) : $items as $position => $text) {
            $date = self::rangeDate($text);
            if ($date === false) {
                throw self::dateRangeMismatch(
                    $single ? 'java.lang.String' : 'java.lang.String[]',
                    'java.time.LocalDate[]',
                    $name,
                    'java.time.LocalDate',
                    $single ? $items[0] : $text,
                );
            }
            $dates[$position] = $date;
        }

        return $dates;
    }

    /**
     * BETWEEN 日期的一项：空白为 null，转换失败为 false。
     */
    private static function rangeDate(string $text): LocalDate|false|null
    {
        if (SpringNumbers::trimAllWhitespace($text) === '') {
            return null;
        }
        $parsed = self::parsePattern($text, new \DateTimeZone('UTC'));

        return $parsed !== null
            ? LocalDate::of((int) $parsed->format('Y'), (int) $parsed->format('n'), (int) $parsed->format('j'))
            : LocalDate::parse($text) ?? false;
    }

    private static function dateRangeMismatch(string $from, string $required, string $property, string $target, string $value): ServiceException
    {
        return ServiceException::invalidParam("Failed to convert property value of type '" . $from . "' to required type '" . $required
            . "' for property '" . $property . "'; Failed to convert from type [java.lang.String] to type [" . $target . '] for value ['
            . $value . ']');
    }

    /**
     * 参数名里该字段带下标的写法（`name[0]`、`name[x]`，不含 `name[]`）：参数名 → 数组下标。下标照 Integer.parseInt
     * （可带 `+`、`-` 号与前导零），不是这样的整数、为负或不小于 256（DataBinder 默认的 autoGrowCollectionLimit）时为 -1。
     *
     * @return array<string, int>
     */
    private function indexedKeys(string $name): array
    {
        $keys = [];
        foreach ($this->values as $key => $items) {
            if (str_starts_with($key, $name . '[') && preg_match('/^\[([^\]]+)\]\z/', substr($key, strlen($name)), $m) === 1) {
                $keys[$key] = -1;
                if (preg_match('/^([+-]?)0*(\d{1,3})\z/', $m[1], $n) === 1) {
                    $index = (int) $n[2];
                    $keys[$key] = $index === 0 || ($n[1] !== '-' && $index < 256) ? $index : -1;
                }
            }
        }

        return $keys;
    }

    /**
     * `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`（严格），失败时照 Spring 6.2.19 TemporalAccessorParser 回退
     * `LocalDateTime.parse`（ISO_LOCAL_DATE_TIME，STRICT）：`yyyy-MM-ddTHH:mm[:ss[.0~9 位小数]]`，`T` 不区分大小写，
     * 小数点后可以没有数字，不带偏移与区域。年份只支持 4 位；小数超过微秒时按微秒四舍五入（同 JsonBody::parseIsoDateTime，
     * 照 JDBC 驱动写参数时的舍入）。
     */
    public static function parseDateTime(string $text, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        $parsed = self::parsePattern($text, $zone);
        if ($parsed !== null) {
            return $parsed;
        }
        if (preg_match('/^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}(?::\d{2}(?:\.\d{0,9})?)?\z/', $text) !== 1) {
            return null;
        }

        return JsonBody::parseIsoDateTime($text, $zone);
    }

    /**
     * 只按 `yyyy-MM-dd HH:mm:ss` 严格解析（不回退 ISO）。
     */
    private static function parsePattern(string $text, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        $parsed = \DateTimeImmutable::createFromFormat('!Y-m-d H:i:s', $text, $zone);
        $errors = \DateTimeImmutable::getLastErrors();

        return $parsed !== false && ($errors === false || ($errors['warning_count'] === 0 && $errors['error_count'] === 0))
            ? $parsed
            : null;
    }

    /**
     * 数组字段的各项文本：Vue3 qs 的 `name[下标]` 优先（按下标排序），否则取重复的 `name`，只有一个值时按 `,` 拆分。
     *
     * @return array<int, string>
     */
    private function rangeTexts(string $name): array
    {
        $texts = [];
        $prefix = $name . '[';
        foreach ($this->values as $key => $items) {
            if (str_starts_with($key, $prefix) && preg_match('/^\[(\d+)\]\z/', substr($key, strlen($name)), $m) === 1) {
                $texts[(int) $m[1]] = $items[0];
            }
        }
        if ($texts !== []) {
            ksort($texts);

            return $texts;
        }
        $texts = $this->requestValues($name);

        return count($texts) === 1 ? explode(',', $texts[0]) : $texts;
    }

    /**
     * @param list<string> $values
     */
    private static function convertInt(string $name, array $values): ?int
    {
        $trimmed = SpringNumbers::trimAllWhitespace($values[0]);
        if ($trimmed === '') {
            return null;
        }
        $value = SpringNumbers::parseInteger($trimmed, 32);
        if ($value !== null) {
            return $value;
        }
        if (count($values) === 1) {
            throw self::paramMismatch($name, 'java.lang.String', 'java.lang.Integer', SpringNumbers::numberError($trimmed));
        }

        throw self::paramMismatch(
            $name,
            'java.lang.String[]',
            'java.lang.Integer',
            SpringNumbers::numberError(SpringNumbers::trimAllWhitespace(implode(',', $values))),
        );
    }

    /**
     * `@RequestParam` 转换失败（MethodArgumentTypeMismatchException）。
     */
    private static function paramMismatch(string $name, string $sourceType, string $requiredType, string $detail): ServiceException
    {
        return ServiceException::typeMismatch("Method parameter '" . $name . "': Failed to convert value of type '"
            . $sourceType . "' to required type '" . $requiredType . "'; " . $detail);
    }

    /**
     * 查询对象字段类型不匹配（Spring BindException → 请求参数不正确:{默认文案}）。
     */
    private static function propertyMismatch(string $property, string $javaType, string $value): ServiceException
    {
        return ServiceException::invalidParam("Failed to convert property value of type 'java.lang.String' to required type '"
            . $javaType . "' for property '" . $property . "'; For input string: \"" . $value . '"');
    }
}
