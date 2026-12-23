//! 验证码生成、一次校验与二次校验，对应 AJ-Captcha 2.0.0 的 `BlockPuzzleCaptchaServiceImpl`、
//! `ClickWordCaptchaServiceImpl` 与 yudao 的 `PictureWordCaptchaServiceImpl`。
//!
//! Redis 格式与 Java 逐字一致：一次 key `RUNNING:CAPTCHA:{token}`（120 秒），
//! 二次 key `RUNNING:CAPTCHA:second-{AES(token---明文, secretKey)}`（180 秒，值为 token）。
//! 未实现 AJ 的请求频率限制（Java 基线 `req-frequency-limit-enable: false`）。
//!
//! 比 AJ 更严的地方（防御性，响应格式不变）：一次校验用 `GETDEL` 原子消费挑战，并发请求只有一个能拿到；
//! `token` 必须是本引擎生成的 32 位小写十六进制，使一次 key 与 `second-` 开头的二次 key 不会互相命中。
//!
//! 文字点选同 AJ，按挑战的点依次比较：多交的点忽略；先比到错点返回 6111，先比到缺少的点按系统异常。

use std::collections::HashSet;

use ab_glyph::FontArc;
use image::{Rgba, RgbaImage};

use super::codec::{Point, decrypt, encrypt, generate_key, parse_point, parse_points};
use super::draw::{
    argb, draw_text, draw_water_mark, from_argb, jpg_base64, png_base64, random_block,
    random_original, random_pic_click,
};
use super::{CaptchaAssets, CaptchaStore};
use crate::common::exception::{Error, Result};

const SECOND_KEY_PREFIX: &str = "RUNNING:CAPTCHA:second-";
/// `RepCodeEnum.API_CAPTCHA_INVALID` 的文案。
pub const CAPTCHA_INVALID: &str = "验证码已失效，请重新获取";

const KEY_PREFIX: &str = "RUNNING:CAPTCHA:";
const EXPIRES_SECONDS: u64 = 120;
const SECOND_EXPIRES_SECONDS: u64 = 180;
/// `slip-offset` 默认 5。
const SLIP_OFFSET: i32 = 5;
/// `font-size` 默认 25（`HAN_ZI_SIZE`），水印字号为其一半。
const HAN_ZI_SIZE: i32 = 25;
const HAN_ZI_SIZE_HALF: i32 = HAN_ZI_SIZE / 2;
/// `click-word-count` 默认 4。
const WORD_COUNT: usize = 4;
/// AJ `ClickWordCaptchaServiceImpl.HAN_ZI`。
const HAN_ZI: &str = "的一了是我不在人们有来他这上着个地到大里说就去子得也和那要下看天时过出小么起你都把好还多没为又可家学只以主会样年想生同老中十从自面前头道它后然走很像见两用她国动进成回什边作对开而己些现山民候经发工向事命给长水几义三声于高手知理眼志点心战二问但身方实吃做叫当住听革打呢真全才四已所敌之最光产情路分总条白话东席次亲如被花口放儿常气五第使写军吧文运再果怎定许快明行因别飞外树物活部门无往船望新带队先力完却站代员机更九您每风级跟笑啊孩万少直意夜比阶连车重便斗马哪化太指变社似士者干石满日决百原拿群究各六本思解立河村八难早论吗根共让相研今其书坐接应关信觉步反处记将千找争领或师结块跑谁草越字加脚紧爱等习阵怕月青半火法题建赶位唱海七女任件感准张团屋离色脸片科倒睛利世刚且由送切星导晚表够整认响雪流未场该并底深刻平伟忙提确近亮轻讲农古黑告界拉名呀土清阳照办史改历转画造嘴此治北必服雨穿内识验传业菜爬睡兴形量咱观苦体众通冲合破友度术饭公旁房极南枪读沙岁线野坚空收算至政城劳落钱特围弟胜教热展包歌类渐强数乡呼性音答哥际旧神座章帮啦受系令跳非何牛取入岸敢掉忽种装顶急林停息句区衣般报叶压慢叔背细";
/// yudao `PictureWordCaptchaServiceImpl.CHARACTERS`。
const PICTURE_CHARS: &[u8] = b"ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

