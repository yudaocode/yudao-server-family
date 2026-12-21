"""把 codegen_native_generate.py 下载的 zip 接入 rust 工作区的临时副本，并准备第二段的初始化 SQL。

用法：python3 -I codegen_native_apply.py <产出目录> <临时副本的 rust 目录> <mysql|postgresql>

按生成的 mod.rs 文档里的接入步骤逐条执行（文档写错时这里失败）：
1. 解压 zip 里 rust/ 下的文件；
2. src/lib.rs 声明模块、管理端路由合并 admin_router()、required_tables() 加入文档给出的表；
3. src/entity/mod.rs 声明 entity；
4. error_code_手动操作.rs 的错误码移入 src/enums/error_code.rs（编号沿用占位值）；
5. 菜单 SQL（sql/sql.sql）连同探测表写到 <产出目录>/init/<库>.sql，第二段 run.sh 在服务启动前执行。
文档的第 5 步（cargo fmt）由 codegen_native.sh 执行。

菜单 SQL 是 Java 原版模板（sql/sql.vm，两种后端设置下相同）的输出。它的 PostgreSQL 分支插入 system_menu 时不写 id、
按 lastval() 取父菜单编号，依赖 id 列有序列默认值；根 PostgreSQL 脚本的 system_menu.id 没有默认值（应用按
system_menu_seq 显式取号），原样执行报 NOT NULL。第 4 步文档写了 PostgreSQL 要在同一会话里先设默认值、执行、再移除
默认值，这里从文档取出这两条语句照做（run.sh 用一个 psql 会话执行初始化 SQL）。
"""

import os
import re
import sys
import zipfile

E2E_DIR = os.path.dirname(os.path.abspath(__file__))


def read(path):
    with open(path, encoding="utf-8") as file:
        return file.read()


def write(path, text):
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)


def add_mod_line(text, line, prefix):
    """在连续的 `<prefix> x;` 声明块里按名称顺序插入一行。"""
    lines = text.split("\n")
    block = [i for i, value in enumerate(lines) if re.fullmatch(re.escape(prefix) + r" [a-z0-9_]+;", value)]
    if not block:
        raise SystemExit(f"找不到 {prefix} 声明块")
    start, end = block[0], block[-1]
    if block != list(range(start, end + 1)):
        raise SystemExit(f"{prefix} 声明不连续")
    names = sorted(set(lines[start:end + 1] + [line]))
    return "\n".join(lines[:start] + names + lines[end + 1:])


def main():
    output, rust_dir, db_kind = sys.argv[1:4]
    workspace = os.path.dirname(os.path.abspath(rust_dir))
    init = [read(os.path.join(E2E_DIR, "codegen_native", f"{db_kind}.sql"))]
    zips = sorted(name for name in os.listdir(output) if name.endswith(".zip"))
    expected = ["infra_demo_alias.zip", "infra_demo_flag.zip", "infra_demo_order.zip", "infra_demo_plain.zip",
                "system_demo_state.zip"]
    if zips != expected:
        raise SystemExit(f"{output} 里应有 {expected}：{zips}")
    menu_steps = set()
    for name in zips:
        module = name.split("_")[0]
        manual_path = f"rust/{module}/src/error_code_手动操作.rs"
        lib_path = os.path.join(rust_dir, module, "src", "lib.rs")
        entity_path = os.path.join(rust_dir, module, "src", "entity", "mod.rs")
        error_path = os.path.join(rust_dir, module, "src", "enums", "error_code.rs")
        lib, entity, errors = read(lib_path), read(entity_path), read(error_path)
        with zipfile.ZipFile(os.path.join(output, name)) as archive:
            members = archive.namelist()
            mod_rs = next(m for m in members if m.endswith("/mod.rs"))
            business = mod_rs.split("/")[3]
            for member in members:
                if member.startswith("rust/") and member != manual_path:
                    target = os.path.join(workspace, member)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    write(target, archive.read(member).decode("utf-8"))
            doc = archive.read(mod_rs).decode("utf-8")
            table = re.search(r"`required_tables\(\)` 加入 `([^`]+)`", doc)
            if not table or f"`mod {business};`" not in doc or f"`pub(crate) mod {business};`" not in doc \
                    or "`cargo fmt`" not in doc:
                raise SystemExit(f"{mod_rs} 的接入说明不完整：\n{doc}")
            before = re.search(r"`(ALTER TABLE system_menu ALTER COLUMN id SET DEFAULT [^`]+;)`", doc)
            after = re.search(r"`(ALTER TABLE system_menu ALTER COLUMN id DROP DEFAULT;)`", doc)
            if not before or not after:
                raise SystemExit(f"{mod_rs} 没写 PostgreSQL 执行菜单 SQL 的步骤：\n{doc}")
            menu_steps.add((before.group(1), after.group(1)))
            manual = archive.read(manual_path).decode("utf-8")
            init.append(archive.read("sql/sql.sql").decode("utf-8"))
        lib = add_mod_line(lib, f"mod {business};", "mod")
        route = "codegen" if module == "infra" else "tenant"
        merge = f"        .merge({route}::admin_router())\n"
        if lib.count(merge) != 1:
            raise SystemExit("找不到 admin_router 的合并位置")
        lib = lib.replace(merge, merge + f"        .merge({business}::admin_router())\n")
        entity_name = "codegen_column" if module == "infra" else "tenant"
        anchor = f"        TableColumns::of({entity_name}::Entity).with_soft_delete(),\n"
        if lib.count(anchor) != 1:
            raise SystemExit("找不到 required_tables 的插入位置")
        lib = lib.replace(anchor, anchor + f"        {table.group(1)},\n")
        entity = add_mod_line(entity, f"pub(crate) mod {business};", "pub(crate) mod")
        errors = errors.rstrip("\n") + "\n" + "".join(
            line + "\n" for line in manual.splitlines() if line.startswith("pub(crate) const "))
        print(f"已接入 {business}（{name}）")
        write(lib_path, lib)
        write(entity_path, entity)
        write(error_path, errors)
    os.makedirs(os.path.join(output, "init"), exist_ok=True)
    if db_kind == "postgresql":
        [(before, after)] = menu_steps
        init.insert(1, before)
        init.append(after)
    write(os.path.join(output, "init", f"{db_kind}.sql"), "\n".join(init))


if __name__ == "__main__":
    main()
