//! 验证码图片的绘制：底图资源、文字（可旋转）、编码为 Base64，对应 AJ `ImageUtils` 与 Java2D 的用法。

use std::io::Cursor;
use std::path::Path;
use std::sync::LazyLock;

use ab_glyph::{Font, FontArc, FontVec, PxScale, ScaleFont, point};
use base64::Engine;
use base64::engine::general_purpose::STANDARD;
use image::{ImageFormat, Rgba, RgbaImage};

/// 底图资源，取自 Java 基线 `yudao-module-system/src/main/resources/images`（随仓库 MIT 许可）。
macro_rules! assets {
    ($($path:literal),* $(,)?) => {
        [$(include_bytes!(concat!(env!("CARGO_MANIFEST_DIR"), "/resources/captcha/", $path)) as &[u8]),*]
    };
}

const JIGSAW_ORIGINAL: [&[u8]; 9] = assets!(
    "jigsaw/original/bg1.png",
    "jigsaw/original/bg2.png",
    "jigsaw/original/bg3.png",
    "jigsaw/original/bg4.png",
    "jigsaw/original/bg5.png",
    "jigsaw/original/bg6.png",
    "jigsaw/original/bg7.png",
    "jigsaw/original/bg8.png",
    "jigsaw/original/bg9.png",
);
const JIGSAW_BLOCK: [&[u8]; 4] = assets!(
    "jigsaw/slidingBlock/1.png",
    "jigsaw/slidingBlock/2.png",
    "jigsaw/slidingBlock/3.png",
    "jigsaw/slidingBlock/4.png",
);
const PIC_CLICK: [&[u8]; 10] = assets!(
    "pic-click/bg1.png",
    "pic-click/bg2.png",
    "pic-click/bg3.png",
    "pic-click/bg4.png",
    "pic-click/bg5.png",
    "pic-click/bg6.png",
    "pic-click/bg7.png",
    "pic-click/bg8.png",
    "pic-click/bg9.png",
    "pic-click/bg10.png",
);

fn decode_all(list: &[&[u8]]) -> Vec<RgbaImage> {
    list.iter()
        .map(|bytes| {
            image::load_from_memory_with_format(bytes, ImageFormat::Png)
                .expect("内置的验证码图片应能解码")
                .to_rgba8()
        })
        .collect()
}

static ORIGINALS: LazyLock<Vec<RgbaImage>> = LazyLock::new(|| decode_all(&JIGSAW_ORIGINAL));
static BLOCKS: LazyLock<Vec<RgbaImage>> = LazyLock::new(|| decode_all(&JIGSAW_BLOCK));
static PIC_CLICKS: LazyLock<Vec<RgbaImage>> = LazyLock::new(|| decode_all(&PIC_CLICK));

fn pick(list: &[RgbaImage]) -> RgbaImage {
    list[rand::random_range(0..list.len())].clone()
}

pub(crate) fn random_original() -> RgbaImage {
    pick(&ORIGINALS)
}

/// 随机滑块模板，返回下标以便干扰项选取不同模板。
pub(crate) fn random_block() -> (usize, RgbaImage) {
    let index = rand::random_range(0..BLOCKS.len());
    (index, BLOCKS[index].clone())
}

pub(crate) fn random_pic_click() -> RgbaImage {
    pick(&PIC_CLICKS)
}

/// 从文件加载字体；`.ttc` 取第一个字体。
pub(crate) fn load_font(path: &Path) -> Option<FontArc> {
    let bytes = std::fs::read(path).ok()?;
    FontVec::try_from_vec_and_index(bytes, 0)
        .ok()
        .map(FontArc::new)
}

