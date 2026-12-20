<?php

declare(strict_types=1);

namespace app\system\mail;

use app\framework\common\exception\ServiceException;
use app\framework\config\YudaoConfig;
use app\framework\db\Db;
use app\framework\security\LoginUser;
use app\framework\tenant\TenantScope;
use app\framework\web\AfterResponse;
use app\framework\web\PageParam;
use app\system\Enums;
use app\system\ErrorCode;
use app\system\mail\jsoup\Jsoup;
use app\system\mail\smtp\SmtpEnvelope;
use app\system\mail\smtp\SmtpOptions;
use app\system\mail\smtp\SmtpSender;
use app\system\mail\smtp\SmtpSendException;
use app\system\notify\NotifyJson;
use app\system\user\AdminUserRepository;
use Psr\Log\LoggerInterface;
use think\db\ConnectionInterface;

/**
 * 邮件发送与日志（Java MailSendServiceImpl、MailLogServiceImpl，同 Go `mail/service.go`）。
 *
 * 发送在请求内校验并写日志：模板开启时写 INIT 日志，SMTP 投递在响应发出之后执行（AfterResponse，对应 Java
 * MailProducer → MailSendConsumer 的异步发送），否则写 IGNORE 日志、不发送。
 */
final class MailSendService
{
    public const int SEND_STATUS_INIT = 0;
    public const int SEND_STATUS_SUCCESS = 10;
    public const int SEND_STATUS_FAILURE = 20;
    public const int SEND_STATUS_IGNORE = 30;

    /** 投递中预期之外的错误（不在 SmtpSender 里，如账号转换、信封构造）写进 send_exception 的原因，不带异常原文。 */
    public const string SEND_INTERNAL_ERROR = '邮件发送失败：内部错误';

    public function __construct(
        private readonly ConnectionInterface $conn,
        private readonly MailTemplateRepository $templates,
        private readonly MailAccountRepository $accounts,
        private readonly MailLogRepository $logs,
        private readonly AdminUserRepository $users,
        private readonly AfterResponse $afterResponse,
        private readonly YudaoConfig $config,
        private readonly LoggerInterface $logger,
        private readonly SmtpOptions $smtpOptions = new SmtpOptions(),
    ) {}

    /**
     * MailSendServiceImpl#sendSingleMailToAdmin（MailTemplateController#sendMail：按当前管理员发送）。管理员的邮箱按请求
     * 租户读取、不套数据权限。
     *
     * @param list<?string> $toMails
     * @param list<?string> $ccMails
     * @param list<?string> $bccMails
     */
    public function sendSingleMailToAdmin(?int $operator, ?int $userId, TenantScope $scope, array $toMails, array $ccMails, array $bccMails, string $templateCode, ?\stdClass $templateParams): int
    {
        $lookup = fn(int $id): ?string => $this->users->selectById($this->conn, $scope, $id)?->email;

        return $this->sendSingleMail($operator, $toMails, $ccMails, $bccMails, $userId, LoginUser::USER_TYPE_ADMIN, $lookup, $templateCode, $templateParams);
    }

