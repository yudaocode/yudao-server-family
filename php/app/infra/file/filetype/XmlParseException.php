<?php

declare(strict_types=1);

namespace app\infra\file\filetype;

/**
 * XML 序言与根元素解析时的致命错误。malformed 为真表示字符转换失败（Tika 随后把数据截半重试），否则是普通的格式错误。
 */
final class XmlParseException extends \RuntimeException
{
    public function __construct(public readonly bool $malformed = false)
    {
        parent::__construct($malformed ? 'filetype: malformed character in xml' : 'filetype: xml fatal error');
    }
}
