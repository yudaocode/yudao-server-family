<?php

declare(strict_types=1);

namespace app\system\mail\jsoup;

/**
 * 标签表与 HtmlTagOptions（对应 Go jsoup.go 的「标签表」一节）。
 */
final class Tags
{
    public const VOID = ['meta' => true, 'link' => true, 'base' => true, 'frame' => true, 'img' => true, 'br' => true,
        'wbr' => true, 'embed' => true, 'hr' => true, 'input' => true, 'keygen' => true, 'col' => true, 'area' => true,
        'basefont' => true, 'bgsound' => true, 'param' => true, 'source' => true, 'track' => true];
    public const DATA = ['iframe' => true, 'noembed' => true, 'noframes' => true, 'script' => true, 'style' => true,
        'xmp' => true];
    public const RCDATA = ['title' => true, 'textarea' => true];
    public const SCOPE = ['applet' => true, 'caption' => true, 'html' => true, 'marquee' => true, 'object' => true,
        'select' => true, 'table' => true, 'td' => true, 'template' => true, 'th' => true];
    public const MATH_SCOPE = ['annotation-xml' => true, 'mi' => true, 'mn' => true, 'mo' => true, 'ms' => true,
        'mtext' => true];
    public const SVG_SCOPE = ['desc' => true, 'foreignobject' => true, 'title' => true];
    public const LIST_SCOPE = ['ol' => true, 'ul' => true];
    public const BUTTON_SCOPE = ['button' => true];
    public const TABLE_SCOPE = ['html' => true, 'table' => true, 'template' => true];
    public const IMPLIED_END = ['dd' => true, 'dt' => true, 'li' => true, 'optgroup' => true, 'option' => true,
        'p' => true, 'rb' => true, 'rp' => true, 'rt' => true, 'rtc' => true];
    public const THOROUGH = ['caption' => true, 'colgroup' => true, 'dd' => true, 'dt' => true, 'li' => true,
        'optgroup' => true, 'option' => true, 'p' => true, 'rb' => true, 'rp' => true, 'rt' => true, 'rtc' => true,
        'tbody' => true, 'td' => true, 'tfoot' => true, 'th' => true, 'thead' => true, 'tr' => true];
    public const SPECIAL = ['address' => true, 'applet' => true, 'area' => true, 'article' => true, 'aside' => true,
        'base' => true, 'basefont' => true, 'bgsound' => true, 'blockquote' => true, 'body' => true, 'br' => true,
        'button' => true, 'caption' => true, 'center' => true, 'col' => true, 'colgroup' => true, 'dd' => true,
        'details' => true, 'dir' => true, 'div' => true, 'dl' => true, 'dt' => true, 'embed' => true,
        'fieldset' => true, 'figcaption' => true, 'figure' => true, 'footer' => true, 'form' => true, 'frame' => true,
        'frameset' => true, 'h1' => true, 'h2' => true, 'h3' => true, 'h4' => true, 'h5' => true, 'h6' => true,
        'head' => true, 'header' => true, 'hgroup' => true, 'hr' => true, 'html' => true, 'iframe' => true,
        'img' => true, 'input' => true, 'keygen' => true, 'li' => true, 'link' => true, 'listing' => true,
        'main' => true, 'marquee' => true, 'menu' => true, 'meta' => true, 'nav' => true, 'noembed' => true,
        'noframes' => true, 'noscript' => true, 'object' => true, 'ol' => true, 'p' => true, 'param' => true,
        'plaintext' => true, 'pre' => true, 'script' => true, 'search' => true, 'section' => true, 'select' => true,
        'source' => true, 'style' => true, 'summary' => true, 'table' => true, 'tbody' => true, 'td' => true,
        'template' => true, 'textarea' => true, 'tfoot' => true, 'th' => true, 'thead' => true, 'title' => true,
        'tr' => true, 'track' => true, 'ul' => true, 'wbr' => true, 'xmp' => true];

    public const OPT_SCOPE = 1;
    public const OPT_LIST_SCOPE = 2;
    public const OPT_BUTTON_SCOPE = 4;
    public const OPT_TABLE_SCOPE = 8;
    public const OPT_IMPLIED_END = 16;
    public const OPT_THOROUGH = 32;
    public const OPT_SPECIAL = 64;

    /** @var array<string, int> */
    private static array $htmlOpts = [];

    public static function options(string $norm, string $ns): int
    {
        if ($ns === Node::NS_HTML) {
            if (isset(self::$htmlOpts[$norm])) {
                return self::$htmlOpts[$norm];
            }
            $opts = 0;
            if (isset(self::IMPLIED_END[$norm])) {
                $opts |= self::OPT_IMPLIED_END;
            }
            if (isset(self::THOROUGH[$norm])) {
                $opts |= self::OPT_THOROUGH;
            }
            if (isset(self::SCOPE[$norm])) {
                $opts |= self::OPT_SCOPE;
            }
            if (isset(self::LIST_SCOPE[$norm])) {
                $opts |= self::OPT_LIST_SCOPE;
            }
            if (isset(self::BUTTON_SCOPE[$norm])) {
                $opts |= self::OPT_BUTTON_SCOPE;
            }
            if (isset(self::TABLE_SCOPE[$norm])) {
                $opts |= self::OPT_TABLE_SCOPE;
            }
            if (isset(self::SPECIAL[$norm])) {
                $opts |= self::OPT_SPECIAL;
            }
            if (\count(self::$htmlOpts) < 4096) {
                self::$htmlOpts[$norm] = $opts;
            }
            return $opts;
        }
        if ($ns === Node::NS_MATH) {
            return isset(self::MATH_SCOPE[$norm]) ? self::OPT_SCOPE | self::OPT_SPECIAL : 0;
        }
        if ($ns === Node::NS_SVG) {
            return isset(self::SVG_SCOPE[$norm]) ? self::OPT_SCOPE | self::OPT_SPECIAL : 0;
        }
        return 0;
    }
}
