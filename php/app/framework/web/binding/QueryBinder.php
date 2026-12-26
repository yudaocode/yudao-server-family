<?php

declare(strict_types=1);

namespace app\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\HttpRequest;
use app\framework\web\LocalDate;
use app\framework\web\PageParam;

/**
 * 绑定 GET 查询对象（Spring 6.2.19 `@ModelAttribute` 数据绑定，ServletRequestDataBinder）：先逐个做类型转换并收集错误，
 * 再做 `@Valid` 校验。同 Node `framework/web/binding/request-params.ts` 的 QueryBinder（逐条与 Spring 实跑对照的探针见
 * `tests/fixtures/framework/web/time_range/`）。
 *
 * 字段取值（WebDataBinder#doBind 依次 checkFieldDefaults、checkFieldMarkers、adaptEmptyArrayIndices，三步都只在还没有精确
 * 名字 `name` 时生效）：有 `name` 时取它；否则 `!name` 的值作为 `name` 追加在最后；仍没有时 `_name` 让字段取空值（Boolean 为
 * false、数组为空数组、其余为 null）；都没有时 `name[]` 改名为 `name` 追加在最后。前一步生效后，后面的写法被丢弃。
 *
 * 绑定错误的先后：ServletRequestParameterPropertyValues 按参数名排序（TreeMap），多个字段转换失败时取参数名最小的一个；
 * 追加在最后的属性（没有同名参数的文件部件、`!name`、`name[]` 依次各一批）的错误排在全部按名字排序的错误之后，先按批次、再按名字。没有转换
 * 错误时才看校验错误（BindException#getFieldError 取第一个）。BeanWrapper 抛出的属性路径异常（下标不是整数、越界、嵌套
 * 路径）不是绑定错误，当场按系统异常抛出。
 *
 * 类型错误文案里的目标类型带字段上的注解（TypeDescriptor#toString 按声明顺序）：代码生成 pageReqVO.vm 与多数手写分页 VO
 * 先 `@Schema` 后 `@DateTimeFormat`（SCHEMA_FIRST，默认），部分手写 VO 相反（FORMAT_FIRST），由调用方按 Java 的 VO 传入
 * （e2e/support/fixtures/hand_datetime_java_probe.tsv 逐个 VO 实跑）。
 */
final class QueryBinder
{
    public const string SCHEMA = 'io.swagger.v3.oas.annotations.media.Schema';
    public const string DATE_TIME_FORMAT = 'org.springframework.format.annotation.DateTimeFormat';

    /** 先 `@Schema` 后 `@DateTimeFormat`。 */
    public const array SCHEMA_FIRST = [self::SCHEMA, self::DATE_TIME_FORMAT];

    /** 先 `@DateTimeFormat` 后 `@Schema`。 */
    public const array FORMAT_FIRST = [self::DATE_TIME_FORMAT, self::SCHEMA];

    /** DataBinder 的 autoGrowCollectionLimit：下标写法的数组最多扩到 256 项。 */
    private const int AUTO_GROW_COLLECTION_LIMIT = 256;

    private const string LOCAL_DATE_TIME = 'java.time.LocalDateTime';
    private const string LOCAL_DATE = 'java.time.LocalDate';

    /** 字段取值的来源：按参数名排序的位置、没有同名参数的文件部件、`!name`、`_name`、`name[]`。 */
    private const int NAMED = -1;
    private const int UPLOADED = 0;
    private const int DEFAULTED = 1;
    private const int MARKED = 2;
    private const int ADAPTED = 3;

    /** @var array<string, ServiceException> 参数名 → 第一条绑定错误 */
    private array $errors = [];

    /** @var array<string, array{int, ServiceException}> 追加在最后的属性 → [批次, 绑定错误] */
    private array $lateErrors = [];

    /** @var list<\Closure(): void> */
    private array $validations = [];

    public function __construct(
        private readonly Params $params,
        private readonly \DateTimeZone $zone,
    ) {}

    public static function of(HttpRequest $request, \DateTimeZone $zone): self
    {
        return new self($request->parameters(), $zone);
    }

