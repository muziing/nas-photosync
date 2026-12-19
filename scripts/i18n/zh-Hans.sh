# shellcheck shell=bash
# NAS PhotoSync Shell 脚本简体中文消息目录
#
# 中文是安装脚本的主要用户语言；缺失的消息会回落到 en.sh。

# 公共
msg_common_root_required() {
    printf '错误：此脚本需要 root 权限运行\n'
}
msg_common_run_with_sudo() {
    printf '请使用 sudo 运行：sudo %s\n' "$1"
}
msg_common_require_non_root() {
    printf '错误：请以普通用户身份通过 sudo 运行，而不是直接以 root 登录运行\n'
}
msg_common_home_not_found() {
    printf '错误：找不到用户 %s 的主目录\n' "$1"
}
msg_common_unknown_template_token() {
    printf '错误：模板 %2$s 中存在未替换的占位符 %1$s\n' "$1" "$2"
}
msg_common_untrusted_path() {
    printf '错误：拒绝使用不受信任的路径（属主或权限不安全）：%s\n' "$1"
}
msg_common_invalid_template_value() {
    printf '错误：占位符 %s 的取值包含控制字符\n' "$1"
}
msg_common_render_failed() {
    printf '错误：渲染模板 %s 到 %s 失败\n' "$1" "$2"
}

# install-udev.sh
msg_install_udev_title() {
    printf 'NAS PhotoSync udev 规则安装程序\n'
}
msg_install_udev_usage() {
    printf '用法: sudo %s [--automount]\n' "$0"
    printf '  --automount  同时启用只读自动挂载和同步后自动卸载\n'
}
msg_install_udev_unknown_option() {
    printf '错误：未知参数 %s\n' "$1"
}
msg_install_udev_installed_automount() {
    printf '  ✓ 已安装自动挂载配置到 %s\n' "$1"
}
msg_install_udev_installed_helper() {
    printf '  ✓ 已安装受保护的 udev helper 到 %s\n' "$1"
}
msg_install_udev_migrated_legacy_dropin() {
    printf '  ✓ 已将旧版自动挂载 drop-in 迁移为受保护 udev helper：%s\n' "$1"
}
msg_install_udev_missing_file() {
    printf '错误：缺少安装文件 %s\n' "$1"
}
msg_install_udev_step1() {
    printf '[1/3] 安装 udev 规则...\n'
}
msg_install_udev_installed_rule() {
    printf '  ✓ 已安装到 %s\n' "$1"
}
msg_install_udev_step2() {
    printf '[2/3] 安装 systemd 服务...\n'
}
msg_install_udev_installed_unit() {
    printf '  ✓ 已安装到 %s\n' "$1"
}
msg_install_udev_run_user() {
    printf '  ✓ 运行用户: %s (%s)\n' "$1" "$2"
}
msg_install_udev_step3() {
    printf '[3/3] 重新加载 udev 规则...\n'
}
msg_install_udev_reloaded() {
    printf '  ✓ udev 规则已重新加载\n'
}
msg_install_udev_done() {
    printf '安装完成！\n'
}
msg_install_udev_next_title() {
    printf '下一步操作：\n'
}
msg_install_udev_next_1() {
    printf '1. 拔出当前插入的相机 SD 卡或读卡器\n'
}
msg_install_udev_next_2() {
    printf '2. 等待 3 秒\n'
}
msg_install_udev_next_3() {
    printf '3. 重新插入相机 SD 卡或读卡器\n'
}
msg_install_udev_next_4() {
    printf '4. 观察日志：sudo journalctl -u nas-photosync-trigger@* -f\n'
}
msg_install_udev_alt_diagnose() {
    printf '或者运行诊断脚本验证：\n'
}
msg_install_udev_diagnose_cmd() {
    printf '  sudo %s/diagnose-udev.sh\n' "$1"
}
msg_install_udev_timers_hint() {
    printf '如需每日对账和每周全量审计，另行安装定时器：\n'
}
msg_install_udev_timers_cmd() {
    printf '  sudo %s/install-timers.sh\n' "$1"
}

