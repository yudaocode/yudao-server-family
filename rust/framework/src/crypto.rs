//! 字段加解密，对应 Java `EncryptTypeHandler`（Hutool `SecureUtil.aes(key)`：AES/ECB/PKCS5Padding，Base64）。

/// Java `mybatis-plus.encryptor.password` 的默认值。
pub const DEFAULT_ENCRYPTOR_PASSWORD: &str = "XDV71a+xqStEA3WH";

/// 加密为 Base64，对应 `EncryptTypeHandler#encrypt`。密钥须为 16 字节（AES-128）。
pub fn encrypt(plain: &str, key: &str) -> Result<String, String> {
    crate::captcha::codec::encrypt(plain, key)
}

/// 解密 Base64 密文，对应 `EncryptTypeHandler#decrypt`。
pub fn decrypt(encrypted: &str, key: &str) -> Result<Option<String>, String> {
    crate::captcha::codec::decrypt(encrypted, key)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip_with_java_default_key() {
        let encrypted = encrypt("123456", DEFAULT_ENCRYPTOR_PASSWORD).unwrap();
        assert_eq!(
            decrypt(&encrypted, DEFAULT_ENCRYPTOR_PASSWORD)
                .unwrap()
                .as_deref(),
            Some("123456")
        );
    }
}
