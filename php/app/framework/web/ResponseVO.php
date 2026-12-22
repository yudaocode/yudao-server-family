<?php

declare(strict_types=1);

namespace app\framework\web;

use OpenApi\Attributes as OA;
use PHPStan\PhpDocParser\Ast\ConstExpr\ConstExprStringNode;
use PHPStan\PhpDocParser\Ast\Type\ArrayShapeNode;
use PHPStan\PhpDocParser\Ast\Type\GenericTypeNode;
use PHPStan\PhpDocParser\Ast\Type\IdentifierTypeNode;
use PHPStan\PhpDocParser\Ast\Type\NullableTypeNode;
use PHPStan\PhpDocParser\Ast\Type\TypeNode;
use PHPStan\PhpDocParser\Ast\Type\UnionTypeNode;
use PHPStan\PhpDocParser\Lexer\Lexer;
use PHPStan\PhpDocParser\Parser\ConstExprParser;
use PHPStan\PhpDocParser\Parser\PhpDocParser;
use PHPStan\PhpDocParser\Parser\TokenIterator;
use PHPStan\PhpDocParser\Parser\TypeParser;
use PHPStan\PhpDocParser\ParserConfig;

/**
 * 标注接口返回的 data，OpenApiDocument 据此生成响应结构。type 写响应方法所在的类，字段取自该方法 @return 的数组形状
 * （`array{id: int, …}`，PHPStan 核对它与实现一致）；没有响应方法时直接写 PHPDoc 类型。导出、下载只写 mediaType。
 */
#[\Attribute(\Attribute::TARGET_METHOD)]
final readonly class ResponseVO
{
    public function __construct(
        public string $type = 'string',
        public string $method = 'toRespVO',
        public bool $list = false,
        public bool $page = false,
        public string $mediaType = 'application/json',
    ) {}

    /** 响应方法对应的组件名：PostDO::toSimpleRespVO 为 PostSimpleRespVO；type 不是类时为 null。 */
    public function schemaName(): ?string
    {
        return class_exists($this->type)
            ? preg_replace('/(DO|Service|Controller)$/', '', new \ReflectionClass($this->type)->getShortName()) . ucfirst((string) preg_replace('/^(to|get)/', '', $this->method))
            : null;
    }

    public function schema(): OA\Schema
    {
        return new OA\Schema(...['schema' => $this->schemaName()] + self::describe(self::returnType($this->type, $this->method)));
    }

    public function response(): OA\Response
    {
        if ($this->mediaType !== 'application/json') {
            return new OA\Response(response: 200, description: '文件内容', content: new OA\MediaType(
                mediaType: $this->mediaType,
                schema: new OA\Schema(type: 'string', format: 'binary'),
            ));
        }
        $name = $this->schemaName();
        if ($name !== null) {
            $data = ['ref' => '#/components/schemas/' . $name];
        } else {
            $config = new ParserConfig([]);
            $data = self::describe(new TypeParser($config, new ConstExprParser($config))->parse(new TokenIterator(new Lexer($config)->tokenize($this->type))));
        }
        if ($this->list || $this->page) {
            $data = ['type' => 'array', 'items' => new OA\Items(...$data)];
        }
        if ($this->page) {
            $data = ['type' => 'object', 'required' => ['list', 'total'], 'properties' => [
                new OA\Property(...['property' => 'list'] + $data),
                new OA\Property(property: 'total', type: 'integer', format: 'int64'),
            ]];
        }

        // 失败时 HTTP 状态也是 200，data 为 null
        return new OA\Response(response: 200, description: '操作结果', content: new OA\MediaType(mediaType: 'application/json', schema: new OA\Schema(
            required: ['code', 'data', 'msg'],
            properties: [
                new OA\Property(property: 'code', type: 'integer', format: 'int32'),
                new OA\Property(...['property' => 'data'] + self::orNull($data)),
                new OA\Property(property: 'msg', type: 'string'),
            ],
            type: 'object',
        )));
    }

    /** 方法 @return 的类型。 */
    private static function returnType(string $class, string $method): TypeNode
    {
        $config = new ParserConfig([]);
        $constants = new ConstExprParser($config);
        $doc = new PhpDocParser($config, new TypeParser($config, $constants), $constants)
            ->parse(new TokenIterator(new Lexer($config)->tokenize((string) new \ReflectionMethod($class, $method)->getDocComment())));

        return ($doc->getReturnTagValues()[0] ?? throw new \LogicException($class . '::' . $method . ' 没有 @return'))->type;
    }

    /**
     * @return array<string, mixed> OA\Schema、OA\Property、OA\Items 共有的构造参数
     */
    private static function describe(TypeNode $type): array
    {
        return match (true) {
            $type instanceof NullableTypeNode => self::orNull(self::describe($type->type)),
            $type instanceof UnionTypeNode && count($type->types) === 2 && (string) $type->types[1] === 'null' => self::orNull(self::describe($type->types[0])),
            $type instanceof ArrayShapeNode => self::shape($type),
            $type instanceof GenericTypeNode && (string) $type->type === 'list' => ['type' => 'array', 'items' => new OA\Items(...self::describe($type->genericTypes[0]))],
            $type instanceof GenericTypeNode && (string) $type->type === 'array' => ['type' => 'object', 'additionalProperties' => new OA\AdditionalProperties(...self::describe($type->genericTypes[1]))],
            $type instanceof IdentifierTypeNode => match ($type->name) {
                'int' => ['type' => 'integer', 'format' => 'int64'],
                'float' => ['type' => 'number'],
                'string' => ['type' => 'string'],
                'bool', 'false', 'true' => ['type' => 'boolean'],
                'null' => ['type' => 'null'],
                '\DateTimeImmutable' => ['type' => 'integer', 'format' => 'int64', 'description' => '毫秒时间戳'],
                // 同 Java 的 LocalDateSerializer：[年, 月, 日]
                'LocalDate' => ['type' => 'array', 'items' => new OA\Items(type: 'integer')],
                // 已经编码好的 JSON，任意类型
                'RawJson', 'mixed' => [],
                default => class_exists($type->name)
                    ? self::describe(self::returnType($type->name, 'toRespVO'))
                    : throw new \LogicException('没有对应的 OpenAPI 写法：' . $type),
            },
            default => throw new \LogicException('没有对应的 OpenAPI 写法：' . $type),
        };
    }

    /** @return array<string, mixed> */
    private static function shape(ArrayShapeNode $shape): array
    {
        $required = [];
        $properties = [];
        foreach ($shape->items as $item) {
            $name = $item->keyName instanceof ConstExprStringNode ? $item->keyName->value : (string) $item->keyName;
            $properties[] = new OA\Property(...['property' => $name] + self::describe($item->valueType));
            if (!$item->optional) {
                $required[] = $name;
            }
        }

        return ['type' => 'object', 'required' => $required, 'properties' => $properties];
    }

    /**
     * @param array<string, mixed> $schema
     * @return array<string, mixed>
     */
    private static function orNull(array $schema): array
    {
        return match (true) {
            isset($schema['ref']) => ['anyOf' => [new OA\Schema(...$schema), new OA\Schema(type: 'null')]],
            isset($schema['type']) && $schema['type'] !== 'null' => ['type' => [$schema['type'], 'null']] + $schema,
            default => $schema,
        };
    }
}
