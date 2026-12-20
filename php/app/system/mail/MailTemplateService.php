<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\common\exception\ServiceException;
use app\framework\web\PageParam;
use app\system\enums\ErrorCode;
use app\system\notify\NotifyJson;
use think\db\ConnectionInterface;

/**
 * 邮件模板（Java MailTemplateServiceImpl）。Java 按编码缓存模板（Redis mail_template，修改、删除时清理）；PHP 每次查库
 * （同 Go）。
 */
final class MailTemplateService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly MailTemplateRepository $templates,
    ) {}

    /**
     * MailTemplateServiceImpl#parseTemplateTitleAndContentParams：标题的参数名（可重复）在前，再接内容里标题没有的参数名
     * （内容内部同样去重）。
     *
     * @return list<string>
     */
    public static function parseTitleAndContentParams(string $title, string $content): array
    {
        $params = NotifyJson::parseTemplateContentParams($title);
        foreach (NotifyJson::parseTemplateContentParams($content) as $param) {
            if (!in_array($param, $params, true)) {
                $params[] = $param;
            }
        }

        return $params;
    }

    /**
     * MailTemplateServiceImpl#createMailTemplate：编码唯一，不校验账号是否存在。
     */
    public function createMailTemplate(?int $operator, MailTemplateSaveReqVO $req): int
    {
        $this->validateCodeUnique(null, $req->code);

        return $this->templates->insert($this->conn, [
            'id' => $req->id, 'name' => $req->name, 'code' => $req->code, 'account_id' => $req->accountId,
            'nickname' => $req->nickname, 'title' => $req->title, 'content' => $req->content,
            'params' => NotifyJson::encodeParams(self::parseTitleAndContentParams($req->title, $req->content)),
            'status' => $req->status, 'remark' => $req->remark,
        ], $operator);
    }

    /**
     * MailTemplateServiceImpl#updateMailTemplate：校验存在 → 编码唯一；nickname、remark 为 null 时不写。
     */
    public function updateMailTemplate(?int $operator, MailTemplateSaveReqVO $req): void
    {
        if ($req->id === null) {
            throw ServiceException::of(ErrorCode::mailTemplateNotExists());
        }
        $this->validateTemplateExists($req->id);
        $this->validateCodeUnique($req->id, $req->code);
        $values = [
            'name' => $req->name, 'code' => $req->code, 'account_id' => $req->accountId, 'title' => $req->title,
            'content' => $req->content, 'status' => $req->status,
            'params' => NotifyJson::encodeParams(self::parseTitleAndContentParams($req->title, $req->content)),
        ];
        if ($req->nickname !== null) {
            $values['nickname'] = $req->nickname;
        }
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->templates->updateById($this->conn, $req->id, $values, $operator);
    }

    /**
     * MailTemplateServiceImpl#validateCodeUnique（selectByCode 为 selectOne，多行时报错）。
     */
    private function validateCodeUnique(?int $id, string $code): void
    {
        $found = $this->templates->selectByCode($this->conn, $code);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::mailTemplateCodeExists(), $code);
        }
    }

    public function deleteMailTemplate(?int $operator, int $id): void
    {
        $this->validateTemplateExists($id);
        $this->templates->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * MailTemplateServiceImpl#deleteMailTemplateList：不校验存在，空集合不删。
     *
     * @param list<int> $ids
     */
    public function deleteMailTemplateList(?int $operator, array $ids): void
    {
        $this->templates->deleteByIds($this->conn, $ids, $operator);
    }

    private function validateTemplateExists(int $id): void
    {
        if ($this->getMailTemplate($id) === null) {
            throw ServiceException::of(ErrorCode::mailTemplateNotExists());
        }
    }

    public function getMailTemplate(int $id): ?MailTemplateDO
    {
        return $this->templates->selectById($this->conn, $id);
    }

    /**
     * @param array{status: ?int, code: ?string, name: ?string, accountId: ?int, createTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}} $filter
     * @return array{0: int, 1: list<MailTemplateDO>}
     */
    public function getMailTemplatePage(PageParam $page, array $filter): array
    {
        return $this->templates->selectPage($this->conn, $page, $filter);
    }

    /**
     * @return list<MailTemplateDO>
     */
    public function getMailTemplateListByStatus(int $status): array
    {
        return $this->templates->selectListByStatus($this->conn, $status);
    }
}