    /**
     * String 字段：不存在为 null；多个值用 `,` 连接；空串原样保留。
     */
    public function string(string $name): ?string
    {
        $values = $this->field($name)[0];

        return $values === [] ? null : implode(',', $values);
    }

    /**
     * multipart 表单里的 String 字段：有同名文件部件时文件覆盖文本（WebDataBinder#bindMultipart），转不成 String，报类型错误；
     * 多个文件时来源是 ArrayList，目标类型带字段上的 `@Schema`。
     */
    public function formString(string $name, ?MultipartForm $form): ?string
    {
        $count = $form?->countFiles($name) ?? 0;
        if ($count === 0) {
            return $this->string($name);
        }
        $source = $count === 1 ? UploadedFile::JAVA_TYPE : 'java.util.ArrayList';
        $types = "value of type '" . $source . "' to required type 'java.lang.String' for property '" . $name . "'";
        $this->record($name, ServiceException::invalidParam('Failed to convert property ' . $types . '; ' . ($count === 1
            ? 'Cannot convert ' . $types . ': no matching editors or conversion strategy found'
            : 'Failed to convert from type [java.util.ArrayList<?>] to type [' . self::annotated([self::SCHEMA], 'java.lang.String')
                . '] for value [[...]]')), $this->params->has($name) ? self::NAMED : self::UPLOADED);

        return null;
    }

    public function int(string $name): ?int
    {
        return $this->number($name, 32, 'java.lang.Integer');
    }

    public function long(string $name): ?int
    {
        return $this->number($name, 64, 'java.lang.Long');
    }

    /**
     * Boolean 字段：先经 ConversionService（多个值取第一个，StringToBooleanConverter 去首尾空白，空为 null）；失败时回退
     * CustomBooleanEditor，文案回显原值（多个值逗号连接，不去空白）。`_name` 时为 false（WebDataBinder#getEmptyValue）。
     */
    public function bool(string $name): ?bool
    {
        [$values, $rank] = $this->field($name);
        if ($values === []) {
            return $rank === self::MARKED ? false : null;
        }
        try {
            return SpringNumbers::parseBool($values[0]);
        } catch (\InvalidArgumentException) {
            $this->record($name, ServiceException::invalidParam("Failed to convert property value of type '" . self::sourceType($values)
                . "' to required type 'java.lang.Boolean' for property '" . $name . "'; Invalid boolean value [" . implode(',', $values) . ']'), $rank);

            return null;
        }
    }

    /**
     * MultipartFile 字段：有同名文件部件时取第一个，与文本部件的先后无关（WebDataBinder#bindMultipart 覆盖同名参数）；
     * 只有查询串或文本部件里的参数时，String 转不成 MultipartFile，报类型错误。
     */
    public function file(string $name, ?MultipartForm $form): ?UploadedFile
    {
        $file = $form?->file($name);
        if ($file !== null) {
            return $file;
        }
        [$values, $rank] = $this->field($name);
        if ($values !== []) {
            $types = "value of type '" . self::sourceType($values) . "' to required type 'org.springframework.web.multipart.MultipartFile' for property '" . $name . "'";
            $this->record($name, ServiceException::invalidParam('Failed to convert property ' . $types . '; Cannot convert ' . $types
                . ': no matching editors or conversion strategy found'), $rank);
        }

        return null;
    }

    /**
     * 单个 `LocalDateTime` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）：多个值只转换第一个
     * （ArrayToObjectConverter）；没有文本时为 null（StringUtils#hasText）；有文本时不去首尾空白，格式不对时回退 ISO，仍失败时
     * 报类型错误（单值的来源类型为 String，多值为 String[]），目标类型带注解。
     *
     * @param list<string> $annotations 字段上的注解（全名，按声明顺序）
     */
    public function time(string $name, array $annotations = self::SCHEMA_FIRST): ?\DateTimeImmutable
    {
        $this->rejectIndexedScalar($name, self::LOCAL_DATE_TIME);
        [$values, $rank] = $this->field($name);
        if ($values === []) {
            return null;
        }
        $value = $this->convertDateTime($values[0]);
        if ($value === false) {
            $this->record($name, self::elementMismatch($name, $values, self::LOCAL_DATE_TIME, $annotations), $rank);

            return null;
        }

        return $value;
    }

