use std::borrow::Cow;

use validator::{ValidationError, ValidationErrors};

#[derive(Default)]
pub struct Violations {
    errors: ValidationErrors,
}

impl Violations {
    pub fn new() -> Self {
        Self::default()
    }

    /// `ok` 为假时登记字段错误；同一字段的多条错误按登记顺序保留。
    pub fn check(
        &mut self,
        field: &'static str,
        ok: bool,
        message: impl Into<Cow<'static, str>>,
    ) -> &mut Self {
        if !ok {
            self.errors.add(
                field,
                ValidationError::new("invalid").with_message(message.into()),
            );
        }
        self
    }

    pub fn finish(self) -> Result<(), ValidationErrors> {
        if self.errors.is_empty() {
            Ok(())
        } else {
            Err(self.errors)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::Violations;

    #[test]
    fn keeps_all_messages_of_a_field() {
        let mut violations = Violations::new();
        violations
            .check("a", false, "first")
            .check("a", false, "second");
        let errors = violations.finish().unwrap_err();
        let messages: Vec<String> = errors.field_errors()["a"]
            .iter()
            .filter_map(|error| error.message.as_ref().map(ToString::to_string))
            .collect();
        assert_eq!(messages, ["first", "second"]);
    }
}
