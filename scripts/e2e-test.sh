#!/bin/bash
# SnapSync 端到端测试脚本
# 创建模拟 SD 卡环境，测试完整的上传流程

set -e

# 颜色定义
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo "========================================"
echo "SnapSync 端到端测试"
echo "========================================"
echo

# 获取项目根目录（相对于脚本位置）
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

# 配置
MOCK_SD_DIR="/tmp/snapsync_test_sd"
CONFIG_FILE="$HOME/.config/snapsync/config.yaml"
CONFIG_BACKUP="$HOME/.config/snapsync/config.yaml.bak"

# 检查配置文件是否存在
if [ ! -f "$CONFIG_FILE" ]; then
    echo -e "${RED}错误: 配置文件不存在: $CONFIG_FILE${NC}"
    echo "请先运行一次 snapsync 生成默认配置"
    exit 1
fi

# 清理函数
cleanup() {
    echo
    echo -e "${YELLOW}清理测试环境...${NC}"

    # 恢复原始配置
    if [ -f "$CONFIG_BACKUP" ]; then
        mv "$CONFIG_BACKUP" "$CONFIG_FILE"
        echo "已恢复原始配置文件"
    fi

    # 删除模拟 SD 卡目录
    rm -rf "$MOCK_SD_DIR"
    echo "已删除模拟 SD 卡目录"
}

# 设置 trap，确保退出时清理
trap cleanup EXIT

# 第 1 步：备份当前配置
echo -e "${GREEN}[1/5] 备份配置文件...${NC}"
cp "$CONFIG_FILE" "$CONFIG_BACKUP"
echo "已备份到: $CONFIG_BACKUP"
echo

# 第 2 步：创建模拟 SD 卡
echo -e "${GREEN}[2/5] 创建模拟 SD 卡环境...${NC}"
rm -rf "$MOCK_SD_DIR"
mkdir -p "$MOCK_SD_DIR/DCIM/100NIKON"

# 创建测试照片文件（使用 dd 创建随机数据模拟照片）
for i in 1 2 3; do
    dd if=/dev/urandom of="$MOCK_SD_DIR/DCIM/100NIKON/DSC_000${i}.JPG" bs=1024 count=100 2>/dev/null
    # 设置不同的修改时间
    touch -d "2024-01-15 10:30:0${i}" "$MOCK_SD_DIR/DCIM/100NIKON/DSC_000${i}.JPG"
done

echo "已创建 3 张测试照片:"
ls -lh "$MOCK_SD_DIR/DCIM/100NIKON/"
echo

# 第 3 步：修改配置指向模拟 SD 卡
echo -e "${GREEN}[3/5] 修改配置指向模拟 SD 卡...${NC}"
# 使用 sed 修改 mount_point
sed -i "s|mount_point:.*|mount_point: $MOCK_SD_DIR|g" "$CONFIG_FILE"
echo "已将 mount_point 修改为: $MOCK_SD_DIR"
echo "当前配置:"
grep -A 5 "sd_card:" "$CONFIG_FILE"
echo

# 第 4 步：清空数据库（避免重复检测）
echo -e "${GREEN}[4/5] 清空测试数据库...${NC}"
DB_PATH="$HOME/.local/share/snapsync/photos.db"
if [ -f "$DB_PATH" ]; then
    mv "$DB_PATH" "${DB_PATH}.bak"
    echo "已备份并清空数据库"
else
    echo "数据库不存在，跳过"
fi
echo

# 第 5 步：运行 SnapSync
echo -e "${GREEN}[5/5] 运行 SnapSync...${NC}"
echo "----------------------------------------"
cd "$PROJECT_DIR"

# 检查虚拟环境
if [ -d ".venv" ]; then
    source .venv/bin/activate
    python -m snapsync.main 2>&1 || true
else
    echo -e "${YELLOW}警告: 未找到虚拟环境，尝试直接运行...${NC}"
    python3 -m snapsync.main 2>&1 || true
fi
echo "----------------------------------------"
echo

echo "========================================"
echo -e "${GREEN}测试完成!${NC}"
echo "========================================"
echo
echo "请检查："
echo "1. 程序是否正常运行"
echo "2. 日志输出是否符合预期"
echo "3. 文件名格式是否为: YYYYMMDD_HHMMSS_mmm_DSC_XXXX.JPG"
echo
echo "注意: 实际上传到 NAS 需要配置正确的 NAS 连接信息"
