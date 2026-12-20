<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\common\exception\ServiceException;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 邮箱账号（Java MailAccountServiceImpl）。Java 按编号缓存账号（Redis mail_account，修改、删除时清理）；PHP 每次查库
 * （同 Go），经接口的结果相同。
 */
final class MailAccountService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly MailAccountRepository $accounts,
        private readonly MailTemplateRepository $templates,
    ) {}

    public function createMailAccount(?int $operator, MailAccountSaveReqVO $req): int
    {
        return $this->accounts->insert($this->conn, [
            'id' => $req->id, 'mail' => $req->mail, 'username' => $req->username, 'password' => $req->password,
            'host' => $req->host, 'port' => $req->port, 'ssl_enable' => $req->sslEnable ? 1 : 0,
            'starttls_enable' => $req->starttlsEnable ? 1 : 0, 'timeout' => $req->timeout,
        ], $operator);
    }

    /**
     * MailAccountServiceImpl#updateMailAccount：id 为 null 时查不到，报账号不存在。
     */
    public function updateMailAccount(?int $operator, MailAccountSaveReqVO $req): void
    {
        if ($req->id === null || $this->getMailAccount($req->id) === null) {
            throw ServiceException::of(ErrorCode::mailAccountNotExists());
        }
        $this->accounts->updateById($this->conn, $req->id, [
            'mail' => $req->mail, 'username' => $req->username, 'password' => $req->password, 'host' => $req->host,
            'port' => $req->port, 'ssl_enable' => $req->sslEnable ? 1 : 0, 'starttls_enable' => $req->starttlsEnable ? 1 : 0,
            'timeout' => $req->timeout,
        ], $operator);
    }

    /**
     * MailAccountServiceImpl#deleteMailAccount：先校验存在，再校验没有模板使用该账号。
     */
    public function deleteMailAccount(?int $operator, int $id): void
    {
        if ($this->getMailAccount($id) === null) {
            throw ServiceException::of(ErrorCode::mailAccountNotExists());
        }
        $this->validateAccountHasNoTemplate($id);
        $this->accounts->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * MailAccountServiceImpl#deleteMailAccountList：不校验存在，逐个校验没有模板使用，空集合不删。
     *
     * @param list<int> $ids
     */
    public function deleteMailAccountList(?int $operator, array $ids): void
    {
        foreach ($ids as $id) {
            $this->validateAccountHasNoTemplate($id);
        }
        $this->accounts->deleteByIds($this->conn, $ids, $operator);
    }

    private function validateAccountHasNoTemplate(int $accountId): void
    {
        if ($this->templates->countByAccountId($this->conn, $accountId) > 0) {
            throw ServiceException::of(ErrorCode::mailAccountRelateTemplateExists());
        }
    }

    public function getMailAccount(int $id): ?MailAccountDO
    {
        return $this->accounts->selectById($this->conn, $id);
    }

    /**
     * @return list<MailAccountDO>
     */
    public function getMailAccountList(): array
    {
        return $this->accounts->selectList($this->conn);
    }

    /**
     * @param array{mail: ?string, username: ?string} $filter
     * @return array{0: int, 1: list<MailAccountDO>}
     */
    public function getMailAccountPage(PageParam $page, array $filter): array
    {
        return $this->accounts->selectPage($this->conn, $page, $filter);
    }
}