# install-timers.sh
msg_install_timers_title() {
    printf 'NAS PhotoSync 定时维护任务安装程序\n'
}
msg_install_timers_venv_missing() {
    printf '错误：未找到可执行的虚拟环境 Python：%s\n' "$1"
}
msg_install_timers_uv_sync_hint() {
    printf '请先在项目目录运行：uv sync\n'
}
msg_install_timers_missing_unit() {
    printf '错误：缺少单元文件 %s\n' "$1"
}
msg_install_timers_step1() {
    printf '[1/3] 安装 systemd 单元...\n'
}
msg_install_timers_installed_unit() {
    printf '  ✓ 已安装 %s\n' "$1"
}
msg_install_timers_step2() {
    printf '[2/3] 重新加载 systemd...\n'
}
msg_install_timers_daemon_reloaded() {
    printf '  ✓ daemon-reload 完成\n'
}
msg_install_timers_step3() {
    printf '[3/3] 启用并启动定时器...\n'
}
msg_install_timers_enabled() {
    printf '  ✓ 已启用 %s 和 %s\n' "$1" "$2"
}
msg_install_timers_done() {
    printf '安装完成！\n'
}
msg_install_timers_run_user() {
    printf '运行用户: %s (%s)\n' "$1" "$2"
}
msg_install_timers_status_title() {
    printf '当前定时器状态：\n'
}
msg_install_timers_trigger_reconcile() {
    printf '手动触发一次对账：\n'
}
msg_install_timers_reconcile_cmd() {
    printf '  sudo systemctl start %s\n' "$1"
}
msg_install_timers_reconcile_log() {
    printf '查看对账日志：\n'
}
msg_install_timers_journal_cmd() {
    printf '  sudo journalctl -u %s -n 100 --no-pager\n' "$1"
}
msg_install_timers_trigger_audit() {
    printf '手动触发全量哈希审计：\n'
}
msg_install_timers_audit_cmd() {
    printf '  sudo systemctl start %s\n' "$1"
}
msg_install_timers_audit_log() {
    printf '查看审计日志：\n'
}
msg_install_timers_stop() {
    printf '停止并禁用定时器：\n'
}
msg_install_timers_uninstall_cmd() {
    printf '  sudo %s/uninstall-timers.sh\n' "$1"
}

# uninstall-udev.sh
msg_uninstall_udev_title() {
    printf 'NAS PhotoSync udev 规则卸载程序\n'
}
msg_uninstall_udev_step1() {
    printf '[1/3] 停止 NAS PhotoSync 服务...\n'
}
msg_uninstall_udev_stopped() {
    printf '  ✓ 服务已停止\n'
}
msg_uninstall_udev_step2() {
    printf '[2/3] 移除 systemd 服务...\n'
}
msg_uninstall_udev_removed() {
    printf '  ✓ 服务文件已移除\n'
}
msg_uninstall_udev_file_missing() {
    printf '  - 服务文件不存在，跳过\n'
}
msg_uninstall_udev_dropin_removed() {
    printf '  ✓ 自动挂载配置已移除\n'
}
msg_uninstall_udev_dropin_missing() {
    printf '  - 自动挂载配置不存在，跳过\n'
}
msg_uninstall_udev_helper_removed() {
    printf '  ✓ 已移除受保护的 udev helper\n'
}
msg_uninstall_udev_helper_missing() {
    printf '  - 受保护的 udev helper 不存在，跳过\n'
}
msg_uninstall_udev_step3() {
    printf '[3/3] 移除 udev 规则...\n'
}
msg_uninstall_udev_rule_removed() {
    printf '  ✓ 规则文件已移除\n'
}
msg_uninstall_udev_rule_missing() {
    printf '  - 规则文件不存在，跳过\n'
}
msg_uninstall_udev_done() {
    printf '卸载完成！\n'
}
msg_uninstall_udev_summary_1() {
    printf 'NAS PhotoSync 的 udev 规则和 systemd 服务已从系统中移除。\n'
}
msg_uninstall_udev_summary_2() {
    printf '项目文件、照片、账本、缓存和系统日志均未修改。\n'
}