    /**
     * 单个不带 `@DateTimeFormat` 的 `LocalDate` 字段（代码生成 pageReqVO.vm 非 BETWEEN 条件的 DATE 列，带 `@Schema`）：只按 ISO
     * `LocalDate.parse`（`yyyy-MM-dd`），不去首尾空白；多个值取第一个；没有文本为 null；`name[下标]` 写法因 LocalDate 无法
     * 自动扩展而抛系统异常（与普通写法同时出现也是）。Spring 默认格式化器先按请求区域的 SHORT 日期样式解析，区域样式的写法
     * （如 en-US 的 `1/2/00`）这里不支持。
     *
     * @param list<string> $annotations
     */
    public function date(string $name, array $annotations = [self::SCHEMA]): ?LocalDate
    {
        $this->rejectIndexedScalar($name, self::LOCAL_DATE);
        [$values, $rank] = $this->field($name);
        if ($values === [] || !SpringNumbers::hasText($values[0])) {
            return null;
        }
        $date = LocalDate::parse($values[0]);
        if ($date === null) {
            $this->record($name, self::scalarMismatch($name, $values, self::LOCAL_DATE, $annotations), $rank);
        }

        return $date;
    }

    /**
     * 单个不带 `@DateTimeFormat` 的 `LocalDateTime` 字段（代码生成 pageReqVO.vm 非 BETWEEN 条件的 datetime 列，带 `@Schema`）：
     * 只按 ISO `LocalDateTime.parse`（`T` 不区分大小写，`HH:mm[:ss[.f]]`），带空格的写法、只有日期、带偏移的都是类型错误；
     * 其余规则同 date。
     *
     * @param list<string> $annotations
     */
    public function localDateTime(string $name, array $annotations = [self::SCHEMA]): ?\DateTimeImmutable
    {
        $this->rejectIndexedScalar($name, self::LOCAL_DATE_TIME);
        [$values, $rank] = $this->field($name);
        if ($values === [] || !SpringNumbers::hasText($values[0])) {
            return null;
        }
        $time = self::isoDateTime($values[0], $this->zone);
        if ($time === null) {
            $this->record($name, self::scalarMismatch($name, $values, self::LOCAL_DATE_TIME, $annotations), $rank);
        }

        return $time;
    }

    /**
     * `LocalDateTime[]` 字段（`@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`）：Mapper 的 betweenIfPresent 只用前两项。
     *
     * @param list<string> $annotations
     * @return array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}
     */
    public function timeRange(string $name, array $annotations = self::SCHEMA_FIRST): array
    {
        $values = $this->timeValues($name, $annotations);

        return [$values[0] ?? null, $values[1] ?? null];
    }

    /**
     * `LocalDate[]` 字段（同样 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")`，代码生成的 DATE 列范围查询）：每一项先按该
     * 格式严格解析、只留日期，失败时回退 ISO `LocalDate.parse`（`T` 分隔的写法不接受）；数组规则同 timeValues；只用前两项。
     *
     * @param list<string> $annotations
     * @return array{0: ?LocalDate, 1: ?LocalDate}
     */
    public function dateRange(string $name, array $annotations = self::SCHEMA_FIRST): array
    {
        /** @var list<?LocalDate> $values */
        $values = $this->arrayValues($name, self::LOCAL_DATE, $annotations);

        return [$values[0] ?? null, $values[1] ?? null];
    }

