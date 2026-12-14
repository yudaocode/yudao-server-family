<?php

declare(strict_types=1);

namespace app\system\mail\smtp;

/**
 * 发送失败：消息只有「SMTP 阶段 + 归一化原因（+ 数值应答码）」，不含服务端回复原文与底层错误（写进邮件日志的
 * send_exception）。
 */
final class SmtpSendException extends \RuntimeException {}
