//! 邮件模板的参数解析与内容格式化，对应 Java `MailTemplateServiceImpl#parseTemplateTitleAndContentParams`、
//! `#formatMailTemplateContent`，`MailSendServiceImpl#formatMailTitle`，以及 Hutool `Validator.isEmail`。

use std::collections::BTreeMap;
use std::sync::LazyLock;

use regex::Regex;
use scraper::{ElementRef, Html, Node};
use serde_json::Value;

use crate::notify::{format_template_content, parse_template_content_params};

/// 先取标题里的参数（按出现顺序，标题内不去重），再追加内容里尚未出现的参数。
pub(super) fn parse_title_and_content_params(title: &str, content: &str) -> Vec<String> {
    let mut params = parse_template_content_params(title);
    for param in parse_template_content_params(content) {
        if !params.contains(&param) {
            params.push(param);
        }
    }
    params
}

/// Hutool `StrUtil.format(template, map)`，与站内信共用。
pub(super) fn format_params(template: &str, params: &BTreeMap<String, Value>) -> String {
    format_template_content(template, params)
}

/// 标题是纯文本：替换参数后按 Java 的替换链反转义常见 HTML 实体（`&amp;` 只替换一次）。
pub(super) fn format_mail_title(title: &str, params: &BTreeMap<String, Value>) -> String {
    let formatted = format_params(title, params);
    if formatted.is_empty() {
        return formatted;
    }
    formatted
        .replace("&amp;", "&")
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", "\"")
        .replace("&#39;", "'")
        .replace("&nbsp;", " ")
}

/// 替换参数后按 HTML5 解析：完整文档（含 doctype、html、head、body 标签）整篇输出，
/// 片段按 `<body>` 上下文解析、只输出片段。所有 `<pre>` 改为不带属性的 `<div>`，
/// `<pre>` 内恰好只有一个 `<code>` 子节点时同时去掉 `<code>` 的属性。
///
/// Java 用 Jsoup（`prettyPrint(false)`），这里用 html5ever 解析与序列化，测试用例的期望值取自 Jsoup 1.24.1
/// 实际输出。已知差异：布尔属性写作 `disabled=""`（Jsoup 为 `disabled`）。
pub(super) fn format_mail_template_content(
    content: &str,
    params: &BTreeMap<String, Value>,
) -> String {
    static FULL_DOCUMENT: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?i)<(?:!doctype|html|head|body)[\s/>]").expect("合法的正则")
    });
    let formatted = format_params(content, params);
    if formatted.is_empty() {
        return formatted;
    }
    let full_document = FULL_DOCUMENT.is_match(&formatted);
    let mut html = if full_document {
        Html::parse_document(&formatted)
    } else {
        Html::parse_fragment(&formatted)
    };
    rewrite_pre(&mut html);
    if full_document {
        document_html(&html)
    } else {
        // 片段的根是 <html>，其子节点即 Jsoup `body().html()` 的内容
        html.root_element().inner_html()
    }
}

/// 整篇输出（Jsoup `document.outerHtml()`）：doctype 自己序列化（html5ever 会丢掉 PUBLIC/SYSTEM 标识），
/// 元素与注释按 HTML5 序列化。
fn document_html(html: &Html) -> String {
    let mut out = String::new();
    for child in html.tree.root().children() {
        match child.value() {
            Node::Doctype(doctype) => out.push_str(&doctype_html(doctype)),
            Node::Comment(comment) => {
                out.push_str("<!--");
                out.push_str(comment);
                out.push_str("-->");
            }
            Node::Element(_) => {
                if let Some(element) = ElementRef::wrap(child) {
                    out.push_str(&element.html());
                }
            }
            _ => {}
        }
    }
    out
}