    /**
     * `LocalDateTime[]` 字段绑定后的完整数组（没有赋值为空数组）：
     *
     * - 参数按名字排序依次赋值：先 `name` 整体赋值，再逐个 `name[下标]`（按需加长数组；同一下标多个值只转换第一个，不去
     *   空白）；没有 `name` 时按 field 的顺序取 `!name`、`_name`（空数组）或 `name[]`，在下标写法之后整体赋值；
     * - 整体赋值：单个值经 StringToArrayConverter 按 `,` 拆开、各段 String#trim（空串为零项）；多个值逐个转换、不去空白。
     *   任一项失败记一条绑定错误、该次赋值不生效：单个值回显整个原值；多个值时 Spring 在 ConversionService 失败后按不带注解的
     *   元素类型逐个回退转换（ISO），回显其中第一个不是 ISO 写法的值；目标元素类型不带注解；
     * - 下标取到与 `[` 配对的 `]` 为止，之后的字符忽略；有下标外的 `.` 或第一个下标之后又一个下标时是嵌套路径，抛
     *   NullValueInNestedPathException；下标按 Integer#parseInt 解析（可带符号、前导零、Unicode 十进制数字），失败抛
     *   NumberFormatException；该项转换成功后，下标为负或不小于 256 而数组不够长时抛 InvalidPropertyException——三者都按
     *   系统异常；该项转换失败时记绑定错误（属性名为 `name[下标]`，去掉成对引号），目标类型带注解。
     *
     * @param list<string> $annotations
     * @return list<?\DateTimeImmutable>
     */
    public function timeValues(string $name, array $annotations = self::SCHEMA_FIRST): array
    {
        /** @var list<?\DateTimeImmutable> */
        return $this->arrayValues($name, self::LOCAL_DATE_TIME, $annotations);
    }

    /**
     * 继承的 PageParam：转换失败按绑定错误记录；validate 为 true（接口参数带 @Valid / @Validated）时登记校验：
     * 传了空值按 null 触发 @NotNull，最小值 1，pageSize 最大 200。
     */
    public function page(bool $validate): PageParam
    {
        $noFailedBefore = isset($this->errors['pageNo']) || isset($this->lateErrors['pageNo']);
        $sizeFailedBefore = isset($this->errors['pageSize']) || isset($this->lateErrors['pageSize']);
        $pageNo = $this->int('pageNo');
        $pageSize = $this->int('pageSize');
        $noFailed = !$noFailedBefore && (isset($this->errors['pageNo']) || isset($this->lateErrors['pageNo']));
        $sizeFailed = !$sizeFailedBefore && (isset($this->errors['pageSize']) || isset($this->lateErrors['pageSize']));
        $noNull = $pageNo === null && $this->field('pageNo')[0] !== [] && !$noFailed;
        $sizeNull = $pageSize === null && $this->field('pageSize')[0] !== [] && !$sizeFailed;
        if ($validate) {
            $this->validate(static function () use ($pageNo, $pageSize, $noNull, $sizeNull): void {
                if ($noNull) {
                    throw ServiceException::invalidParam('页码不能为空');
                }
                if ($pageNo !== null && $pageNo < 1) {
                    throw ServiceException::invalidParam('页码最小值为 1');
                }
                if ($sizeNull) {
                    throw ServiceException::invalidParam('每页条数不能为空');
                }
                if ($pageSize !== null && $pageSize < 1) {
                    throw ServiceException::invalidParam('每页条数最小值为 1');
                }
                if ($pageSize !== null && $pageSize > 200) {
                    throw ServiceException::invalidParam('每页条数最大值为 200');
                }
            });
        }

        return new PageParam($pageNo ?? 1, $pageSize ?? 10, $noNull, $sizeNull);
    }

    /**
     * 登记一条校验，在全部转换成功后按登记顺序执行；失败时抛出 ServiceException。
     *
     * @param \Closure(): void $check
     */
    public function validate(\Closure $check): void
    {
        $this->validations[] = $check;
    }

    /**
     * 第一个绑定错误（按参数名排序；追加在最后的文件部件、`!name`、`name[]` 排在最后，先按批次再按名字），没有时执行校验。
     */
    public function check(): void
    {
        if ($this->errors !== []) {
            ksort($this->errors, SORT_STRING);

            throw reset($this->errors);
        }
        if ($this->lateErrors !== []) {
            uksort($this->lateErrors, fn(string $a, string $b): int => $this->lateErrors[$a][0] <=> $this->lateErrors[$b][0] ?: strcmp($a, $b));

            throw reset($this->lateErrors)[1];
        }
        foreach ($this->validations as $check) {
            $check();
        }
    }

