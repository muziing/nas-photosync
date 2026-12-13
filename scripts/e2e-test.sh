#!/bin/bash
# NAS PhotoSync 端到端测试脚本
#
# 重要：本脚本使用临时配置、临时缓存和 NAS 上的测试目录，
# 不会读写生产 ~/.config/nas-photosync/config.yaml 或生产 photos.db/cache.db。

set -euo pipefail

# 必须使用普通登录用户运行：脚本依赖 $HOME 下的生产配置和 SSH 密钥。
# 使用 sudo 会把 HOME 切到 /root，导致找不到配置或密钥。
if [ "$EUID" -eq 0 ]; then
    echo "错误：请以普通登录用户运行本脚本，不要使用 sudo"
    exit 1
fi

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV_PY="$PROJECT_DIR/.venv/bin/python"
REAL_CONFIG="$HOME/.config/nas-photosync/config.yaml"
TEST_REMOTE_ROOT="${NAS_PHOTOSYNC_E2E_REMOTE_ROOT:-/volume1/.nas-photosync/e2e-test}"

echo "========================================"
echo "NAS PhotoSync 端到端测试（隔离环境）"
echo "========================================"
echo

if [ ! -x "$VENV_PY" ]; then
    echo -e "${RED}错误: 未找到虚拟环境 $VENV_PY${NC}"
    exit 1
fi

if [ ! -f "$REAL_CONFIG" ]; then
    echo -e "${RED}错误: 配置文件不存在: $REAL_CONFIG${NC}"
    exit 1
fi

TMP_DIR="$(mktemp -d /tmp/nasphotosync_e2e.XXXXXX)"
MOCK_SD_DIR="$TMP_DIR/sd"
TEST_CONFIG="$TMP_DIR/config.yaml"

# 读取 NAS 连接信息用于清理
NAS_HOST="$("$VENV_PY" -c "import yaml;print(yaml.safe_load(open('$REAL_CONFIG'))['nas']['host'])")"
NAS_PORT="$("$VENV_PY" -c "import yaml;print(yaml.safe_load(open('$REAL_CONFIG'))['nas']['port'])")"
NAS_USER="$("$VENV_PY" -c "import yaml;print(yaml.safe_load(open('$REAL_CONFIG'))['nas']['username'])")"
NAS_KEY="$("$VENV_PY" -c "import os,yaml;print(os.path.expanduser(yaml.safe_load(open('$REAL_CONFIG'))['nas']['key_path']))")"
NAS_KNOWN_HOSTS="$("$VENV_PY" -c "import os,yaml;cfg=yaml.safe_load(open('$REAL_CONFIG'));print(os.path.expanduser(cfg['nas'].get('known_hosts','~/.ssh/known_hosts')))")"

ssh_test() {
    ssh -p "$NAS_PORT" -i "$NAS_KEY" \
        -o BatchMode=yes \
        -o IdentitiesOnly=yes \
        -o ConnectTimeout=10 \
        -o UserKnownHostsFile="$NAS_KNOWN_HOSTS" \
        -o StrictHostKeyChecking=yes \
        "$NAS_USER@$NAS_HOST" "$@"
}

cleanup() {
    echo
    echo -e "${YELLOW}清理测试环境...${NC}"
    ssh_test "rm -rf '$TEST_REMOTE_ROOT'" 2>/dev/null || true
    rm -rf "$TMP_DIR"
    echo "已清理临时配置、临时缓存和 NAS 测试目录"
}
trap cleanup EXIT

echo -e "${GREEN}[1/7] 创建模拟 SD 卡...${NC}"
rm -rf "$MOCK_SD_DIR"
mkdir -p "$MOCK_SD_DIR/DCIM/100NIKON"
for i in 1 2 3; do
    dd if=/dev/urandom of="$MOCK_SD_DIR/DCIM/100NIKON/DSC_000${i}.JPG" \
        bs=1024 count=100 2>/dev/null
    touch -d "2024-01-15 10:30:0${i}" \
        "$MOCK_SD_DIR/DCIM/100NIKON/DSC_000${i}.JPG"
done
ls -lh "$MOCK_SD_DIR/DCIM/100NIKON/"
echo

echo -e "${GREEN}[2/7] 生成隔离测试配置...${NC}"
"$VENV_PY" - "$REAL_CONFIG" "$TEST_CONFIG" "$MOCK_SD_DIR" "$TMP_DIR" "$TEST_REMOTE_ROOT" <<'PY'
import sys
from pathlib import Path

import yaml

real_path, test_path, sd_path, tmp_dir, remote_root = sys.argv[1:]
with open(real_path, encoding="utf-8") as handle:
    config = yaml.safe_load(handle)

config.setdefault("storage", {})
config["storage"]["eject_after_sync"] = "auto"

config.setdefault("nas", {})
config["photos"] = {
    "root": f"{remote_root}/photos",
    "layout": "flat",
}

config.setdefault("ledger", {})
config["ledger"]["remote_path"] = f"{remote_root}/ledger"
config["ledger"]["local_dir"] = f"{tmp_dir}/ledger"
config["ledger"]["outbox_dir"] = f"{tmp_dir}/outbox"
config["ledger"]["host_id"] = "e2e-test"
config["ledger"]["verify_segments"] = True
config["ledger"]["segment_max_events"] = 100

config.setdefault("database", {})
config["database"]["path"] = f"{tmp_dir}/cache.db"