/// Jsoup `DocumentType#outerHtmlHead`（HTML 语法）：没有 PUBLIC/SYSTEM 标识时写小写 `<!doctype`。
fn doctype_html(doctype: &scraper::node::Doctype) -> String {
    let (name, public_id, system_id) = (doctype.name(), doctype.public_id(), doctype.system_id());
    let mut out = String::from(if public_id.is_empty() && system_id.is_empty() {
        "<!doctype"
    } else {
        "<!DOCTYPE"
    });
    if !name.is_empty() {
        out.push(' ');
        out.push_str(name);
    }
    if !public_id.is_empty() {
        out.push_str(" PUBLIC");
    } else if !system_id.is_empty() {
        out.push_str(" SYSTEM");
    }
    for id in [public_id, system_id] {
        if !id.is_empty() {
            out.push_str(" \"");
            out.push_str(id);
            out.push('"');
        }
    }
    out.push('>');
    out
}

fn rewrite_pre(html: &mut Html) {
    let pres: Vec<_> = html
        .tree
        .nodes()
        .filter(|node| {
            node.value()
                .as_element()
                .is_some_and(|element| element.name() == "pre")
        })
        .map(|node| node.id())
        .collect();
    for id in pres {
        let code_child = html.tree.get(id).and_then(|pre| {
            let mut children = pre.children();
            let only = children.next()?;
            if children.next().is_some() {
                return None;
            }
            only.value()
                .as_element()
                .filter(|element| element.name() == "code")
                .map(|_| only.id())
        });
        if let Some(code) = code_child
            && let Some(mut node) = html.tree.get_mut(code)
            && let Node::Element(element) = node.value()
        {
            element.attrs.clear();
        }
        if let Some(mut node) = html.tree.get_mut(id)
            && let Node::Element(element) = node.value()
        {
            element.name.local = "div".into();
            element.attrs.clear();
        }
    }
}

