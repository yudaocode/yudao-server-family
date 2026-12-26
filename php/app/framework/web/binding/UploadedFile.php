<?php

declare(strict_types=1);

namespace app\framework\web\binding;

/**
 * multipart 请求里带文件名的部件（Spring MultipartFile）：filename 是 getOriginalFilename()（按 Spring
 * ContentDisposition 取），content 是部件内容，size 是 getSize()。
 */
final readonly class UploadedFile
{
    /** 类型错误文案里的 Java 类名。 */
    public const string JAVA_TYPE = 'org.springframework.web.multipart.support.StandardMultipartHttpServletRequest$StandardMultipartFile';

    public int $size;

    public function __construct(
        public string $filename,
        public string $content,
    ) {
        $this->size = strlen($content);
    }
}
