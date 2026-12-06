<?php

declare(strict_types=1);

namespace app\framework\captcha;

/**
 * 验证码出图（GD）。底图原样取自 Java 基线 yudao-module-system/src/main/resources/images（MIT，见
 * assets/LICENSE-images.txt）；字体是 Noto Sans SC Bold、Noto Sans Bold 的子集（SIL OFL 1.1，见 assets/fonts/）。
 *
 * GD 的 FreeType 按 96 DPI 换算字号：Java2D 的像素字号乘 0.75 得到 GD 的磅值；GD 的角度是逆时针，Java2D 的旋转
 * 在屏幕坐标里顺时针为正，所以取相反数。
 */
final class CaptchaImages
{
    private const float PX_TO_PT = 0.75;

    public static function assetPath(string $relative): string
    {
        return __DIR__ . '/assets/' . $relative;
    }

    /**
     * 随机取一张底图并复制成可写的真彩色图。
     */
    public static function pick(string $dir): \GdImage
    {
        $files = glob(self::assetPath($dir) . '/*.png');
        if ($files === false || $files === []) {
            throw new \RuntimeException('验证码图片目录 ' . $dir . ' 为空');
        }
        sort($files);

        return self::load($files[random_int(0, count($files) - 1)]);
    }

    public static function load(string $file): \GdImage
    {
        $source = imagecreatefrompng($file);
        if ($source === false) {
            throw new \RuntimeException('解码验证码图片失败');
        }
        $width = imagesx($source);
        $height = imagesy($source);
        $target = self::canvas($width, $height);
        imagecopy($target, $source, 0, 0, 0, 0, $width, $height);

        return $target;
    }

    /**
     * 透明的真彩色画布。
     */
    public static function canvas(int $width, int $height): \GdImage
    {
        $image = imagecreatetruecolor(max(1, $width), max(1, $height));
        if ($image === false) {
            throw new \RuntimeException('创建画布失败');
        }
        imagealphablending($image, false);
        imagesavealpha($image, true);
        imagefill($image, 0, 0, self::color($image, 0, 0, 0, 0));

        return $image;
    }

    /**
     * 分配颜色；alpha255 为 0（透明）到 255（不透明）。
     */
    public static function color(\GdImage $image, int $r, int $g, int $b, int $alpha255 = 255): int
    {
        $color = imagecolorallocatealpha(
            $image,
            max(0, min(255, $r)),
            max(0, min(255, $g)),
            max(0, min(255, $b)),
            127 - intdiv(max(0, min(255, $alpha255)) * 127, 255),
        );

        return $color === false ? 0 : $color;
    }

    /**
     * @return array{0: int, 1: int, 2: int, 3: int} r、g、b、alpha（0–255，255 不透明）
     */
    public static function rgba(\GdImage $image, int $x, int $y): array
    {
        $value = imagecolorat($image, $x, $y);
        if ($value === false) {
            return [0, 0, 0, 0];
        }
        $alpha127 = ($value >> 24) & 0x7F;

        return [($value >> 16) & 0xFF, ($value >> 8) & 0xFF, $value & 0xFF, (int) round((127 - $alpha127) * 255 / 127)];
    }

    /**
     * 按 Java2D 语义绘制文字：size 为像素字号，(x, y) 为基线起点，angle 为绕起点顺时针旋转的角度（度）。
     *
     * @param array{0: int, 1: int, 2: int} $rgb
     */
    public static function drawText(\GdImage $image, string $font, float $size, string $text, int $x, int $y, int $angle, array $rgb): void
    {
        imagealphablending($image, true);
        imagettftext($image, $size * self::PX_TO_PT, -$angle, $x, $y, self::color($image, $rgb[0], $rgb[1], $rgb[2]), $font, $text);
        imagealphablending($image, false);
    }

    /**
     * 水印：白色、HAN_ZI_SIZE / 2 字号，位于右下角（AJ getEnOrChLength：多字节字符按「中文」计）。
     */
    public static function drawWaterMark(\GdImage $image, string $font, string $text, int $halfSize): void
    {
        if ($text === '') {
            return;
        }
        $chinese = 0;
        $english = 0;
        foreach (mb_str_split($text) as $char) {
            strlen($char) > 1 ? ++$chinese : ++$english;
        }
        $width = $halfSize * $chinese + 5 + $english * 8;
        self::drawText($image, $font, $halfSize, $text, imagesx($image) - $width, imagesy($image) - $halfSize + 7, 0, [255, 255, 255]);
    }

    public static function pngBase64(\GdImage $image): string
    {
        ob_start();
        imagepng($image);

        return base64_encode((string) ob_get_clean());
    }

    /**
     * JPG 没有透明通道，先铺到不透明底上（ImageIO 默认质量约 0.75）。
     */
    public static function jpgBase64(\GdImage $image): string
    {
        $width = imagesx($image);
        $height = imagesy($image);
        $opaque = imagecreatetruecolor($width, $height);
        if ($opaque === false) {
            throw new \RuntimeException('创建画布失败');
        }
        for ($y = 0; $y < $height; ++$y) {
            for ($x = 0; $x < $width; ++$x) {
                [$r, $g, $b] = self::rgba($image, $x, $y);
                imagesetpixel($opaque, $x, $y, ($r << 16) | ($g << 8) | $b);
            }
        }
        ob_start();
        imagejpeg($opaque, null, 75);

        return base64_encode((string) ob_get_clean());
    }
}