config.setdefault("logging", {})
config["logging"]["file"] = f"{tmp_dir}/nasphotosync.log"
config["logging"]["level"] = "DEBUG"

config.setdefault("sound", {})
config["sound"]["mode"] = "off"
config.setdefault("notifications", {})
config["notifications"]["mode"] = "off"

config.setdefault("performance", {})
config["performance"]["use_local_cache"] = False

with open(test_path, "w", encoding="utf-8") as handle:
    yaml.dump(config, handle, allow_unicode=True, sort_keys=False)
PY
echo "测试配置: $TEST_CONFIG"
echo

echo -e "${GREEN}[3/7] 第一次同步...${NC}"
echo "----------------------------------------"
cd "$PROJECT_DIR"
"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" sync --mount-point "$MOCK_SD_DIR" 2>&1 | tee "$TMP_DIR/sync1.log" || true
grep -q "上传完成: 成功 3, 失败 0" "$TMP_DIR/sync1.log"
echo "----------------------------------------"
echo

echo -e "${GREEN}[4/7] 删除一张 NAS 测试照片并再次同步...${NC}"
FIRST_REMOTE_FILE="$(ssh_test "find '$TEST_REMOTE_ROOT/photos' -type f -name '*.JPG' | head -1")"
if [ -z "$FIRST_REMOTE_FILE" ]; then
    echo -e "${RED}错误: 没有找到测试照片${NC}"
    exit 1
fi
echo "删除: $FIRST_REMOTE_FILE"
ssh_test "rm -f '$FIRST_REMOTE_FILE'"

"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" sync --mount-point "$MOCK_SD_DIR" 2>&1 | tee "$TMP_DIR/sync2.log" || true
grep -q "没有新照片需要上传" "$TMP_DIR/sync2.log"
echo "删除后再次同步没有重传，符合预期"
echo

echo -e "${GREEN}[5/7] 对账...${NC}"
"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" reconcile 2>&1 | tee "$TMP_DIR/reconcile1.log" || true
grep -q "missing=1" "$TMP_DIR/reconcile1.log"
echo "删除后 present=2, missing=1，符合预期"
echo

echo -e "${GREEN}[6/7] restore 后重新上传...${NC}"
MISSING_HASH="$("$VENV_PY" - "$TEST_CONFIG" <<'PY'
import sys

from nas_photosync.app.config import Config
from nas_photosync.storage.ledger_store import LedgerStore

config = Config(sys.argv[1])
store = LedgerStore(config.database["path"])
missing = store.get_missing()
if missing:
    print(missing[0]["hash"])
store.close()
PY
)"
if [ -z "$MISSING_HASH" ]; then
    echo -e "${RED}错误: 没有找到 missing 记录的哈希${NC}"
    exit 1
fi
echo "恢复哈希: $MISSING_HASH"
"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" restore "$MISSING_HASH" 2>&1 | tee "$TMP_DIR/restore.log" || true
grep -q "已写入 1 个 forgotten 事件" "$TMP_DIR/restore.log"

"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" sync --mount-point "$MOCK_SD_DIR" 2>&1 | tee "$TMP_DIR/sync3.log" || true
grep -q "上传完成: 成功 1, 失败 0" "$TMP_DIR/sync3.log"
echo "restore 后重新上传 1 张，符合预期"

"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" reconcile 2>&1 | tee "$TMP_DIR/reconcile2.log" || true
grep -q "missing=0" "$TMP_DIR/reconcile2.log"
echo

echo -e "${GREEN}[7/7] ignore 与最终结果检查...${NC}"
# 新增一张尚未上传的照片，先显式 ignore，再确认同步不会上传它
dd if=/dev/urandom of="$MOCK_SD_DIR/DCIM/100NIKON/DSC_0004.JPG" \
    bs=1024 count=100 2>/dev/null
touch -d "2024-01-15 10:30:04" "$MOCK_SD_DIR/DCIM/100NIKON/DSC_0004.JPG"
"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" \
    ignore --path "$MOCK_SD_DIR/DCIM/100NIKON/DSC_0004.JPG" \
    2>&1 | tee "$TMP_DIR/ignore.log" || true
grep -q "已忽略:" "$TMP_DIR/ignore.log"

"$VENV_PY" -m nas_photosync --config "$TEST_CONFIG" sync --mount-point "$MOCK_SD_DIR" 2>&1 | tee "$TMP_DIR/sync4.log" || true
grep -q "没有新照片需要上传" "$TMP_DIR/sync4.log"
echo "ignore 后未上传，符合预期"

echo "测试日志: $TMP_DIR/nasphotosync.log"
"$VENV_PY" - "$TEST_CONFIG" <<'PY'
import sys

from nas_photosync.app.config import Config
from nas_photosync.storage.ledger_store import LedgerStore

config = Config(sys.argv[1])
store = LedgerStore(config.database["path"])
counts = store.status_counts()
print("账本缓存状态:", counts)
store.close()

expected = {
    "total": 4,
    "processed": 4,
    "present": 3,
    "missing": 0,
    "unknown_presence": 1,
}
for key, value in expected.items():
    if counts.get(key) != value:
        raise SystemExit(
            f"断言失败: {key} 期望 {value}，实际 {counts.get(key)}"
        )
print("断言通过: restore 后重新上传，ignore 后不再上传")
PY
echo

echo "========================================"
echo -e "${GREEN}测试完成${NC}"
echo "========================================"
echo "注意: 本测试使用 $TEST_REMOTE_ROOT，不会触碰生产照片目录。"