# uninstall-timers.sh
msg_uninstall_timers_title() {
    printf 'NAS PhotoSync 定时维护任务卸载程序\n'
}
msg_uninstall_timers_step1() {
    printf '[1/3] 停止并禁用定时器...\n'
}
msg_uninstall_timers_stopped() {
    printf '  ✓ 定时器已停止并禁用\n'
}
msg_uninstall_timers_step2() {
    printf '[2/3] 删除 systemd 单元...\n'
}
msg_uninstall_timers_deleted() {
    printf '  ✓ 已删除 %s\n' "$1"
}
msg_uninstall_timers_step3() {
    printf '[3/3] 重新加载 systemd...\n'
}
msg_uninstall_timers_reloaded() {
    printf '  ✓ daemon-reload 完成\n'
}
msg_uninstall_timers_done() {
    printf '卸载完成。账本、照片、缓存和日志均未修改。\n'
}

# diagnose-udev.sh
msg_diagnose_usage() {
    printf '用法:\n'
    printf '  scripts/diagnose-udev.sh [分区名]   执行静态检查（可指定 sda1、mmcblk0p1）\n'
    printf '  scripts/diagnose-udev.sh --monitor  实时监控 block 设备事件\n'
    printf '  scripts/diagnose-udev.sh --help     显示本帮助\n'
}
msg_diagnose_unknown_arg() {
    printf '错误：未知参数 %s\n' "$1"
}
msg_diagnose_monitor_start() {
    printf '开始监控 udev block 事件（Ctrl+C 停止）...\n'
    printf '请插入或拔出相机 SD 卡，观察 ACTION/DEVNAME/ID_FS_TYPE 输出。\n'
}
msg_diagnose_title() {
    printf 'NAS PhotoSync udev 诊断\n'
}
msg_diagnose_check_rules() {
    printf '[1/4] 检查 udev 规则...\n'
}
msg_diagnose_rule_missing() {
    printf '  ✗ 规则文件不存在：%s\n' "$1"
}
msg_diagnose_install_hint() {
    printf '    请先运行：sudo %s/install-udev.sh\n' "$1"
}
msg_diagnose_rule_exists() {
    printf '  ✓ 规则文件存在：%s\n' "$1"
}
msg_diagnose_rule_syntax_ok() {
    printf '  ✓ udev 规则语法检查通过\n'
}
msg_diagnose_rule_syntax_fail() {
    printf '  ✗ udev 规则语法检查失败\n'
}
msg_diagnose_udev_verify_unsupported() {
    printf '  - 当前 udevadm 不支持 verify，跳过语法检查\n'
}
msg_diagnose_check_service() {
    printf '[2/4] 检查 systemd 触发服务...\n'
}
msg_diagnose_service_missing() {
    printf '  ✗ 服务文件不存在：%s\n' "$1"
}
msg_diagnose_service_exists() {
    printf '  ✓ 服务文件存在：%s\n' "$1"
}
msg_diagnose_automount_enabled() {
    printf '  ✓ 已启用自动挂载 drop-in：%s\n' "$1"
}
msg_diagnose_automount_disabled() {
    printf '  - 未启用自动挂载 drop-in（依赖系统已有挂载）\n'
}
msg_diagnose_unit_syntax_ok() {
    printf '  ✓ systemd 单元语法检查通过\n'
}
msg_diagnose_unit_syntax_fail() {
    printf '  ✗ systemd 单元语法检查失败\n'
}
msg_diagnose_systemd_analyze_missing() {
    printf '  - 未找到 systemd-analyze，跳过单元语法检查\n'
}
msg_diagnose_exec_ok() {
    printf '  ✓ 解释器可执行：%s\n' "$1"
}
msg_diagnose_exec_missing() {
    printf '  ✗ 解释器不存在或不可执行：%s\n' "$1"
}
msg_diagnose_exec_hint() {
    printf '    请检查单元模板路径，或重新运行 install-udev.sh\n'
}
msg_diagnose_check_devices() {
    printf '[3/4] 列出候选存储设备...\n'
}
msg_diagnose_lsblk_missing() {
    printf '  - 未找到 lsblk，跳过设备枚举\n'
}
msg_diagnose_check_match() {
    printf '[4/4] 检查规则匹配...\n'
}
msg_diagnose_no_device() {
    printf '  - 未发现候选存储设备，跳过规则匹配检查\n'
}
msg_diagnose_manual_device_hint() {
    printf '    插入相机卡后可手动指定：sudo %s sda1\n' "$1"
}
msg_diagnose_non_root() {
    printf '  - 非 root 运行无法读取块设备，跳过规则匹配检查\n'
}
msg_diagnose_sudo_hint() {
    printf '    如需准确结果，请使用：sudo %s %s\n' "$1" "$2"
}
msg_diagnose_device_missing() {
    printf '  ✗ 设备不存在：/dev/%s\n' "$1"
}
msg_diagnose_target_device() {
    printf '  - 目标设备：/dev/%s\n' "$1"
}
msg_diagnose_syspath_fail() {
    printf '  ✗ 无法获取 sysfs 路径\n'
}
msg_diagnose_rule_hit() {
    printf '  ✓ 规则命中，会触发 nas-photosync-trigger@ 服务\n'
}
msg_diagnose_rule_miss() {
    printf '  ⚠ 规则未命中，不会触发 NAS PhotoSync\n'
}
msg_diagnose_rule_miss_reasons() {
    printf '    可能原因：文件系统不是 exfat/vfat/ntfs，或 udev 尚未识别分区\n'
}
msg_diagnose_rule_miss_cmd() {
    printf '    完整输出：sudo udevadm test "%s"\n' "$1"
}
msg_diagnose_udevadm_fail() {
    printf '  ⚠ udevadm test 执行失败\n'
}
msg_diagnose_failed_summary() {
    printf '检查发现问题，请按上面的提示修复。\n'
}
msg_diagnose_done() {
    printf '检查完成。\n'
}
msg_diagnose_monitor_hint() {
    printf '实时观察插入事件：\n'
}
msg_diagnose_log_hint() {
    printf '查看同步日志：\n'
}

