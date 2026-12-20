<?php

declare(strict_types=1);

namespace app\framework\web\binding;

use app\framework\common\exception\ServiceException;
use app\framework\web\HttpRequest;
use app\framework\web\LocalDate;
use app\framework\web\PageParam;

/**
 * 绑定 GET 查询对象（Spring `@ModelAttribute` 数据绑定）：先逐个做类型转换并收集错误，再做 `@Valid` 校验。
 *
 * Spring 的 ServletRequestParameterPropertyValues 按参数名排序（TreeMap），所以多个字段转换失败时取参数名最小的一个；
 * 没有转换错误时才看校验错误（BindException#getFieldError 取第一个），与 Go `web.QueryBinder` 一致。字段名带 `[]`
 * 后缀的参数按去掉后缀处理（WebDataBinder#adaptEmptyArrayIndices）。
 */
final class QueryBinder
{
    /** @var array<string, ServiceException> */
    private array $bindErrors = [];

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

    public function string(string $name): ?string
    {
        return $this->params->propString($name);
    }

    public function int(string $name): ?int
    {
        return $this->capture($name, fn(): ?int => $this->params->propInteger($name, 32));
    }

    public function long(string $name): ?int
    {
        return $this->capture($name, fn(): ?int => $this->params->propInteger($name, 64));
    }

    public function bool(string $name): ?bool
    {
        return $this->capture($name, fn(): ?bool => $this->params->propBool($name));
    }

    public function time(string $name): ?\DateTimeImmutable
    {
        return $this->capture($name, fn(): ?\DateTimeImmutable => $this->params->propTime($name, $this->zone));
    }

    /**
     * @return array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}
     */
    public function timeRange(string $name): array
    {
        return $this->capture($name, fn(): array => $this->params->propTimeRange($name, $this->zone)) ?? [null, null];
    }

    public function date(string $name): ?LocalDate
    {
        return $this->capture($name, fn(): ?LocalDate => $this->params->propDate($name));
    }

    /**
     * @return array{0: ?LocalDate, 1: ?LocalDate}
     */
    public function dateRange(string $name): array
    {
        return $this->capture($name, fn(): array => $this->params->propDateRange($name)) ?? [null, null];
    }

    /**
     * 继承的 PageParam：转换失败按绑定错误记录；validate 为 true（接口参数带 @Valid / @Validated）时登记校验：
     * 传了空值按 null 触发 @NotNull，最小值 1，pageSize 最大 200。
     */
    public function page(bool $validate): PageParam
    {
        $pageNo = $this->int('pageNo');
        $pageSize = $this->int('pageSize');
        $noNull = $pageNo === null && $this->params->requestValues('pageNo') !== [] && !isset($this->bindErrors['pageNo']);
        $sizeNull = $pageSize === null && $this->params->requestValues('pageSize') !== [] && !isset($this->bindErrors['pageSize']);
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
     * 第一个绑定错误（按参数名排序），没有时执行校验。
     */
    public function check(): void
    {
        if ($this->bindErrors !== []) {
            ksort($this->bindErrors, SORT_STRING);

            throw reset($this->bindErrors);
        }
        foreach ($this->validations as $check) {
            $check();
        }
    }

    /**
     * @template T
     * @param \Closure(): T $convert
     * @return T|null
     */
    private function capture(string $name, \Closure $convert): mixed
    {
        try {
            return $convert();
        } catch (ServiceException $e) {
            $this->bindErrors[$name] ??= $e;

            return null;
        }
    }
}