/// 验证码类型，对应前端 `captchaType`。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaptchaType {
    BlockPuzzle,
    ClickWord,
    PictureWord,
}

impl CaptchaType {
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "blockPuzzle" => Some(Self::BlockPuzzle),
            "clickWord" => Some(Self::ClickWord),
            "pictureWord" => Some(Self::PictureWord),
            _ => None,
        }
    }
}

/// AJ `RepCodeEnum` 中用到的项。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RepError {
    pub code: &'static str,
    pub msg: String,
}

impl RepError {
    fn new(code: &'static str, msg: impl Into<String>) -> Self {
        Self {
            code,
            msg: msg.into(),
        }
    }
    pub fn blank(field: &str) -> Self {
        Self::new("0011", format!("{field}不能为空"))
    }
    fn invalid() -> Self {
        Self::new("6110", CAPTCHA_INVALID)
    }
    fn coordinate() -> Self {
        Self::new("6111", "验证失败")
    }
    fn failed() -> Self {
        Self::new("6112", "获取验证码失败,请联系管理员")
    }
    fn error(msg: impl Into<String>) -> Self {
        Self::new("0001", msg)
    }
}

/// 生成结果（`repData` 中有值的字段）。
#[derive(Debug, Default)]
pub struct Generated {
    pub original_image_base64: String,
    pub jigsaw_image_base64: Option<String>,
    pub word_list: Option<Vec<String>>,
    pub token: String,
    pub secret_key: String,
}

fn token() -> String {
    uuid::Uuid::new_v4().simple().to_string()
}

/// `get`：按类型生成。`Ok(Err(..))` 为 AJ 的失败响应。
pub async fn generate(
    store: &dyn CaptchaStore,
    fonts: &CaptchaAssets,
    kind: CaptchaType,
) -> Result<std::result::Result<Generated, RepError>> {
    let built = match kind {
        CaptchaType::BlockPuzzle => block_puzzle(fonts.water_mark_font.as_ref(), &fonts.water_mark),
        CaptchaType::ClickWord => match &fonts.word_font {
            Some(font) => click_word(font, &fonts.water_mark),
            None => Err(RepError::failed()),
        },
        CaptchaType::PictureWord => match &fonts.picture_font {
            Some(font) => picture_word(font),
            None => Err(RepError::failed()),
        },
    };
    let (generated, value) = match built {
        Ok(built) => built,
        Err(error) => return Ok(Err(error)),
    };
    store
        .set(
            &format!("{KEY_PREFIX}{}", generated.token),
            &value,
            EXPIRES_SECONDS,
        )
        .await?;
    Ok(Ok(generated))
}

/// 滑块拼图：x ∈ [200, W-w)，y 固定 5（模板与底图同高）。
fn block_puzzle(
    font: Option<&FontArc>,
    water_mark: &str,
) -> std::result::Result<(Generated, String), RepError> {
    let mut original = random_original();
    draw_water_mark(&mut original, font, water_mark, HAN_ZI_SIZE_HALF);
    // 干扰项 interference-options 基线为 0，不绘制
    let (_, template) = random_block();
    let (width, height) = (original.width() as i32, original.height() as i32);
    let (block_width, block_height) = (template.width() as i32, template.height() as i32);
    let x = if width - block_width <= 0 {
        5
    } else {
        let span = width - block_width - 200;
        if span <= 0 {
            return Err(RepError::failed());
        }
        rand::random_range(0..span) + 200
    };
    let y = if height - block_height <= 0 {
        5
    } else {
        rand::random_range(0..height - block_height) + 5
    };
    let mut jigsaw = RgbaImage::new(template.width(), template.height());
    cut_by_template(&mut original, &template, Some(&mut jigsaw), x);
    let secret_key = generate_key();
    let generated = Generated {
        original_image_base64: jpg_base64(&original).map_err(|_| RepError::failed())?,
        jigsaw_image_base64: Some(png_base64(&jigsaw).map_err(|_| RepError::failed())?),
        word_list: None,
        token: token(),
        secret_key: secret_key.clone(),
    };
    let point = Point { secret_key, x, y };
    Ok((generated, point.to_json()))
}

