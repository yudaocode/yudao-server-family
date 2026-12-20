<?php

declare(strict_types=1);

namespace app\infra\enums;

/**
 * 代码生成字段的表单控件（CodegenColumnHtmlTypeEnum）。
 */
final class CodegenColumnHtmlType
{
    /** 文本框。 */
    public const string INPUT = 'input';
    /** 文本域。 */
    public const string TEXTAREA = 'textarea';
    /** 下拉框。 */
    public const string SELECT = 'select';
    /** 单选框。 */
    public const string RADIO = 'radio';
    /** 复选框。 */
    public const string CHECKBOX = 'checkbox';
    /** 日期控件。 */
    public const string DATETIME = 'datetime';
    /** 上传图片。 */
    public const string IMAGE_UPLOAD = 'imageUpload';
    /** 上传文件。 */
    public const string FILE_UPLOAD = 'fileUpload';
    /** 富文本控件。 */
    public const string EDITOR = 'editor';
}