    /**
     * 字段的取值与来源（见类注释）：[值, 来源]。`_name` 时值为空、来源为 MARKED。
     *
     * @return array{list<string>, int}
     */
    private function field(string $name): array
    {
        $plain = $this->params->all($name);
        if ($plain !== []) {
            return [$plain, self::NAMED];
        }
        $defaulted = $this->params->all('!' . $name);
        if ($defaulted !== []) {
            return [$defaulted, self::DEFAULTED];
        }
        if ($this->params->has('_' . $name)) {
            return [[], self::MARKED];
        }

        return [$this->params->all($name . '[]'), self::ADAPTED];
    }

    private function record(string $name, ServiceException $error, int $rank = self::NAMED): void
    {
        if ($rank === self::NAMED) {
            $this->errors[$name] ??= $error;
        } else {
            $this->lateErrors[$name] ??= [$rank, $error];
        }
    }

    /**
     * Integer / Long 字段：多值先转首项，空串为 null；转换失败时 Spring 用逗号连接全部值后再按数值解析。
     */
    private function number(string $name, int $bits, string $javaType): ?int
    {
        [$values, $rank] = $this->field($name);
        if ($values === []) {
            return null;
        }
        $trimmed = SpringNumbers::trimAllWhitespace($values[0]);
        if ($values[0] === '' || (count($values) === 1 && $trimmed === '')) {
            return null;
        }
        $value = SpringNumbers::parseInteger($trimmed, $bits);
        if ($value === null) {
            $input = count($values) === 1 ? $trimmed : SpringNumbers::trimAllWhitespace(implode(',', $values));
            $this->record($name, ServiceException::invalidParam("Failed to convert property value of type '" . self::sourceType($values)
                . "' to required type '" . $javaType . "' for property '" . $name . "'; " . SpringNumbers::numberError($input)), $rank);
        }

        return $value;
    }

    /**
     * 时间数组的绑定（timeValues 的规则），元素类型为 LOCAL_DATE_TIME 或 LOCAL_DATE。
     *
     * @param list<string> $annotations
     * @return list<\DateTimeImmutable|LocalDate|null>
     */
    private function arrayValues(string $name, string $javaType, array $annotations): array
    {
        $plain = $this->params->all($name);
        $array = $plain !== [] ? $this->wholeArray($name, $plain, self::NAMED, $javaType) : null;
        $prefix = $name . '[';
        $keys = [];
        foreach (array_keys($this->params->toArray()) as $key) {
            $key = (string) $key;
            if (str_starts_with($key, $prefix) && $key !== $name . '[]') {
                $keys[] = $key;
            }
        }
        sort($keys, SORT_STRING);
        foreach ($keys as $key) {
            $end = self::propertyKeyEnd($key, strlen($prefix));
            if ($end < 0) {
                // 没有配对的 `]`：整个参数名不是该字段的属性路径，忽略
                continue;
            }
            if (self::isNestedKey($key, $end)) {
                throw new \RuntimeException("NullValueInNestedPathException: Invalid property '" . $name . "': Could not instantiate property type ["
                    . $javaType . '] to auto-grow nested property path');
            }
            $text = substr($key, strlen($prefix), $end - strlen($prefix));
            // PropertyTokenHolder 去掉成对的单引号或双引号
            if (strlen($text) >= 2 && $text[0] === $text[strlen($text) - 1] && ($text[0] === "'" || $text[0] === '"')) {
                $text = substr($text, 1, -1);
            }
            $index = self::javaParseInt($text) ?? throw new \RuntimeException('NumberFormatException: For input string: "' . $text . '"');
            if ($index < 0) {
                // BeanPropertyBindingResult 开启 extractOldValueForEditor：processKeyedProperty 转换前先 Array.get 旧值，负下标在此越界
                throw new \RuntimeException("InvalidPropertyException: Invalid array index in property path '" . $key . "'");
            }
            $values = $this->params->all($key);
            $value = $this->convertElement($values[0], $javaType);
            if ($value === false) {
                $this->record($key, self::elementMismatch($name . '[' . $text . ']', $values, $javaType, $annotations));
                continue;
            }
            $array ??= [];
            $length = count($array);
            if ($index >= $length && $index < self::AUTO_GROW_COLLECTION_LIMIT) {
                $array = array_pad($array, $index + 1, null);
            }
            if ($index >= count($array)) {
                throw new \RuntimeException("InvalidPropertyException: Invalid array index in property path '" . $key . "'");
            }
            $array[$index] = $value;
        }
        if ($plain === []) {
            // 追加在最后的 `name`（`!name`、`_name` 的空数组或 `name[]`）在下标写法之后整体赋值
            [$values, $rank] = $this->field($name);
            if ($rank === self::MARKED) {
                $array = [];
            } elseif ($values !== []) {
                $array = $this->wholeArray($name, $values, $rank, $javaType) ?? $array;
            }
        }

        return array_values($array ?? []);
    }

