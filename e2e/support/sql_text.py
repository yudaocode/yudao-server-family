"""用例 SQL 的切分与函数改写，各数据库方言共用。字符串只认单引号，'' 为转义。"""


def split_statements(sql):
    """按字符串外的分号切分语句。"""
    statements, current, in_string = [], [], False
    for char in sql:
        if char == "'":
            in_string = not in_string
        if char == ";" and not in_string:
            statements.append("".join(current))
            current = []
        else:
            current.append(char)
    statements.append("".join(current))
    return [statement.strip() for statement in statements if statement.strip()]


def map_outside_strings(text, outside, inside=lambda text: text):
    """字符串外的片段交给 outside，字符串（含引号）交给 inside，依次拼回。"""
    out, start, index = [], 0, 0
    while index < len(text):
        if text[index] != "'":
            index += 1
            continue
        end = index + 1
        while end < len(text) and (text[end] != "'" or text[end + 1:end + 2] == "'"):
            end += 2 if text[end] == "'" else 1
        out += [outside(text[start:index]), inside(text[index:end + 1])]
        start = index = end + 1
    return "".join(out) + outside(text[start:])


def call_args(text, open_at):
    """text[open_at] 是左括号：返回顶层逗号分隔的参数与右括号之后的位置（跳过字符串与嵌套括号）。"""
    args, current, depth, in_string, index = [], [], 0, False, open_at + 1
    while index < len(text):
        char = text[index]
        if in_string:
            in_string = char != "'"
        elif char == "'":
            in_string = True
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                args.append("".join(current).strip())
                return args, index + 1
            depth -= 1
        elif char == "," and depth == 0:
            args.append("".join(current).strip())
            current = []
            index += 1
            continue
        current.append(char)
        index += 1
    raise ValueError("括号不配对：" + text)


def rewrite_calls(text, calls):
    """字符串外的 MySQL 函数调用（calls 的键，名称大写、前面不是标识符字符）换成目标方言，参数里的调用一并改写。"""
    out, index, in_string = [], 0, False
    while index < len(text):
        char = text[index]
        if in_string:
            in_string = char != "'"
            out.append(char)
            index += 1
            continue
        if char == "'":
            in_string = True
        elif not (index > 0 and (text[index - 1].isalnum() or text[index - 1] in "_.")):
            for name, rewrite in calls.items():
                if text.startswith(name + "(", index):
                    args, end = call_args(text, index + len(name))
                    out.append(rewrite([rewrite_calls(arg, calls) for arg in args]))
                    index = end
                    break
            else:
                out.append(char)
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)