# nas-photosync-watch.sh
msg_watch_cd_fail() {
    printf '错误: 无法进入项目目录: %s\n' "$1"
}
msg_watch_not_project() {
    printf '错误: 当前目录不是 NAS PhotoSync 项目根目录: %s\n' "$1"
}
msg_watch_uv_missing() {
    printf '错误: 未找到 uv。\n'
}
msg_watch_uv_install_hint() {
    printf '请先安装 uv（https://docs.astral.sh/uv/），然后重新运行本脚本。\n'
}

# export-image.sh
msg_export_usage() {
    printf '用法：%s [-t 镜像] [-o 文件] [-f]\n' "$1"
    printf '\n'
    printf '把 NAS PhotoSync 镜像导出为 gzip 压缩的 tar 包，用于离线分发。\n'
    printf '\n'
    printf '选项：\n'
    printf '  -t, --tag 镜像     要导出的镜像引用（默认：%s）\n' "$2"
    printf '  -o, --output 文件  输出路径（默认：./nas-photosync-<标签>.tar.gz）\n'
    printf '  -f, --force        覆盖已存在的输出文件\n'
    printf '  -h, --help         显示本帮助\n'
}
msg_export_missing_value() {
    printf '错误：选项 %s 需要一个取值\n' "$1"
}
msg_export_unknown_option() {
    printf '错误：未知选项 %s\n' "$1"
}
msg_export_missing_docker() {
    printf '错误：未找到 docker，请先安装 Docker\n'
}
msg_export_missing_image() {
    printf '错误：本地没有镜像 %s，请先构建或拉取\n' "$1"
}
msg_export_refuse_overwrite() {
    printf '错误：%s 已存在，如需覆盖请加 --force\n' "$1"
}
msg_export_start() {
    printf '正在导出 %s -> %s ...\n' "$1" "$2"
}
msg_export_done() {
    printf '完成：%s（%s）\n' "$1" "$2"
}
msg_export_next_scp() {
    printf '拷贝到目标机器：\n  scp %s NAS_HOST:/tmp/\n' "$1"
}
msg_export_next_load() {
    printf '在目标机器载入：\n  gunzip -c /tmp/%s | docker load\n' "$1"
}
msg_export_next_tag() {
    printf '然后启动容器：\n  NAS_PHOTOSYNC_IMAGE=%s docker compose -f docker/compose.yaml up -d\n' "$1"
}
