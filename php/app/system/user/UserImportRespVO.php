<?php

declare(strict_types=1);

namespace app\system\user;

use app\framework\web\json\Json;
use app\framework\web\json\RawJson;

/**
 * 管理后台 - 用户导入 Response VO。failureUsernames 是 LinkedHashMap：按首次出现的顺序输出，同名再次失败时覆盖原因、位置不变。
 */
final class UserImportRespVO
{
    /** @var list<string> */
    public array $createUsernames = [];
    /** @var list<string> */
    public array $updateUsernames = [];
    /** @var list<string> 失败的用户名，按首次出现的顺序 */
    private array $failureKeys = [];
    /** @var array<string, string> */
    private array $failureReasons = [];

    public function putFailure(string $username, string $reason): void
    {
        // 用 "k" 前缀避免纯数字账号被 PHP 数组当成整型键
        $key = 'k' . $username;
        if (!isset($this->failureReasons[$key])) {
            $this->failureKeys[] = $username;
        }
        $this->failureReasons[$key] = $reason;
    }

    /**
     * @return array<string, string> 失败的用户名 → 原因（供检查用；数字键会被 PHP 转成整型，输出请用 toJson）
     */
    public function failures(): array
    {
        $result = [];
        foreach ($this->failureKeys as $username) {
            $result[$username] = $this->failureReasons['k' . $username];
        }

        return $result;
    }

    public function toJson(): RawJson
    {
        $failures = [];
        foreach ($this->failureKeys as $username) {
            $failures[] = Json::encode($username) . ':' . Json::encode($this->failureReasons['k' . $username]);
        }

        return new RawJson(
            '{"createUsernames":' . Json::encode($this->createUsernames)
            . ',"updateUsernames":' . Json::encode($this->updateUsernames)
            . ',"failureUsernames":{' . implode(',', $failures) . '}}',
        );
    }
}
