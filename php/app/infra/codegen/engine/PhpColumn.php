<?php

declare(strict_types=1);

namespace app\infra\codegen\engine;

/**
 * PHP 后端模板里一个字段的写法（代替 Java 的 DO、VO、Mapper 模板；同 Go `engine_go.go` 的 goColumn）。类型对应：
 *
 * Long、Integer、Short、Byte → int；Boolean → bool（库里 bit(1)）；LocalDateTime、Date → DateTimeImmutable（响应为毫秒
 * 时间戳）；LocalDate → framework LocalDate（库里 date 列，读写 `YYYY-MM-DD`，请求照 LocalDateDeserializer，响应照
 * LocalDateSerializer 输出 `[年,月,日]`）；BigDecimal、Double、Float → 数字原文（库里读成文本，响应按 RawJson 原样输出
 * 数字）；String 与其它类型 → string；多选字段（CodegenHelper#isCollection）→ 列表，库里是 JSON 数组文本。主键一律按
 * Long（int）。
 *
 * 各属性是生成代码的片段：字面量已转义，注释已去掉换行与会结束注释或 PHP 代码块的写法。
 */
final readonly class PhpColumn
{
    public const string ROLE_PRIMARY = 'primary';
    public const string ROLE_BASE = 'base';
    public const string ROLE_MODEL = 'model';

    public function __construct(
        public string $prop,
        public string $columnLiteral,
        public string $keyLiteral,
        public string $comment,
        public string $lineComment,
        public string $kind,
        public bool $collection,
        public string $type,
        public string $docType,
        public string $jsonType,
        public string $rule,
        public string $bind,
        public string $fromRow,
        public string $toRow,
        public string $respValue,
        public string $queryType,
        public string $queryDocType,
        public string $queryBind,
        public string $condition,
    ) {}

    /** Java respVO.vm 的 @ExcelProperty、DictConvert、MultiDictConvert 和 JsonConvert。 */
    public function excelCell(string $dictType): string
    {
        $value = $this->prop === 'deleted' ? 'false' : '$row->' . $this->prop;
        if ($dictType !== '') {
            $method = $this->collection ? 'multiCell' : 'cell';
            $value = match ($this->kind) {
                'date' => $value . '?->toString()',
                'time' => $value . ' === null ? null : Sheet::javaLocalDateTime(' . $value . ')',
                default => $value,
            };

            return 'DictConvert::' . $method . '($this->dicts, ' . self::literal($dictType) . ', ' . $value . ')';
        }
        if ($this->collection) {
            return 'Cell::text(' . $value . ' === null ? null : json_encode(' . $value . ', JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE))';
        }

        return match ($this->kind) {
            'long' => 'Cell::long(' . $value . ')',
            'int' => 'Cell::int(' . $value . ')',
            'decimal' => 'Cell::decimal(' . $value . ')',
            'bool' => 'Cell::boolean(' . $value . ')',
            'time' => 'Cell::dateTime(' . $value . ')',
            'date' => 'Cell::dateTime(' . $value . ' === null ? null : new \\DateTimeImmutable(' . $value . '->toString(), $this->config->zone()))',
            default => 'Cell::text(' . $value . ')',
        };
    }

    /** toRespVO 返回形状里的一项，与 respValue 对应。 */
    public function respDocType(string $pkProp): string
    {
        return self::comment($this->keyLiteral) . ': ' . match (true) {
            $this->respValue === 'false' => 'false',
            $this->prop === $pkProp => 'int',
            $this->collection => 'list<mixed>|null',
            $this->kind === 'decimal' => '?RawJson',
            default => $this->type,
        };
    }

    /** 查询参数的 OpenAPI 标注。 */
    public function queryParameter(): string
    {
        $schema = match ($this->queryType) {
            '?int' => "type: 'integer'",
            '?bool' => "type: 'boolean'",
            'array' => "type: 'array', items: new OA\\Items(type: 'string')",
            default => "type: 'string'",
        };

        return '#[OA\\Parameter(name: ' . $this->keyLiteral . ", in: 'query', required: false, schema: new OA\\Schema(" . $schema . '))]';
    }

    public static function of(GenColumn $column, string $prop, string $role, bool $tree): self
    {
        $kind = self::kindOf($column->javaType);
        if ($role === self::ROLE_BASE) {
            $kind = match ($column->javaField) {
                'createTime', 'updateTime' => 'time',
                'tenantId' => 'long',
                'deleted' => 'bool',
                default => 'string',
            };
        }
        $collection = $role === self::ROLE_MODEL && $column->isCollection;
        $columnLiteral = self::literal($column->columnName);
        $row = '$row[' . $columnLiteral . ']';
        $req = '$req->' . $prop;
        $own = '$this->' . $prop;
        $message = self::literal($column->columnComment . '不能为空');

        if ($collection) {
            $docType = $kind === 'string' ? 'list<string|null>|null' : 'list<int>|null';
            $type = '?array';
            $jsonType = $kind === 'string' ? 'strings' : 'longs';
            $bind = $kind === 'string'
                ? '$data[' . self::literal($column->javaField) . ']'
                : '$data[' . self::literal($column->javaField) . '] instanceof LongList ? $data[' . self::literal($column->javaField) . ']->values : null';
            $fromRow = 'self::decodeList(' . $row . ')';
            $toRow = $req . ' === null ? null : json_encode(' . $req . ', JSON_THROW_ON_ERROR)';
            $respValue = $own;
        } else {
            $docType = '';
            $type = match ($kind) {
                'long', 'int' => '?int',
                'bool' => '?bool',
                'time' => '?\DateTimeImmutable',
                'date' => '?LocalDate',
                default => '?string',
            };
            $jsonType = match ($kind) {
                'long' => 'long',
                'int' => 'int',
                'bool' => 'bool',
                'time' => 'datetime',
                'date' => 'date',
                default => 'string',
            };
            $bind = '$data[' . self::literal($column->javaField) . ']';
            $fromRow = match ($kind) {
                'long', 'int' => $row . ' === null ? null : (int) ' . $row,
                'bool' => $row . ' === null ? null : Db::bit(' . $row . ')',
                'time' => 'Db::parseTime(' . $row . ' === null ? null : (string) ' . $row . ', $zone)',
                'date' => 'Db::parseDate(' . $row . ' === null ? null : (string) ' . $row . ')',
                default => $row . ' === null ? null : (string) ' . $row,
            };
            $toRow = match ($kind) {
                'bool' => $req . ' === null ? null : (int) ' . $req,
                'time' => $req . "?->format('Y-m-d H:i:s.u')",
                'date' => $req . '?->toString()',
                default => $req,
            };
            $respValue = $kind === 'decimal' ? $own . ' === null ? null : new RawJson(' . $own . ')' : $own;
        }
        if ($role === self::ROLE_BASE) {
            $respValue = $column->javaField === 'deleted' ? 'false' : '$this->' . $column->javaField;
        }

        $rule = '';
        if ($role === self::ROLE_MODEL && !$column->nullable && !$column->primaryKey) {
            $rule = match (true) {
                $collection && $kind === 'string' => 'static fn(mixed $value): bool|string => $value === null || $value === [] ? ' . $message . ' : true',
                $collection => 'static fn(mixed $value): bool|string => $value === null || $value === [] '
                    . '|| ($value instanceof LongList && $value->values === [] && !$value->hasNull()) ? ' . $message . ' : true',
                $kind === 'string' => 'Validation::notEmpty(' . $message . ')',
                default => 'Validation::notNull(' . $message . ')',
            };
        }

        [$queryType, $queryDocType, $queryBind, $condition] = self::query($column, $kind, $collection, $prop, $columnLiteral, $tree);

        return new self(
            $prop,
            $columnLiteral,
            self::literal($column->javaField),
            self::comment($column->columnComment),
            self::comment($column->columnComment) === '' ? '' : ' // ' . self::comment($column->columnComment),
            $kind,
            $collection,
            $type,
            $docType,
            $jsonType,
            $rule,
            $bind,
            $fromRow,
            $toRow,
            $respValue,
            $queryType,
            $queryDocType,
            $queryBind,
            $condition,
        );
    }

    /**
     * 分页查询条件（Java mapper.vm 的 listCondition 宏与 LambdaQueryWrapperX）。非时间字段的范围查询按相等处理；多选字段按
     * JSON 值匹配一个成员。
     *
     * @return array{0: string, 1: string, 2: string, 3: string}
     */
    private static function query(GenColumn $column, string $kind, bool $collection, string $prop, string $columnLiteral, bool $tree): array
    {
        $name = self::literal($column->javaField);
        $field = '$req->' . $prop;
        $condition = $column->listOperationCondition;
        [$type, $method] = match ($kind) {
            'int' => ['?int', 'int'],
            'long' => ['?int', 'long'],
            'bool' => ['?bool', 'bool'],
            // 非 BETWEEN 条件照 Java 的 LocalDate 字段（不带 @DateTimeFormat）绑定，只接受 yyyy-MM-dd
            'date' => $collection ? ['?string', 'string'] : ['?LocalDate', 'date'],
            default => ['?string', 'string'],
        };
        // LIKE 按文本绑定；DATE 字段除外：Java 的 PageReqVO 字段类型不随条件变（pageReqVO.vm 用 javaType），仍按 LocalDate 绑定，
        // `2000-01` 这类文本 400、重复参数取第一个。Java 生成的 Mapper 此时 likeIfPresent(…, LocalDate) 编译不过，SQL 没有 Java
        // 对照，输入只可能是完整日期，DATE 列直接按日期相等查询
        if ($condition === 'LIKE' && !($kind === 'date' && !$collection)) {
            [$type, $method] = ['?string', 'string'];
        }
        $docType = '';
        // 树表直接查列表，分页的查询条件在 paginate 的闭包内。
        $indent = str_repeat(' ', $tree ? 8 : 12);
        $value = $type === '?LocalDate' ? $field . '?->toString()' : $field;
        if ($collection) {
            $code = '$query = Db::jsonContainsIfPresent($query, ' . $columnLiteral . ', ' . $field . ($condition === '!=' ? ', true' : '') . ');';
        } elseif ($condition === 'BETWEEN' && $kind === 'time') {
            // 两端同为 yyyy-MM-dd HH:mm:ss（@DateTimeFormat）
            [$type, $method] = ['array', 'timeRange'];
            $docType = 'array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}';
            $code = '$query = Db::betweenIfPresent($query, ' . $columnLiteral . ', ' . $field . '[0], ' . $field . '[1]);';
        } elseif ($condition === 'BETWEEN' && $kind === 'date') {
            // LocalDate[] 加 @DateTimeFormat(yyyy-MM-dd HH:mm:ss)：按格式解析后只留日期，失败回退 ISO 日期
            [$type, $method] = ['array', 'dateRange'];
            $docType = 'array{0: ?LocalDate, 1: ?LocalDate}';
            $code = '$query = Db::betweenDatesIfPresent($query, ' . $columnLiteral . ', ' . $field . '[0], ' . $field . '[1]);';
        } elseif ($condition === 'LIKE' && $kind !== 'date') {
            $code = '$query = Db::likeIfPresent($query, ' . $columnLiteral . ', ' . $value . ');';
        } elseif (in_array($condition, ['!=', '>', '>=', '<', '<='], true)) {
            $present = $field . ' !== null' . ($type === '?string' ? ' && ' . $field . " !== ''" : '');
            $code = 'if (' . $present . ') {' . "\n" . $indent . '    $query = $query->where(' . $columnLiteral . ', '
                . self::literal($condition) . ', ' . ($value === $field ? $field : $field . '->toString()') . ');' . "\n" . $indent . '}';
        } else {
            $code = '$query = Db::eqIfPresent($query, ' . $columnLiteral . ', ' . $value . ');';
        }

        return [$type, $docType, '$binder->' . $method . '(' . $name . ')', $code];
    }

    public static function kindOf(string $javaType): string
    {
        return match ($javaType) {
            'Long' => 'long',
            'Integer', 'Short', 'Byte' => 'int',
            'Boolean' => 'bool',
            'LocalDateTime', 'Date' => 'time',
            'LocalDate' => 'date',
            'BigDecimal', 'Double', 'Float' => 'decimal',
            default => 'string',
        };
    }

    /**
     * PHP 单引号字符串字面量。
     */
    public static function literal(string $text): string
    {
        return "'" . strtr($text, ['\\' => '\\\\', "'" => "\\'"]) . "'";
    }

    /**
     * 单行注释的文案：换行换成空格，去掉会结束注释（`*` `/`）或 PHP 代码块（`?` `>`）的写法与首尾空白。
     */
    public static function comment(string $text): string
    {
        return trim(strtr($text, ["\r\n" => ' ', "\n" => ' ', "\r" => ' ', '*/' => '* /', '?>' => '? >']));
    }

    /**
     * PHP 标识符（类名、属性名）：ASCII 字母或下划线开头。
     */
    public static function isIdentifier(string $text): bool
    {
        return preg_match('/^[A-Za-z_][A-Za-z0-9_]*\z/', $text) === 1;
    }
}