    /**
     * 整个数组赋值（见 timeValues）；失败时记一条绑定错误并返回 null（字段不赋值）。
     *
     * @param list<string> $values
     * @return list<\DateTimeImmutable|LocalDate|null>|null
     */
    private function wholeArray(string $name, array $values, int $rank, string $javaType): ?array
    {
        $single = count($values) === 1;
        $parts = $single ? ($values[0] === '' ? [] : array_map(static fn(string $part): string => trim($part, "\x00..\x20"), explode(',', $values[0]))) : $values;
        $result = [];
        foreach ($parts as $part) {
            $value = $this->convertElement($part, $javaType);
            if ($value === false) {
                $shown = $single ? $values[0] : $this->firstNonIso($values, $javaType);
                $this->record($name, ServiceException::invalidParam("Failed to convert property value of type '" . self::sourceType($values)
                    . "' to required type '" . $javaType . "[]' for property '" . $name . "'; Failed to convert from type [java.lang.String] to type ["
                    . $javaType . '] for value [' . $shown . ']'), $rank);

                return null;
            }
            $result[] = $value;
        }

        return $result;
    }

    /**
     * 多个值整体转换失败后，Spring 按不带注解的元素类型逐个回退转换（ISO），报其中第一个失败的值；空白的值转换为 null、不算失败。
     *
     * @param list<string> $values
     */
    private function firstNonIso(array $values, string $javaType): string
    {
        foreach ($values as $value) {
            if (!SpringNumbers::hasText($value)) {
                continue;
            }
            $iso = $javaType === self::LOCAL_DATE ? LocalDate::parse($value) : self::isoDateTime($value, $this->zone);
            if ($iso === null) {
                return $value;
            }
        }

        return $values[0];
    }

    /**
     * 带 `@DateTimeFormat(pattern = "yyyy-MM-dd HH:mm:ss")` 的一项：没有文本为 null，不合法为 false。
     */
    private function convertElement(string $text, string $javaType): \DateTimeImmutable|LocalDate|false|null
    {
        if ($javaType === self::LOCAL_DATE_TIME) {
            return $this->convertDateTime($text);
        }
        if (!SpringNumbers::hasText($text)) {
            return null;
        }
        $parsed = Params::parsePattern($text, new \DateTimeZone('UTC'));

        return $parsed !== null
            ? LocalDate::of((int) $parsed->format('Y'), (int) $parsed->format('n'), (int) $parsed->format('j')) ?? false
            : LocalDate::parse($text) ?? false;
    }

    /**
     * FormattingConversionService 的 ParserConverter：没有文本为 null，否则按 `@DateTimeFormat` 解析（不去首尾空白，失败回退
     * ISO）；不合法为 false。
     */
    private function convertDateTime(string $text): \DateTimeImmutable|false|null
    {
        if (!SpringNumbers::hasText($text)) {
            return null;
        }

        return Params::parseDateTime($text, $this->zone) ?? false;
    }

    /**
     * ISO `LocalDateTime.parse`（ISO_LOCAL_DATE_TIME，STRICT）：`yyyy-MM-ddTHH:mm[:ss[.0~9 位小数]]`，`T` 不区分大小写。
     */
    private static function isoDateTime(string $text, \DateTimeZone $zone): ?\DateTimeImmutable
    {
        return preg_match('/^\d{4}-\d{2}-\d{2}[Tt]/', $text) === 1 ? Params::parseDateTime($text, $zone) : null;
    }