/// AJ `cutByTemplate`：模板不透明处抠出滑块并在底图留下凹槽，半透明边缘与白色混合。
fn cut_by_template(
    original: &mut RgbaImage,
    template: &RgbaImage,
    mut jigsaw: Option<&mut RgbaImage>,
    x: i32,
) {
    for i in 0..template.width() as i32 {
        for j in 0..template.height() as i32 {
            let ox = x + i;
            if ox < 0 || ox >= original.width() as i32 || j >= original.height() as i32 {
                continue;
            }
            let alpha = u32::from(template.get_pixel(i as u32, j as u32).0[3]);
            if alpha > 200 {
                let source = argb(original.get_pixel(ox as u32, j as u32));
                if let Some(jigsaw) = jigsaw.as_deref_mut() {
                    jigsaw.put_pixel(
                        i as u32,
                        j as u32,
                        from_argb((alpha << 24) | (source & 0x00FF_FFFF)),
                    );
                }
                let groove = groove_color(original, ox, j);
                original.put_pixel(ox as u32, j as u32, groove);
            } else if alpha > 0 {
                let pixel = original.get_pixel(ox as u32, j as u32).0;
                let ratio = alpha as f32 / 255.0;
                let blend = |c: u8| (f32::from(c) * (1.0 - ratio) + 255.0 * ratio) as u8;
                original.put_pixel(
                    ox as u32,
                    j as u32,
                    Rgba([blend(pixel[0]), blend(pixel[1]), blend(pixel[2]), 255]),
                );
                if let Some(jigsaw) = jigsaw.as_deref_mut() {
                    jigsaw.put_pixel(i as u32, j as u32, from_argb((alpha << 24) | 0x00FF_FFFF));
                }
            }
        }
    }
}

/// 凹槽色：3×3 邻域按列读取，跳过每列中间一行，6 个像素求和后除以 8。
fn groove_color(image: &RgbaImage, x: i32, y: i32) -> Rgba<u8> {
    let (width, height) = (image.width() as i32, image.height() as i32);
    let (mut r, mut g, mut b) = (0_u32, 0_u32, 0_u32);
    for tx in x - 1..=x + 1 {
        for (row, ty) in (y - 1..=y + 1).enumerate() {
            if row == 1 {
                continue;
            }
            let px = if tx < 0 {
                -tx
            } else if tx >= width {
                x
            } else {
                tx
            };
            let py = if ty < 0 {
                -ty
            } else if ty >= height {
                y
            } else {
                ty
            };
            let pixel = image.get_pixel(px as u32, py as u32).0;
            r += u32::from(pixel[0]);
            g += u32::from(pixel[1]);
            b += u32::from(pixel[2]);
        }
    }
    Rgba([(r / 8) as u8, (g / 8) as u8, (b / 8) as u8, 255])
}

/// 文字点选：4 个字按列分布，随机去掉前 3 个中的一个，其余 3 个按从左到右的顺序作为答案。
fn click_word(
    font: &FontArc,
    water_mark: &str,
) -> std::result::Result<(Generated, String), RepError> {
    let mut image = random_pic_click();
    let width = image.width() as i32;
    let skip = rand::random_range(1..WORD_COUNT) - 1;
    let chars: Vec<char> = HAN_ZI.chars().collect();
    let mut picked: HashSet<char> = HashSet::new();
    while picked.len() < WORD_COUNT {
        picked.insert(chars[rand::random_range(0..chars.len())]);
    }
    let secret_key = generate_key();
    let average = width / (WORD_COUNT as i32 + 1);
    let mut words = Vec::new();
    let mut points = Vec::new();
    for (index, word) in picked.into_iter().enumerate() {
        let i = index as i32;
        let x = if i == 0 {
            rand::random_range(HAN_ZI_SIZE_HALF + 1..average - HAN_ZI_SIZE_HALF)
        } else {
            rand::random_range(
                average * i + HAN_ZI_SIZE_HALF..average * i + average - HAN_ZI_SIZE_HALF,
            )
        };
        let y = rand::random_range(HAN_ZI_SIZE..image.height() as i32 - HAN_ZI_SIZE);
        let color = [
            rand::random_range(1..255_u8),
            rand::random_range(1..255_u8),
            rand::random_range(1..255_u8),
        ];
        let angle = (rand::random_range(-45..45) as f32).to_radians();
        draw_text(
            &mut image,
            font,
            HAN_ZI_SIZE as f32,
            &word.to_string(),
            (x as f32, y as f32),
            angle,
            color,
        );
        if index != skip {
            words.push(word.to_string());
            points.push(Point {
                secret_key: secret_key.clone(),
                x,
                y,
            });
        }
    }
    draw_water_mark(&mut image, Some(font), water_mark, HAN_ZI_SIZE_HALF);
    let value = format!(
        "[{}]",
        points
            .iter()
            .map(Point::to_json)
            .collect::<Vec<_>>()
            .join(",")
    );
    let generated = Generated {
        original_image_base64: png_base64(&image).map_err(|_| RepError::failed())?,
        jigsaw_image_base64: None,
        word_list: Some(words),
        token: token(),
        secret_key,
    };
    Ok((generated, value))
}

