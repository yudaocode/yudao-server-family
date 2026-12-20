<?php

declare(strict_types=1);

namespace app\system\notify;

use app\framework\common\exception\ServiceException;
use app\framework\security\LoginUser;
use app\framework\tenant\TenantScope;
use app\framework\web\PageParam;
use app\system\Enums;
use app\system\ErrorCode;
use think\db\ConnectionInterface;

/**
 * 站内信模板与发送（Java NotifyTemplateServiceImpl、NotifySendServiceImpl）。Java 按编码取模板时经 Redis 缓存
 * （@Cacheable notify_template），模板的修改、删除清空整个缓存；PHP 每次查库（php/AGENTS.md 第 13 节）。
 */
final class NotifyTemplateService
{
    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly NotifyTemplateRepository $repository,
        private readonly NotifyMessageRepository $messages,
    ) {}

    /**
     * NotifyTemplateServiceImpl#createNotifyTemplate：请求里带 id 时照写（BeanUtils 同名复制），参数名从内容解析；
     * params 列 varchar(255)，参数名的 JSON 超长时写库失败（系统异常）。
     */
    public function createNotifyTemplate(?int $operator, NotifyTemplateSaveReqVO $req): int
    {
        $this->validateNotifyTemplateCodeDuplicate(null, $req->code);

        return $this->repository->insert($this->conn, [
            'id' => $req->id, 'name' => $req->name, 'code' => $req->code, 'type' => $req->type, 'nickname' => $req->nickname,
            'content' => $req->content, 'params' => NotifyJson::encodeParams(NotifyJson::parseTemplateContentParams($req->content)),
            'status' => $req->status, 'remark' => $req->remark,
        ], $operator);
    }

    /**
     * NotifyTemplateServiceImpl#updateNotifyTemplate：id 为 null 时 selectById 查不到，报模板不存在；remark 为 null 时不写。
     */
    public function updateNotifyTemplate(?int $operator, NotifyTemplateSaveReqVO $req): void
    {
        if ($req->id === null) {
            throw ServiceException::of(ErrorCode::notifyTemplateNotExists());
        }
        $this->validateNotifyTemplateExists($req->id);
        $this->validateNotifyTemplateCodeDuplicate($req->id, $req->code);
        $values = [
            'name' => $req->name, 'code' => $req->code, 'type' => $req->type, 'nickname' => $req->nickname, 'content' => $req->content,
            'params' => NotifyJson::encodeParams(NotifyJson::parseTemplateContentParams($req->content)), 'status' => $req->status,
        ];
        if ($req->remark !== null) {
            $values['remark'] = $req->remark;
        }
        $this->repository->updateById($this->conn, $req->id, $values, $operator);
    }

    public function deleteNotifyTemplate(?int $operator, int $id): void
    {
        $this->validateNotifyTemplateExists($id);
        $this->repository->deleteByIds($this->conn, [$id], $operator);
    }

    /**
     * NotifyTemplateServiceImpl#deleteNotifyTemplateList：不校验是否存在；null 成员匹配不到行。
     *
     * @param list<int> $ids
     */
    public function deleteNotifyTemplateList(?int $operator, array $ids): void
    {
        $this->repository->deleteByIds($this->conn, $ids, $operator);
    }

    public function getNotifyTemplate(int $id): ?NotifyTemplateDO
    {
        return $this->repository->selectById($this->conn, $id);
    }

    /**
     * @param array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable} $createTime
     * @return array{0: int, 1: list<NotifyTemplateDO>}
     */
    public function getNotifyTemplatePage(PageParam $page, ?string $code, ?string $name, ?int $status, array $createTime): array
    {
        return $this->repository->selectPage($this->conn, $page, $code, $name, $status, $createTime);
    }

    /**
     * @return list<NotifyTemplateDO>
     */
    public function getNotifyTemplateListByStatus(int $status): array
    {
        return $this->repository->selectListByStatus($this->conn, $status);
    }

    /**
     * NotifyTemplateController#sendNotify：userType 只有会员（1）按会员发送，其它都按管理员；随后
     * NotifySendServiceImpl#sendSingleNotify：模板关闭时不发送、返回 null；参数按模板内容里的参数名逐个校验不为 null；
     * 内容按 StrUtil.format 格式化。templateParams 为 null 而模板有参数时 Java 空指针，没有参数时写库违反
     * template_params 的 NOT NULL，都按系统异常。站内信写入请求的租户。
     */
    public function sendSingleNotify(TenantScope $tenant, ?int $operator, NotifyTemplateSendReqVO $req): ?int
    {
        $userType = $req->userType === LoginUser::USER_TYPE_MEMBER ? LoginUser::USER_TYPE_MEMBER : LoginUser::USER_TYPE_ADMIN;
        $template = $this->repository->selectByCode($this->conn, $req->templateCode);
        if ($template === null) {
            throw ServiceException::of(ErrorCode::notifyTemplateNotExists());
        }
        if ($template->status === Enums::STATUS_DISABLE) {
            return null;
        }
        $params = NotifyJson::decodeParams($template->params);
        if ($params === null) {
            throw new \RuntimeException('站内信模板的 params 为 null');
        }
        $values = $req->templateParams === null ? null : get_object_vars($req->templateParams);
        foreach ($params as $key) {
            if ($values === null) {
                throw new \RuntimeException('站内信模板有参数，templateParams 为 null');
            }
            // 历史数据里的 null 参数名：Map#get(null) 为 null，报「模板参数(null)缺失」
            if ($key === null) {
                throw ServiceException::of(ErrorCode::notifySendTemplateParamMiss(), 'null');
            }
            if (($values[$key] ?? null) === null) {
                throw ServiceException::of(ErrorCode::notifySendTemplateParamMiss(), $key);
            }
        }

        // templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报 template_params 没有默认值
        return $this->messages->insert($this->conn, $tenant, [
            'user_id' => $req->userId, 'user_type' => $userType, 'template_id' => $template->id, 'template_code' => $template->code,
            'template_type' => $template->type, 'template_nickname' => $template->nickname,
            'template_content' => NotifyJson::formatContent($template->content, $req->templateParams),
            'template_params' => $req->templateParams === null ? null : NotifyJson::write($req->templateParams),
            'read_status' => 0,
        ], $operator);
    }

    private function validateNotifyTemplateExists(int $id): void
    {
        if ($this->repository->selectById($this->conn, $id) === null) {
            throw ServiceException::of(ErrorCode::notifyTemplateNotExists());
        }
    }

    private function validateNotifyTemplateCodeDuplicate(?int $id, string $code): void
    {
        $found = $this->repository->selectFirstByCode($this->conn, $code);
        if ($found !== null && ($id === null || $found->id !== $id)) {
            throw ServiceException::of(ErrorCode::notifyTemplateCodeDuplicate(), $code);
        }
    }
}
