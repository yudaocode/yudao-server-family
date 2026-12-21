#!/usr/bin/env bash
# 代码生成的编译检查：用单元测试夹具（tests/UnitTests/Codegen/testdata）生成全部 C# 文件，每个夹具的命名空间加 .Cnn 后缀后
# 放进一个只引用 Yudao.Framework 的独立项目（与真实模块同样只能用 Framework 的公开 API），按本仓库的分析器与格式规则构建、格式检查。
# 用法：scripts/codegen-check.sh（先 build 过 Yudao.sln）
# 产物：dotnet/artifacts/codegen-check/（已忽略，每次重建）
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
dotnet_dir="$(cd -- "$script_dir/.." && pwd)"
check_dir="$dotnet_dir/artifacts/codegen-check"

rm -rf -- "$check_dir"
mkdir -p "$check_dir/dump" "$check_dir/proj"
cd -- "$dotnet_dir"

CODEGEN_DUMP="$check_dir/dump" "$script_dir/dotnet.sh" test --project tests/UnitTests --no-build \
  --filter-class Yudao.UnitTests.Codegen.CodegenTests > "$check_dir/dump.log" 2>&1 \
  || { cat "$check_dir/dump.log" >&2; exit 1; }

count=0
for case_dir in "$check_dir"/dump/c*; do
  suffix="C${case_dir##*/c}"
  while IFS= read -r -d '' file; do
    target="$check_dir/proj/$suffix/$(basename -- "$file")"
    mkdir -p "$(dirname -- "$target")"
    sed -E "s/^namespace (Yudao\.Module\.[A-Za-z0-9_.]+);$/namespace \1.$suffix;/" "$file" > "$target"
    count=$((count + 1))
  done < <(find "$case_dir/dotnet/src" -name '*.cs' -print0)
done
# 单表 55 组和 3 个变体，主子表 49 组及共用主键 1 组、树表 1 组，每组生成五个 C# 文件。
if (( count < 5 * (55 + 3 + 49 + 1 + 1) )); then
  echo "只生成了 $count 个 C# 文件" >&2
  exit 1
fi

cat > "$check_dir/proj/CodegenCheck.csproj" <<'EOF'
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Library</OutputType>
    <RootNamespace>Yudao.Module</RootNamespace>
  </PropertyGroup>
  <ItemGroup>
    <FrameworkReference Include="Microsoft.AspNetCore.App" />
  </ItemGroup>
  <ItemGroup>
    <ProjectReference Include="../../../src/Framework/Yudao.Framework.csproj" />
  </ItemGroup>
</Project>
EOF

"$script_dir/dotnet.sh" build "$check_dir/proj/CodegenCheck.csproj"
"$script_dir/dotnet.sh" format "$check_dir/proj/CodegenCheck.csproj" --verify-no-changes
echo "codegen-check：$count 个生成的 C# 文件构建与格式检查通过"