/// 图片文字：4 位大写字母数字，120×40，干扰线与噪点。
fn picture_word(font: &FontArc) -> std::result::Result<(Generated, String), RepError> {
    let text: String = (0..4)
        .map(|_| PICTURE_CHARS[rand::random_range(0..PICTURE_CHARS.len())] as char)
        .collect();
    let (width, height) = (120_u32, 40_u32);
    let color = |min: u8, max: u8| {
        [
            rand::random_range(min..max),
            rand::random_range(min..max),
            rand::random_range(min..max),
        ]
    };
    let background = color(200, 250);
    let mut image = RgbaImage::from_pixel(
        width,
        height,
        Rgba([background[0], background[1], background[2], 255]),
    );
    for _ in 0..10 {
        let line = color(100, 200);
        let (x1, y1) = (
            rand::random_range(0..width as i32),
            rand::random_range(0..height as i32),
        );
        let (x2, y2) = (
            rand::random_range(0..width as i32),
            rand::random_range(0..height as i32),
        );
        draw_line(&mut image, (x1, y1), (x2, y2), line);
    }
    for (i, ch) in text.chars().enumerate() {
        let x = 20 + 20 * i as i32;
        let y = 24 + rand::random_range(0..8);
        let angle = (rand::random_range(-45..45) as f32).to_radians();
        draw_text(
            &mut image,
            font,
            24.0,
            &ch.to_string(),
            (x as f32, y as f32),
            angle,
            color(20, 130),
        );
    }
    for _ in 0..100 {
        let noise = color(0, 255);
        let (x, y) = (rand::random_range(0..width), rand::random_range(0..height));
        image.put_pixel(x, y, Rgba([noise[0], noise[1], noise[2], 255]));
    }
    let secret_key = generate_key();
    let generated = Generated {
        original_image_base64: png_base64(&image).map_err(|_| RepError::failed())?,
        jigsaw_image_base64: None,
        word_list: None,
        token: token(),
        secret_key: secret_key.clone(),
    };
    Ok((generated, format!("{text},{secret_key}")))
}

/// Bresenham 直线（Java2D `drawLine`，1px）。
fn draw_line(
    image: &mut RgbaImage,
    (mut x0, mut y0): (i32, i32),
    (x1, y1): (i32, i32),
    color: [u8; 3],
) {
    let dx = (x1 - x0).abs();
    let dy = -(y1 - y0).abs();
    let (sx, sy) = (if x0 < x1 { 1 } else { -1 }, if y0 < y1 { 1 } else { -1 });
    let mut error = dx + dy;
    loop {
        if x0 >= 0 && y0 >= 0 && (x0 as u32) < image.width() && (y0 as u32) < image.height() {
            image.put_pixel(
                x0 as u32,
                y0 as u32,
                Rgba([color[0], color[1], color[2], 255]),
            );
        }
        if x0 == x1 && y0 == y1 {
            break;
        }
        let doubled = 2 * error;
        if doubled >= dy {
            error += dy;
            x0 += sx;
        }
        if doubled <= dx {
            error += dx;
            y0 += sy;
        }
    }
}

