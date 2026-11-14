#!/usr/bin/env bash
# 安装或更新 reference-audit 技能到 WorkBuddy 的用户级技能目录。
#
# 用法：
#   bash skills/install.sh                 # 默认装到 ~/.workbuddy/skills/
#   bash skills/install.sh /path/to/skills # 指定技能目录
#
# 仓库是技能的源，覆盖安装即可跟随仓库更新。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/reference-audit"
DEST_ROOT="${1:-$HOME/.workbuddy/skills}"
DEST="$DEST_ROOT/reference-audit"

if [[ ! -d "$SRC" ]]; then
  echo "[FATAL] 找不到技能源目录: $SRC" >&2
  exit 1
fi

if [[ ! -d "$DEST_ROOT" ]]; then
  echo "[FATAL] 目标目录不存在: $DEST_ROOT" >&2
  echo "        WorkBuddy 的技能目录通常是 ~/.workbuddy/skills/" >&2
  exit 1
fi

if [[ -d "$DEST" ]]; then
  echo "检测到已安装，覆盖更新: $DEST"
  rm -rf "$DEST"
fi

cp -r "$SRC" "$DEST"
echo "已安装: $DEST"
echo
echo "自检："
found=0
for py in python python3; do
  if command -v "$py" >/dev/null 2>&1 && "$py" -c "import bibcheck" >/dev/null 2>&1; then
    "$py" -c "import bibcheck; print('  bibcheck-ref', bibcheck.__version__, '(', __import__('sys').executable, ')')"
    found=1
    break
  fi
done
if [[ "$found" == 0 ]]; then
  echo "  [WARN] 当前 PATH 中的 python 未安装 bibcheck-ref，技能运行时会报错。"
  echo "         请用装了它的解释器：pip install bibcheck-ref"
fi
echo "  SKILL.md 行数: $(wc -l < "$DEST/SKILL.md" | tr -d ' ')"
