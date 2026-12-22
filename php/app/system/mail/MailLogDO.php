<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\db\Db;
use app\framework\web\json\RawJson;
use app\system\notify\NotifyJson;

/**
 * system_mail_log 的一行（Java MailLogDO，表不带租户）。收件人三列按 StringListTypeHandler 存逗号连接的文本，
 * template_params 是 JSON 对象（JacksonTypeHandler），读取时才解析。
 */
final readonly class MailLogDO
{
    public function __construct(
        public int $id,
        public ?int $userId,
        public ?int $userType,
        public ?string $toMails,
        public ?string $ccMails,
        public ?string $bccMails,
        public int $accountId,
        public string $fromMail,
        public int $templateId,
        public string $templateCode,
        public ?string $templateNickname,
        public string $templateTitle,
        public string $templateContent,
        public ?string $templateParams,
        public int $sendStatus,
        public ?\DateTimeImmutable $sendTime,
        public ?string $sendMessageId,
        public ?string $sendException,
        public ?\DateTimeImmutable $createTime,
    ) {}

    /**
     * @param array<string, mixed> $row
     */
    public static function fromRow(array $row, \DateTimeZone $zone): self
    {
        $string = static fn(string $column): ?string => $row[$column] === null ? null : (string) $row[$column];
        $int = static fn(string $column): ?int => $row[$column] === null ? null : (int) $row[$column];

        return new self(
            (int) $row['id'],
            $int('user_id'),
            $int('user_type'),
            $string('to_mails'),
            $string('cc_mails'),
            $string('bcc_mails'),
            (int) $row['account_id'],
            (string) $row['from_mail'],
            (int) $row['template_id'],
            (string) $row['template_code'],
            $string('template_nickname'),
            (string) $row['template_title'],
            (string) $row['template_content'],
            $string('template_params'),
            (int) $row['send_status'],
            Db::parseTime($string('send_time'), $zone),
            $string('send_message_id'),
            $string('send_exception'),
            Db::parseTime($string('create_time'), $zone),
        );
    }

    /**
     * MailLogRespVO：收件人列按 StrUtil.splitTrim 拆分，templateParams 按库里的 JSON 读回后再写出。
     *
     * @return array{
     *     id: int, userId: ?int, userType: ?int, toMails: list<string>|null, ccMails: list<string>|null,
     *     bccMails: list<string>|null, accountId: int, fromMail: string, templateId: int, templateCode: string,
     *     templateNickname: ?string, templateTitle: string, templateContent: string, templateParams: ?RawJson,
     *     sendStatus: int, sendTime: ?\DateTimeImmutable, sendMessageId: ?string, sendException: ?string,
     *     createTime: ?\DateTimeImmutable,
     * }
     */
    public function toRespVO(): array
    {
        $params = NotifyJson::decodeTemplateParams($this->templateParams);

        return [
            'id' => $this->id,
            'userId' => $this->userId,
            'userType' => $this->userType,
            'toMails' => self::splitMails($this->toMails),
            'ccMails' => self::splitMails($this->ccMails),
            'bccMails' => self::splitMails($this->bccMails),
            'accountId' => $this->accountId,
            'fromMail' => $this->fromMail,
            'templateId' => $this->templateId,
            'templateCode' => $this->templateCode,
            'templateNickname' => $this->templateNickname,
            'templateTitle' => $this->templateTitle,
            'templateContent' => $this->templateContent,
            'templateParams' => $params === null ? null : new RawJson(NotifyJson::write($params)),
            'sendStatus' => $this->sendStatus,
            'sendTime' => $this->sendTime,
            'sendMessageId' => $this->sendMessageId,
            'sendException' => $this->sendException,
            'createTime' => $this->createTime,
        ];
    }

    /**
     * StringListTypeHandler#getResult：NULL 为 null；否则按逗号拆分、去掉首尾的 Hutool 空白（CharUtil.isBlankChar）并丢弃
     * 空项（StrUtil.splitTrim）。
     *
     * @return list<string>|null
     */
    public static function splitMails(?string $text): ?array
    {
        if ($text === null) {
            return null;
        }
        $blank = '[\t\n\x{0B}\f\r\x{1C}-\x{1F}\p{Zs}\p{Zl}\p{Zp}\x{FEFF}\x{202A}\x{0000}\x{3164}\x{2800}\x{200C}\x{180E}]';
        $list = [];
        foreach (explode(',', $text) as $item) {
            $trimmed = preg_replace('/^' . $blank . '+|' . $blank . '+\z/u', '', $item) ?? $item;
            if ($trimmed !== '') {
                $list[] = $trimmed;
            }
        }

        return $list;
    }
}