    /**
     * 不是数组的 java.time 字段收到 `name[下标]`：BeanWrapper 无法按下标自动扩展，抛系统异常。
     */
    private function rejectIndexedScalar(string $name, string $javaType): void
    {
        $prefix = $name . '[';
        foreach (array_keys($this->params->toArray()) as $key) {
            $key = (string) $key;
            if (str_starts_with($key, $prefix) && $key !== $name . '[]' && self::propertyKeyEnd($key, strlen($prefix)) >= 0) {
                throw new \RuntimeException("Invalid property '" . $name . "': Could not instantiate property type [" . $javaType
                    . '] to auto-grow nested property path');
            }
        }
    }

    /**
     * 不带 `@DateTimeFormat` 的单个 java.time 字段转换失败：目标类型带字段上的注解。
     *
     * @param list<string> $values
     * @param list<string> $annotations
     */
    private static function scalarMismatch(string $name, array $values, string $javaType, array $annotations): ServiceException
    {
        return ServiceException::invalidParam("Failed to convert property value of type '" . self::sourceType($values) . "' to required type '"
            . $javaType . "' for property '" . $name . "'; Failed to convert from type [java.lang.String] to type ["
            . self::annotated($annotations, $javaType) . '] for value [' . $values[0] . ']');
    }

    /**
     * 单个元素（`name[下标]` 或单个 LocalDateTime 字段）转换失败：回显第一个值（不去空白），目标类型带注解。
     *
     * @param list<string> $values
     * @param list<string> $annotations
     */
    private static function elementMismatch(string $property, array $values, string $javaType, array $annotations): ServiceException
    {
        return self::scalarMismatch($property, $values, $javaType, $annotations);
    }

    /**
     * @param list<string> $annotations
     */
    private static function annotated(array $annotations, string $javaType): string
    {
        return implode(' ', [...array_map(static fn(string $annotation): string => '@' . $annotation, $annotations), $javaType]);
    }

    /**
     * @param list<string> $values
     */
    private static function sourceType(array $values): string
    {
        return count($values) > 1 ? 'java.lang.String[]' : 'java.lang.String';
    }

    /**
     * AbstractNestablePropertyAccessor#getPropertyNameKeyEnd：从 start 起找与前面 `[` 配对的 `]`（中间成对的 `[`、`]`
     * 跳过），没有时为 -1。
     */
    private static function propertyKeyEnd(string $key, int $start): int
    {
        $unclosed = 0;
        $length = strlen($key);
        for ($i = $start; $i < $length; $i++) {
            if ($key[$i] === '[') {
                $unclosed++;
            } elseif ($key[$i] === ']') {
                if ($unclosed === 0) {
                    return $i;
                }
                $unclosed--;
            }
        }

        return -1;
    }

    /**
     * 下标写法的参数名是否是嵌套路径：有下标外的 `.`（PropertyAccessorUtils#getFirstNestedPropertySeparatorIndex，遇 `[`、
     * `]` 都翻转「在下标内」），或第一个下标之后又有一个配对的 `[…]`。其余字符被 Spring 忽略（`name[0]x`、`name[0]]`、
     * `name[0]].x` 等同 `name[0]`）。
     */
    private static function isNestedKey(string $key, int $firstKeyEnd): bool
    {
        $inKey = false;
        $length = strlen($key);
        for ($i = 0; $i < $length; $i++) {
            $char = $key[$i];
            if ($char === '[' || $char === ']') {
                $inKey = !$inKey;
            } elseif ($char === '.' && !$inKey) {
                return true;
            }
        }
        $rest = substr($key, $firstKeyEnd + 1);
        $restLength = strlen($rest);
        for ($i = 0; $i < $restLength; $i++) {
            if ($rest[$i] === '[' && self::propertyKeyEnd($rest, $i + 1) >= 0) {
                return true;
            }
        }

        return false;
    }

    /**
     * Integer#parseInt：可带一个 `+`、`-`，其后全是十进制数字（Character#digit，含 Unicode 的 Nd 数字），在 int 范围内；
     * 否则为 null。Unicode 保证每组十进制数字按 0～9 连续编码，数值取码位在所在连续段内的偏移。
     */
    private static function javaParseInt(string $text): ?int
    {
        $digits = SpringNumbers::javaDigits($text);

        return $digits === null ? null : SpringNumbers::parseInteger($digits, 32);
    }
}