    /**
     * MailSendServiceImpl#sendSingleMail：模板 → 账号 → 参数；用户自己的邮箱（合法时）排在收件人最前，非法邮箱按 Hutool
     * Validator.isEmail 丢弃并去重；没有收件人时报 1_002_025_001。这些校验都在写日志之前。模板开启时写 INIT 日志并在
     * 响应后发送，否则写 IGNORE 日志不发送。日志的 template_title 是模板原标题，正文是替换参数并经 Jsoup 处理后的 HTML。
     *
     * @param list<?string> $toMails
     * @param list<?string> $ccMails
     * @param list<?string> $bccMails
     * @param (\Closure(int): ?string)|null $userMailLookup
     */
    public function sendSingleMail(
        ?int $operator,
        array $toMails,
        array $ccMails,
        array $bccMails,
        ?int $userId,
        ?int $userType,
        ?\Closure $userMailLookup,
        string $templateCode,
        ?\stdClass $templateParams,
    ): int {
        $template = $this->templates->selectByCode($this->conn, $templateCode);
        if ($template === null) {
            throw ServiceException::of(ErrorCode::mailTemplateNotExists());
        }
        $account = $this->accounts->selectById($this->conn, $template->accountId);
        if ($account === null) {
            throw ServiceException::of(ErrorCode::mailAccountNotExists());
        }
        self::validateTemplateParams($template, $templateParams);
        $userMail = null;
        if ($userId !== null && $userType === LoginUser::USER_TYPE_ADMIN && $userMailLookup !== null) {
            $userMail = $userMailLookup($userId); // 会员不在首版范围内
        }
        $to = self::mailSet($userMail === null ? $toMails : [$userMail, ...$toMails]);
        $cc = self::mailSet($ccMails);
        $bcc = self::mailSet($bccMails);
        if ($to === []) {
            throw ServiceException::of(ErrorCode::mailSendMailNotExists());
        }
        $isSend = $template->status === Enums::STATUS_ENABLE;
        $title = self::formatMailTitle($template->title, $templateParams);
        $content = Jsoup::formatHtml(NotifyJson::formatContent($template->content, $templateParams));
        // templateParams 为 null 时不写该列（NOT_NULL 字段策略），由数据库报 template_params 没有默认值
        $logId = $this->logs->insert($this->conn, [
            'user_id' => $userId, 'user_type' => $userType, 'to_mails' => implode(',', $to), 'cc_mails' => implode(',', $cc),
            'bcc_mails' => implode(',', $bcc), 'account_id' => $account->id, 'from_mail' => $account->mail,
            'template_id' => $template->id, 'template_code' => $template->code, 'template_nickname' => $template->nickname,
            'template_title' => $template->title, 'template_content' => $content,
            'template_params' => $templateParams === null ? null : NotifyJson::write($templateParams),
            'send_status' => $isSend ? self::SEND_STATUS_INIT : self::SEND_STATUS_IGNORE,
        ], $operator);
        if ($isSend) {
            $accountId = $account->id;
            $nickname = $template->nickname;
            $this->afterResponse->defer('doSendMail', function () use ($operator, $logId, $accountId, $nickname, $title, $content, $to, $cc, $bcc): void {
                $this->doSendMail($operator, $logId, $accountId, $nickname, $title, $content, $to, $cc, $bcc);
            });
        }

        return $logId;
    }

    /**
     * LinkedHashSet<String>：保持首次出现的顺序，只收 Validator.isEmail 合法的地址，null 成员略过。
     *
     * @param list<?string> $mails
     * @return list<string>
     */
    public static function mailSet(array $mails): array
    {
        $set = [];
        foreach ($mails as $mail) {
            if ($mail !== null && HutoolEmail::isEmail($mail) && !in_array($mail, $set, true)) {
                $set[] = $mail;
            }
        }

        return $set;
    }

    /**
     * MailSendServiceImpl#validateTemplateParams：模板的每个参数名都要有非 null 的值；templateParams 为 null 而模板有参数时
     * Java 空指针，按系统异常。
     */
    public static function validateTemplateParams(MailTemplateDO $template, ?\stdClass $templateParams): void
    {
        $keys = NotifyJson::decodeParams($template->params);
        if ($keys === null) {
            throw new \RuntimeException('邮件模板 ' . $template->id . ' 的 params 为 null');
        }
        foreach ($keys as $key) {
            if ($templateParams === null) {
                throw new \RuntimeException('邮件模板 ' . $template->code . ' 有参数，templateParams 为 null');
            }
            if ($key === null) {
                throw ServiceException::of(ErrorCode::mailSendTemplateParamMiss(), 'null');
            }
            if (($templateParams->{$key} ?? null) === null) {
                throw ServiceException::of(ErrorCode::mailSendTemplateParamMiss(), $key);
            }
        }
    }

    /**
     * MailSendServiceImpl#formatMailTitle：替换参数后按 Java 的替换链依次反转义 HTML 实体（不解析 HTML）：`&amp;lt;` 先变成
     * `&lt;` 再变成 `<`。
     */
    public static function formatMailTitle(string $title, ?\stdClass $params): string
    {
        $formatted = NotifyJson::formatContent($title, $params);
        foreach ([['&amp;', '&'], ['&lt;', '<'], ['&gt;', '>'], ['&quot;', '"'], ['&#39;', "'"], ['&nbsp;', ' ']] as [$from, $to]) {
            $formatted = str_replace($from, $to, $formatted);
        }

        return $formatted;
    }