/// 一次校验的结果：成功时为空；失败为 AJ 错误；`Err` 为 Java 侧会变成 500 的情况（解析出 null 后 NPE）。
pub async fn check(
    store: &dyn CaptchaStore,
    kind: CaptchaType,
    token: &str,
    point_json: Option<&str>,
) -> Result<std::result::Result<(), RepError>> {
    if !is_generated_token(token) {
        return Ok(Err(RepError::invalid()));
    }
    let key = format!("{KEY_PREFIX}{token}");
    let Some(stored) = store.take(&key).await? else {
        return Ok(Err(RepError::invalid()));
    };

    let (plain, secret_key) = match kind {
        CaptchaType::PictureWord => {
            let mut parts = stored.splitn(2, ',');
            let code = parts.next().unwrap_or_default().to_owned();
            let secret_key = parts.next().unwrap_or_default().to_owned();
            let Some(user_code) = point_json else {
                return Ok(Err(RepError::coordinate()));
            };
            if !code.eq_ignore_ascii_case(user_code) {
                return Ok(Err(RepError::coordinate()));
            }
            (user_code.to_owned(), secret_key)
        }
        CaptchaType::BlockPuzzle | CaptchaType::ClickWord => {
            let expected = match kind {
                CaptchaType::BlockPuzzle => parse_point(&stored).map(|point| vec![Some(point)]),
                _ => Some(parse_points(&stored)),
            };
            let expected = expected.ok_or_else(|| Error::internal("验证码缓存格式不正确"))?;
            let secret_key = expected
                .first()
                .and_then(|point| point.as_ref())
                .map(|point| point.secret_key.clone())
                .ok_or_else(|| Error::internal("验证码缓存格式不正确"))?;
            let plain = match decrypt(point_json.unwrap_or_default(), &secret_key) {
                Ok(Some(plain)) => plain,
                // Java：解密结果为 null → 解析为 null → 访问坐标时 NPE，按系统异常处理
                Ok(None) => return Err(Error::internal("验证码坐标为空")),
                Err(message) => return Ok(Err(RepError::error(message))),
            };
            let actual: Vec<Option<Point>> = match kind {
                CaptchaType::BlockPuzzle => vec![parse_point(&plain)],
                _ => parse_points(&plain),
            };
            // 同 Java，按挑战的点逐个比较：多交的点忽略，少交时取不到点，按系统异常
            let tolerance = if kind == CaptchaType::BlockPuzzle {
                SLIP_OFFSET
            } else {
                HAN_ZI_SIZE
            };
            for (index, expected) in expected.iter().enumerate() {
                let expected = expected
                    .as_ref()
                    .ok_or_else(|| Error::internal("验证码缓存格式不正确"))?;
                let actual = actual
                    .get(index)
                    .and_then(|point| point.as_ref())
                    .ok_or_else(|| Error::internal("验证码坐标格式不正确"))?;
                let passed = point_matches(kind, actual, expected, tolerance);
                if !passed {
                    return Ok(Err(RepError::coordinate()));
                }
            }
            (plain, secret_key)
        }
    };
    let value = match encrypt(&format!("{token}---{plain}"), &secret_key) {
        Ok(value) => value,
        Err(message) => return Ok(Err(RepError::error(message))),
    };
    store
        .set(
            &format!("{SECOND_KEY_PREFIX}{value}"),
            token,
            SECOND_EXPIRES_SECONDS,
        )
        .await?;
    Ok(Ok(()))
}

/// 坐标比较：与挑战的差值不超过容差（i64 计算，不会溢出）。
fn point_matches(kind: CaptchaType, actual: &Point, expected: &Point, tolerance: i32) -> bool {
    let (x, y) = (i64::from(actual.x), i64::from(actual.y));
    let (ex, ey) = (i64::from(expected.x), i64::from(expected.y));
    let tolerance = i64::from(tolerance);
    if kind == CaptchaType::BlockPuzzle {
        (x - ex).abs() <= tolerance && y == ey
    } else {
        (x - ex).abs() <= tolerance && (y - ey).abs() <= tolerance
    }
}

