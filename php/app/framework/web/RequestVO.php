<?php

declare(strict_types=1);

namespace app\framework\web;

use OpenApi\Attributes as OA;

/** 标注 JSON 请求体对应的 VO，OpenApiDocument 据此生成字段：名称与类型取自 VO 的 TYPES，构造参数不可空的为必填。 */
#[\Attribute(\Attribute::TARGET_METHOD)]
final readonly class RequestVO
{
    /**
     * @param class-string $class
     * @param list<string> $required 构造参数看不出必填的字段（可空参数、数组）
     */
    public function __construct(public string $class, public array $required = []) {}

    public function schemaName(): string
    {
        return new \ReflectionClass($this->class)->getShortName();
    }

    public function schema(): OA\Schema
    {
        $required = $this->required;
        foreach (new \ReflectionClass($this->class)->getConstructor()?->getParameters() ?? [] as $parameter) {
            $type = $parameter->getType();
            if ($type instanceof \ReflectionNamedType && !$type->allowsNull() && $type->getName() !== 'array') {
                $required[] = $parameter->getName();
            }
        }
        $properties = self::properties($this->class);
        $names = array_map(static fn(OA\Property $property): string => $property->property, $properties);

        return new OA\Schema(
            schema: $this->schemaName(),
            required: array_values(array_intersect($names, $required)) ?: null,
            properties: $properties,
            type: 'object',
        );
    }

    /**
     * @param class-string $class
     * @return list<OA\Property>
     */
    private static function properties(string $class): array
    {
        /** @var array<string, string|array{class-string}> $types */
        $types = new \ReflectionClass($class)->getConstant('TYPES');
        $properties = [];
        foreach ($types as $name => $type) {
            $properties[] = self::property($name, $type);
        }

        return $properties;
    }

    /**
     * @param string|array{class-string} $type JsonBody 的类型名；嵌套对象写 VO 类名，对象数组写 [VO 类名]
     */
    private static function property(string $name, string|array $type): OA\Property
    {
        if (is_array($type)) {
            return new OA\Property(property: $name, type: 'array', items: new OA\Items(properties: self::properties($type[0]), type: 'object'));
        }

        return match ($type) {
            'string' => new OA\Property(property: $name, type: 'string'),
            'int' => new OA\Property(property: $name, type: 'integer', format: 'int32'),
            'long' => new OA\Property(property: $name, type: 'integer', format: 'int64'),
            'bool' => new OA\Property(property: $name, type: 'boolean'),
            'longs' => new OA\Property(property: $name, type: 'array', items: new OA\Items(type: 'integer', format: 'int64')),
            'strings' => new OA\Property(property: $name, type: 'array', items: new OA\Items(type: 'string')),
            'datetime' => new OA\Property(property: $name, description: '毫秒时间戳', type: 'integer', format: 'int64'),
            'date' => new OA\Property(property: $name, type: 'string', format: 'date'),
            'map' => new OA\Property(property: $name, type: 'object'),
            'raw' => new OA\Property(property: $name),
            default => class_exists($type)
                ? new OA\Property(property: $name, properties: self::properties($type), type: 'object')
                : throw new \LogicException($name . ' 的类型没有对应的 OpenAPI 写法：' . $type),
        };
    }
}