/// Hutool `Validator.isEmail`（`PatternPool.EMAIL`，不区分大小写、整串匹配）。null 不合法。
pub(super) fn is_email(value: Option<&str>) -> bool {
    static EMAIL: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(concat!(
            r#"(?i-u)^(?:[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"#,
            r#"|"(?:[\x01-\x08\x0b\x0c\x0e-\x1f\x21\x23-\x5b\x5d-\x7f]|\\[\x01-\x09\x0b\x0c\x0e-\x7f])*")"#,
            r#"@(?:(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"#,
            r#"|\[(?:(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(?:25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?"#,
            r#"|[a-z0-9-]*[a-z0-9]:(?:[\x01-\x08\x0b\x0c\x0e-\x1f\x21-\x5a\x53-\x7f]|\\[\x01-\x09\x0b\x0c\x0e-\x7f])+)\])$"#,
        ))
        .expect("合法的正则")
    });
    value.is_some_and(|value| EMAIL.is_match(value))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn params(pairs: &[(&str, Value)]) -> BTreeMap<String, Value> {
        pairs
            .iter()
            .map(|(key, value)| (key.to_string(), value.clone()))
            .collect()
    }

    #[test]
    fn title_params_keep_duplicates_content_params_append_new() {
        assert_eq!(
            parse_title_and_content_params("{a}{b}{a}", "{b}{c}{c}"),
            vec!["a", "b", "a", "c"]
        );
    }

    #[test]
    fn title_unescapes_entities_once() {
        let p = params(&[("name", Value::from("<芋艿>"))]);
        assert_eq!(
            format_mail_title("你好 {name} &amp;lt; &quot;x&quot;&nbsp;&#39;", &p),
            "你好 <芋艿> < \"x\" '"
        );
        assert_eq!(format_mail_title("", &p), "");
    }

    #[test]
    fn fragment_pre_becomes_div_and_code_attrs_cleared() {
        let p = params(&[("code", Value::from("1234"))]);
        let html = format_mail_template_content(
            r#"<p>验证码 {code}</p><pre class="lang"><code class="x" data-a="1">let a = 1;</code></pre><pre id="p"><code class="y">a</code> b</pre>"#,
            &p,
        );
        assert_eq!(
            html,
            r#"<p>验证码 1234</p><div><code>let a = 1;</code></div><div><code class="y">a</code> b</div>"#
        );
        // 未闭合、交错的标签按 HTML5 规则补齐，文本里的 & 转义
        assert_eq!(
            format_mail_template_content("<b>粗<i>斜</b> & x", &p),
            "<b>粗<i>斜</i></b><i> &amp; x</i>"
        );
        assert_eq!(format_mail_template_content("", &p), "");
    }

    #[test]
    fn full_document_keeps_head_and_doctype() {
        let p = BTreeMap::new();
        let html = format_mail_template_content(
            "<!DOCTYPE html><html><head><title>T</title><style>p{color:red}</style></head><body><pre a=\"1\">x</pre></body></html>",
            &p,
        );
        assert_eq!(
            html,
            "<!doctype html><html><head><title>T</title><style>p{color:red}</style></head><body><div>x</div></body></html>"
        );
        // 只要出现 <body 等标签就按完整文档处理，缺失的 head 由解析器补上
        assert_eq!(
            format_mail_template_content("<BODY>hi</BODY>", &p),
            "<html><head></head><body>hi</body></html>"
        );
        // 旧式 XHTML 邮件模板的 PUBLIC 标识保留；文档前后的注释保留
        assert_eq!(
            format_mail_template_content(
                r#"<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" "http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd"><html xmlns="http://www.w3.org/1999/xhtml"><head><meta charset="utf-8"></head><body><pre>x</pre></body></html>"#,
                &p
            ),
            r#"<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Transitional//EN" "http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd"><html xmlns="http://www.w3.org/1999/xhtml"><head><meta charset="utf-8"></head><body><div>x</div></body></html>"#
        );
        assert_eq!(
            format_mail_template_content(
                r#"<!-- c --><!DOCTYPE html SYSTEM "about:legacy-compat"><html><body>a</body></html><!-- tail -->"#,
                &p
            ),
            r#"<!-- c --><!DOCTYPE html SYSTEM "about:legacy-compat"><html><head></head><body>a</body></html><!-- tail -->"#
        );
    }

    #[test]
    fn attributes_and_entities_match_jsoup() {
        let p = BTreeMap::new();
        assert_eq!(
            format_mail_template_content(
                "<p>你是 芋艿 吗？</p><p><br></p><p>是的话，赶紧 点击 一下！</p>",
                &p
            ),
            "<p>你是 芋艿 吗？</p><p><br></p><p>是的话，赶紧 点击 一下！</p>"
        );
        // Jsoup 输出 `<input disabled>`，这里是 `disabled=""`（已知差异）
        assert_eq!(
            format_mail_template_content(
                r#"<a href="https://x.cn/?a=1&b=2" title='"q"'>链接</a>&nbsp;<input disabled><img src=x>"#,
                &p
            ),
            r#"<a href="https://x.cn/?a=1&amp;b=2" title="&quot;q&quot;">链接</a>&nbsp;<input disabled=""><img src="x">"#
        );
    }

    #[test]
    fn email_follows_hutool_pattern() {
        for ok in [
            "a@b.cn",
            "A.B+c@Example.COM",
            "\"quoted\"@x.io",
            "u@[127.0.0.1]",
            "o'k@a-b.c",
        ] {
            assert!(is_email(Some(ok)), "{ok}");
        }
        for bad in [
            "",
            "a",
            "a@",
            "a@b",
            "a@b.",
            "a..b@c.cn",
            "a b@c.cn",
            "芋艿@a.cn",
            "a@-b.cn",
            // 开尔文符号：Java CASE_INSENSITIVE 只折叠 ASCII，不能当作 k
            "x@\u{212A}a.cn",
        ] {
            assert!(!is_email(Some(bad)), "{bad}");
        }
        assert!(!is_email(None));
    }
}