/// 按 Java2D 语义绘制文字：`size` 为字号（1pt = 1px），`(x, y)` 为基线起点，
/// `angle` 为绕起点的旋转角（弧度，屏幕坐标顺时针为正）。
pub(crate) fn draw_text(
    image: &mut RgbaImage,
    font: &FontArc,
    size: f32,
    text: &str,
    (x, y): (f32, f32),
    angle: f32,
    color: [u8; 3],
) {
    let units_per_em = font.units_per_em().unwrap_or(1000.0);
    let scale = PxScale::from(size * font.height_unscaled() / units_per_em);
    let scaled = font.as_scaled(scale);
    let (sin, cos) = angle.sin_cos();
    let mut pen = 0.0_f32;
    for ch in text.chars() {
        let id = font.glyph_id(ch);
        let glyph = id.with_scale_and_position(scale, point(pen, 0.0));
        pen += scaled.h_advance(id);
        let Some(outlined) = font.outline_glyph(glyph) else {
            continue;
        };
        let bounds = outlined.px_bounds();
        let width = bounds.width().ceil() as usize;
        let height = bounds.height().ceil() as usize;
        if width == 0 || height == 0 {
            continue;
        }
        let mut coverage = vec![0.0_f32; width * height];
        outlined.draw(|gx, gy, value| {
            let index = gy as usize * width + gx as usize;
            if let Some(slot) = coverage.get_mut(index) {
                *slot = value;
            }
        });
        // 目标区域：字形四角旋转后的包围盒
        let corners = [
            (bounds.min.x, bounds.min.y),
            (bounds.max.x, bounds.min.y),
            (bounds.min.x, bounds.max.y),
            (bounds.max.x, bounds.max.y),
        ];
        let rotated: Vec<(f32, f32)> = corners
            .iter()
            .map(|(cx, cy)| (x + cx * cos - cy * sin, y + cx * sin + cy * cos))
            .collect();
        let min_x = rotated.iter().map(|p| p.0).fold(f32::MAX, f32::min).floor() as i64;
        let max_x = rotated.iter().map(|p| p.0).fold(f32::MIN, f32::max).ceil() as i64;
        let min_y = rotated.iter().map(|p| p.1).fold(f32::MAX, f32::min).floor() as i64;
        let max_y = rotated.iter().map(|p| p.1).fold(f32::MIN, f32::max).ceil() as i64;
        for ty in min_y.max(0)..max_y.min(i64::from(image.height())) {
            for tx in min_x.max(0)..max_x.min(i64::from(image.width())) {
                // 逆旋转回字形坐标，最近邻取覆盖率
                let dx = tx as f32 + 0.5 - x;
                let dy = ty as f32 + 0.5 - y;
                let sx = dx * cos + dy * sin - bounds.min.x;
                let sy = -dx * sin + dy * cos - bounds.min.y;
                if sx < 0.0 || sy < 0.0 {
                    continue;
                }
                let (sx, sy) = (sx as usize, sy as usize);
                if sx >= width || sy >= height {
                    continue;
                }
                let alpha = coverage[sy * width + sx].clamp(0.0, 1.0);
                if alpha <= 0.0 {
                    continue;
                }
                let pixel = image.get_pixel_mut(tx as u32, ty as u32);
                for channel in 0..3 {
                    let base = f32::from(pixel.0[channel]);
                    pixel.0[channel] =
                        (base + (f32::from(color[channel]) - base) * alpha).round() as u8;
                }
            }
        }
    }
}

/// AJ `getEnOrChLength`：多字节字符按「中文」计，`(HAN_ZI_SIZE / 2) * 中文数 + 5 + 英文数 * 8`。
pub(crate) fn water_mark_width(text: &str, half_size: i32) -> i32 {
    let (chinese, english) = text.chars().fold((0, 0), |(c, e), ch| {
        if ch.len_utf8() > 1 {
            (c + 1, e)
        } else {
            (c, e + 1)
        }
    });
    half_size * chinese + 5 + english * 8
}

/// 画水印：白色、`HAN_ZI_SIZE / 2` 字号，位于右下角。
pub(crate) fn draw_water_mark(
    image: &mut RgbaImage,
    font: Option<&FontArc>,
    text: &str,
    half_size: i32,
) {
    let Some(font) = font else {
        return;
    };
    let x = image.width() as i32 - water_mark_width(text, half_size);
    let y = image.height() as i32 - half_size + 7;
    draw_text(
        image,
        font,
        half_size as f32,
        text,
        (x as f32, y as f32),
        0.0,
        [255, 255, 255],
    );
}

pub(crate) fn png_base64(image: &RgbaImage) -> Result<String, image::ImageError> {
    let mut bytes = Cursor::new(Vec::new());
    image.write_to(&mut bytes, ImageFormat::Png)?;
    Ok(STANDARD.encode(bytes.into_inner()))
}

/// JPG 没有透明通道，先转为 RGB（ImageIO 默认质量约 0.75）。
pub(crate) fn jpg_base64(image: &RgbaImage) -> Result<String, image::ImageError> {
    let rgb = image::DynamicImage::ImageRgba8(image.clone()).to_rgb8();
    let mut bytes = Cursor::new(Vec::new());
    image::codecs::jpeg::JpegEncoder::new_with_quality(&mut bytes, 75).encode_image(&rgb)?;
    Ok(STANDARD.encode(bytes.into_inner()))
}

pub(crate) fn argb(pixel: &Rgba<u8>) -> u32 {
    u32::from(pixel.0[3]) << 24
        | u32::from(pixel.0[0]) << 16
        | u32::from(pixel.0[1]) << 8
        | u32::from(pixel.0[2])
}

pub(crate) fn from_argb(value: u32) -> Rgba<u8> {
    Rgba([
        (value >> 16) as u8,
        (value >> 8) as u8,
        value as u8,
        (value >> 24) as u8,
    ])
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn assets_have_expected_sizes() {
        assert!(
            ORIGINALS
                .iter()
                .all(|image| image.dimensions() == (310, 155))
        );
        assert!(BLOCKS.iter().all(|image| image.dimensions() == (47, 155)));
        assert!(
            PIC_CLICKS
                .iter()
                .all(|image| image.dimensions() == (310, 155))
        );
        assert_eq!(water_mark_width("芋道源码", 12), 53);
    }
}