/// 本引擎生成的挑战 token：`Uuid::simple`，32 位小写十六进制。
fn is_generated_token(token: &str) -> bool {
    token.len() == 32
        && token
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

/// 二次校验，对应 `AbstractCaptchaService#verification`：只看二次 key 是否存在，存在即删除。
///
/// Java 是 `EXISTS` + `DEL` 两步；这里用删除结果判断，并发重放时只有一个请求能通过。
/// 通过返回 `Ok(Ok(()))`，不通过返回 `Ok(Err(repMsg))`。
pub async fn verification(
    store: &dyn CaptchaStore,
    captcha_verification: &str,
) -> Result<std::result::Result<(), &'static str>> {
    if captcha_verification.is_empty() {
        return Ok(Err("captchaVerification不能为空"));
    }
    if store
        .delete(&format!("{SECOND_KEY_PREFIX}{captcha_verification}"))
        .await?
    {
        Ok(Ok(()))
    } else {
        Ok(Err(CAPTCHA_INVALID))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn block_puzzle_point_range_and_cut() {
        for _ in 0..20 {
            let (generated, value) = block_puzzle(None, "芋道源码").unwrap();
            let point = parse_point(&value).unwrap();
            assert!((200..=262).contains(&point.x), "{value}");
            assert_eq!(point.y, 5);
            assert_eq!(point.secret_key, generated.secret_key);
            assert_eq!(generated.token.len(), 32);
            assert!(generated.jigsaw_image_base64.is_some());
        }
    }

    /// 内存版存储：`take` 在一把锁内读删，模拟 Redis `GETDEL` 的原子性。
    #[derive(Default)]
    struct MemoryStore(std::sync::Mutex<std::collections::HashMap<String, String>>);

    impl CaptchaStore for MemoryStore {
        fn set<'a>(
            &'a self,
            key: &'a str,
            value: &'a str,
            _: u64,
        ) -> crate::security::BoxFuture<'a, Result<()>> {
            self.0
                .lock()
                .unwrap()
                .insert(key.to_owned(), value.to_owned());
            Box::pin(async { Ok(()) })
        }
        fn take<'a>(
            &'a self,
            key: &'a str,
        ) -> crate::security::BoxFuture<'a, Result<Option<String>>> {
            let value = self.0.lock().unwrap().remove(key);
            Box::pin(async move { Ok(value) })
        }
        fn delete<'a>(&'a self, key: &'a str) -> crate::security::BoxFuture<'a, Result<bool>> {
            let removed = self.0.lock().unwrap().remove(key).is_some();
            Box::pin(async move { Ok(removed) })
        }
    }

    const TOKEN: &str = "0123456789abcdef0123456789abcdef";

    /// 放一个滑块挑战（x=230, y=5），返回密钥。
    fn put_block(store: &MemoryStore) -> String {
        let key = super::super::codec::generate_key();
        let point = Point {
            secret_key: key.clone(),
            x: 230,
            y: 5,
        };
        store
            .0
            .lock()
            .unwrap()
            .insert(format!("{KEY_PREFIX}{TOKEN}"), point.to_json());
        key
    }

    fn answer(key: &str, x: &str, y: &str) -> String {
        encrypt(&format!("{{\"x\":{x},\"y\":{y}}}"), key).unwrap()
    }

    #[tokio::test]
    async fn block_puzzle_rejects_overflowing_and_out_of_range_points() {
        for (x, y) in [
            ("-2147483648", "5"),
            ("2147483878", "5"),
            ("1e300", "5"),
            ("-1e300", "5"),
            ("230", "-2147483648"),
            ("311", "5"),
            ("230", "156"),
            ("NaN", "5"),
        ] {
            let store = MemoryStore::default();
            let key = put_block(&store);
            let result = check(
                &store,
                CaptchaType::BlockPuzzle,
                TOKEN,
                Some(&answer(&key, x, y)),
            )
            .await
            .unwrap();
            assert_eq!(
                result.unwrap_err().code,
                RepError::coordinate().code,
                "{x},{y}"
            );
            // 挑战已被消费，失败也不能重试
            assert!(store.0.lock().unwrap().is_empty());
        }
    }

    /// 滑块横向相差 5 以内且纵向相等才通过，小数先截断；点选横纵各相差 25 以内。
    #[tokio::test]
    async fn point_tolerance_boundaries() {
        for (x, y, passed) in [
            ("225", "5", true),
            ("235", "5", true),
            ("235.9", "5.9", true),
            ("224", "5", false),
            ("236", "5", false),
            ("230", "4", false),
            ("230", "6", false),
        ] {
            let store = MemoryStore::default();
            let key = put_block(&store);
            let point_json = answer(&key, x, y);
            let result = check(&store, CaptchaType::BlockPuzzle, TOKEN, Some(&point_json))
                .await
                .unwrap();
            assert_eq!(result.is_ok(), passed, "{x},{y}");
        }
        let point = |x, y| Point {
            secret_key: String::new(),
            x,
            y,
        };
        for (x, y, passed) in [
            (75, 55, true),
            (125, 105, true),
            (74, 80, false),
            (126, 80, false),
            (100, 54, false),
            (100, 106, false),
        ] {
            let (actual, expected) = (point(x, y), point(100, 80));
            assert_eq!(
                point_matches(CaptchaType::ClickWord, &actual, &expected, HAN_ZI_SIZE),
                passed,
                "{x},{y}"
            );
        }
    }

    #[tokio::test]
    async fn block_puzzle_passes_once_and_ticket_is_single_use() {
        let store = MemoryStore::default();
        let key = put_block(&store);
        let point_json = answer(&key, "233", "5");
        check(&store, CaptchaType::BlockPuzzle, TOKEN, Some(&point_json))
            .await
            .unwrap()
            .unwrap();
        // 同一挑战第二次校验：已消费
        let again = check(&store, CaptchaType::BlockPuzzle, TOKEN, Some(&point_json))
            .await
            .unwrap();
        assert_eq!(again.unwrap_err().code, RepError::invalid().code);
        let ticket = encrypt(&format!("{TOKEN}---{{\"x\":233,\"y\":5}}"), &key).unwrap();
        assert_eq!(verification(&store, &ticket).await.unwrap(), Ok(()));
        assert_eq!(
            verification(&store, &ticket).await.unwrap(),
            Err(CAPTCHA_INVALID)
        );
        // 只有空串算没传，纯空白按票据不存在处理
        assert_eq!(
            verification(&store, "").await.unwrap(),
            Err("captchaVerification不能为空")
        );
        assert_eq!(
            verification(&store, "  ").await.unwrap(),
            Err(CAPTCHA_INVALID)
        );
    }

    #[tokio::test]
    async fn concurrent_checks_issue_one_ticket() {
        let store = std::sync::Arc::new(MemoryStore::default());
        let key = put_block(&store);
        let mut tasks = Vec::new();
        for x in 228..236 {
            let (store, point_json) = (store.clone(), answer(&key, &x.to_string(), "5"));
            tasks.push(tokio::spawn(async move {
                check(
                    store.as_ref(),
                    CaptchaType::BlockPuzzle,
                    TOKEN,
                    Some(&point_json),
                )
                .await
                .unwrap()
                .is_ok()
            }));
        }
        let mut passed = 0;
        for task in tasks {
            passed += usize::from(task.await.unwrap());
        }
        assert_eq!(passed, 1);
        let tickets = store
            .0
            .lock()
            .unwrap()
            .keys()
            .filter(|key| key.starts_with(SECOND_KEY_PREFIX))
            .count();
        assert_eq!(tickets, 1);
    }

    #[tokio::test]
    async fn check_token_cannot_reach_second_level_keys() {
        let store = MemoryStore::default();
        let ticket_key = format!("{SECOND_KEY_PREFIX}abc");
        store
            .0
            .lock()
            .unwrap()
            .insert(ticket_key.clone(), TOKEN.to_owned());
        for token in ["second-abc", "", "0123456789ABCDEF0123456789ABCDEF", "../x"] {
            let result = check(&store, CaptchaType::BlockPuzzle, token, Some("x"))
                .await
                .unwrap();
            assert_eq!(
                result.unwrap_err().code,
                RepError::invalid().code,
                "{token}"
            );
        }
        assert!(store.0.lock().unwrap().contains_key(&ticket_key));
    }

    #[tokio::test]
    async fn click_word_ignores_extra_points_and_fails_on_missing() {
        let store = MemoryStore::default();
        let key = super::super::codec::generate_key();
        let points: Vec<String> = [(20, 30), (80, 40), (150, 60)]
            .iter()
            .map(|(x, y)| {
                Point {
                    secret_key: key.clone(),
                    x: *x,
                    y: *y,
                }
                .to_json()
            })
            .collect();
        let stored = format!("[{}]", points.join(","));
        // 先比到不对的点时为 6111，比到缺少的点时为系统异常；都不签发票据，挑战作废
        for (answer_points, code) in [
            ("[]", None),
            ("[{\"x\":20,\"y\":30},{\"x\":80,\"y\":40}]", None),
            (
                "[{\"x\":120,\"y\":30},{\"x\":80,\"y\":40}]",
                Some(RepError::coordinate().code),
            ),
            (
                "[{\"x\":120,\"y\":30},{\"x\":20,\"y\":30},{\"x\":80,\"y\":40},{\"x\":150,\"y\":60}]",
                Some(RepError::coordinate().code),
            ),
        ] {
            store
                .0
                .lock()
                .unwrap()
                .insert(format!("{KEY_PREFIX}{TOKEN}"), stored.clone());
            let point_json = encrypt(answer_points, &key).unwrap();
            let result = check(&store, CaptchaType::ClickWord, TOKEN, Some(&point_json)).await;
            assert_eq!(
                result.ok().map(|result| result.unwrap_err().code),
                code,
                "{answer_points}"
            );
            assert!(store.0.lock().unwrap().is_empty(), "{answer_points}");
        }
        store
            .0
            .lock()
            .unwrap()
            .insert(format!("{KEY_PREFIX}{TOKEN}"), stored.clone());
        let extra = encrypt(
            "[{\"x\":20,\"y\":30},{\"x\":80,\"y\":40},{\"x\":150,\"y\":60},{\"x\":1,\"y\":1}]",
            &key,
        )
        .unwrap();
        check(&store, CaptchaType::ClickWord, TOKEN, Some(&extra))
            .await
            .unwrap()
            .unwrap();
        store
            .0
            .lock()
            .unwrap()
            .insert(format!("{KEY_PREFIX}{TOKEN}"), stored);
        let ok = encrypt(
            "[{\"x\":22,\"y\":31},{\"x\":79,\"y\":45},{\"x\":150,\"y\":60}]",
            &key,
        )
        .unwrap();
        check(&store, CaptchaType::ClickWord, TOKEN, Some(&ok))
            .await
            .unwrap()
            .unwrap();
    }

    #[test]
    fn mode_parses_all_three_single_types() {
        use super::super::CaptchaMode;
        assert_eq!(
            CaptchaMode::parse("pictureWord"),
            Some(CaptchaMode::Single(CaptchaType::PictureWord))
        );
        assert_eq!(
            CaptchaMode::parse("clickWord"),
            Some(CaptchaMode::Single(CaptchaType::ClickWord))
        );
        assert_eq!(
            CaptchaMode::parse("blockPuzzle"),
            Some(CaptchaMode::Single(CaptchaType::BlockPuzzle))
        );
        assert_eq!(CaptchaMode::parse("default"), Some(CaptchaMode::Default));
        assert_eq!(CaptchaMode::parse("PictureWord"), None);
    }

    #[test]
    fn embedded_fonts_cover_all_captcha_characters() {
        let assets =
            super::super::CaptchaAssets::load(&super::super::CaptchaConfig::default()).unwrap();
        let word = assets.word_font.as_ref().unwrap();
        assert!(super::super::assets::missing_glyphs(word, HAN_ZI).is_empty());
        assert!(super::super::assets::missing_glyphs(word, "芋道源码").is_empty());
        let picture = assets.picture_font.as_ref().unwrap();
        assert!(
            super::super::assets::missing_glyphs(
                picture,
                std::str::from_utf8(PICTURE_CHARS).unwrap()
            )
            .is_empty()
        );
        // 配置了读不了的字体文件：启动失败，不静默降级
        let config = super::super::CaptchaConfig {
            font: Some("/nonexistent/font.ttf".into()),
            ..Default::default()
        };
        assert!(super::super::CaptchaAssets::load(&config).is_err());
    }

    #[test]
    fn groove_darkens_to_three_quarters() {
        let image = RgbaImage::from_pixel(3, 3, Rgba([200, 100, 40, 255]));
        assert_eq!(groove_color(&image, 1, 1), Rgba([150, 75, 30, 255]));
    }
}