    /**
     * 一次投递写回邮件日志的列（MailSendServiceImpl#doSendMail 的 try / catch Exception → updateMailSendResult）：成功为
     * SUCCESS 与 Message-ID；失败为 FAILURE 与受控的原因——SmtpSendException 的「SMTP 阶段 + 归一化原因」，其它异常为
     * SEND_INTERNAL_ERROR（Java 写 getRootCauseMessage，可能带服务端原文与本地细节，这里不写）。第二项是失败的异常（成功时
     * 为 null），只用来记录类名。
     *
     * @param \Closure(): string $send
     * @return array{0: array{send_status: int, send_message_id?: string, send_exception?: string}, 1: ?\Throwable}
     */
    public static function deliveryResult(\Closure $send): array
    {
        try {
            return [['send_status' => self::SEND_STATUS_SUCCESS, 'send_message_id' => $send()], null];
        } catch (SmtpSendException $e) {
            return [['send_status' => self::SEND_STATUS_FAILURE, 'send_exception' => $e->getMessage()], $e];
        } catch (\Throwable $e) {
            return [['send_status' => self::SEND_STATUS_FAILURE, 'send_exception' => self::SEND_INTERNAL_ERROR], $e];
        }
    }

    /**
     * MailSendServiceImpl#doSendMail（MailSendConsumer 异步执行）：重新读取账号（读不到时 Java 在 try 之外抛出，日志停在
     * INIT）；发送成功写 SUCCESS 与 Message-ID，失败（含预期之外的异常）写 FAILURE 与受控原因（deliveryResult）。投递失败与
     * 「结果写回日志失败」分开记录：后者的应用日志注明要写的是成功还是失败结果，邮件日志此时仍为 INIT。
     *
     * @param list<string> $to
     * @param list<string> $cc
     * @param list<string> $bcc
     */
    public function doSendMail(?int $operator, int $logId, int $accountId, ?string $nickname, string $title, string $content, array $to, array $cc, array $bcc): void
    {
        try {
            $account = $this->accounts->selectById($this->conn, $accountId);
        } catch (\Throwable $e) {
            $this->logger->error('[doSendMail][读取邮箱账号失败]', ['logId' => $logId, 'exception' => $e::class]);

            return;
        }
        if ($account === null) {
            $this->logger->error('[doSendMail][邮箱账号不存在]', ['logId' => $logId, 'accountId' => $accountId]);

            return;
        }
        [$values, $error] = self::deliveryResult(fn(): string => SmtpSender::send(
            $this->smtpOptions,
            $account->smtpAccount(),
            new SmtpEnvelope($nickname ?? '', $account->mail, $to, $cc, $bcc, $title, $content, $this->config->now()),
        ));
        if ($error !== null) {
            // SmtpSendException 的消息已是受控原因；预期之外的异常只记类名
            $cause = $error instanceof SmtpSendException ? $error->getPrevious() : $error;
            if ($cause === null) {
                $this->logger->warning('[doSendMail][发送邮件失败]', ['logId' => $logId, 'error' => $values['send_exception'] ?? '']);
            } else {
                $this->logger->error('[doSendMail][发送邮件异常]', ['logId' => $logId, 'error' => $values['send_exception'] ?? '', 'exception' => $cause::class]);
            }
        }
        $values['send_time'] = Db::formatTime($this->config->now());
        try {
            $this->logs->updateById($this->conn, $logId, $values, $operator);
        } catch (\Throwable $e) {
            $message = $values['send_status'] === self::SEND_STATUS_SUCCESS ? '[doSendMail][邮件已发送，写入发送成功结果失败]' : '[doSendMail][邮件发送失败，写入发送失败结果失败]';
            $this->logger->error($message, ['logId' => $logId, 'sendStatus' => $values['send_status'], 'exception' => $e::class]);
        }
    }

    public function getMailLog(int $id): ?MailLogDO
    {
        return $this->logs->selectById($this->conn, $id);
    }

    /**
     * @param array{userId: ?int, userType: ?int, toMail: ?string, accountId: ?int, templateId: ?int, sendStatus: ?int, sendTime: array{0: ?\DateTimeImmutable, 1: ?\DateTimeImmutable}} $filter
     * @return array{0: int, 1: list<MailLogDO>}
     */
    public function getMailLogPage(PageParam $page, array $filter): array
    {
        return $this->logs->selectPage($this->conn, $page, $filter);
    }
}
