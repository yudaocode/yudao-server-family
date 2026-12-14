<?php

declare(strict_types=1);

namespace app\system\social\provider;

/**
 * 授权 state 的存取。绑定值为「租户:用户类型:平台:社交客户端编号」；consume 只在值与 binding 一致时删除并返回 true，
 * 不一致时既不通过也不消耗。
 */
interface SocialStateStore
{
    public function save(string $state, string $binding): void;

    public function consume(string $state, string $binding): bool;
}
