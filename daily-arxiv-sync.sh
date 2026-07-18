#!/bin/bash
################################################################################
# AlphaXiv Daily Sync - 每日自动同步 alphaxiv 热门论文 + 深度解读
# 环境: Linux/macOS
# 流程: 抓取基础框架 → Claude/Codex 深度解读 → git push
################################################################################

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -f "$SCRIPT_DIR/.env" ]; then
    while IFS='=' read -r key value; do
        case "$key" in
            ''|\#*) continue ;;
        esac
        if [ -z "${!key+x}" ]; then
            export "$key=$value"
        fi
    done < "$SCRIPT_DIR/.env"
fi

PYTHON_SCRIPT="$SCRIPT_DIR/fetch_alphaxiv.py"
LOG_DIR="$SCRIPT_DIR/logs"
LOG_FILE="$LOG_DIR/alphaxiv-sync-$(date +%Y-%m-%d).log"
REPO_DIR="${REPO_DIR:-${OBSIDIAN_VAULT:-/root/data/AGI-Frontier}}"
TODAY_SHORT=$(date +%-m.%d)
DEEP_READ_EXECUTOR="${DEEP_READ_EXECUTOR:-codex}"
CODEX_BIN="${CODEX_BIN:-/root/.local/bin/codex}"
CLAUDE_BIN="${CLAUDE_BIN:-claude}"
DEEP_READ_TIMEOUT_SECONDS="${DEEP_READ_TIMEOUT_SECONDS:-1800}"
MAX_RETRIES="${MAX_RETRIES:-5}"
ENABLE_GIT_PUSH="${ENABLE_GIT_PUSH:-true}"
TARGET_YEAR="${TARGET_YEAR:-$(date +%Y)}"

tg_notify() {
    local msg="$1"
    if [ -z "${TG_BOT_TOKEN:-}" ] || [ -z "${TG_CHAT_ID:-}" ]; then
        return 0
    fi
    curl -s -X POST "https://api.telegram.org/bot${TG_BOT_TOKEN}/sendMessage" \
        -d chat_id="$TG_CHAT_ID" \
        -d text="$msg" > /dev/null 2>&1
}

# 创建日志目录
mkdir -p "$LOG_DIR"

# 日志函数
log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" | tee -a "$LOG_FILE"
}

git_pull_rebase_or_stop() {
    local stage="$1"

    cd "$REPO_DIR" || {
        log "${stage}: 错误，无法进入目标仓库: $REPO_DIR"
        tg_notify "❌ AlphaXiv $(date +%m.%d) Git流程失败：无法进入目标仓库"
        exit 1
    }

    log "${stage}: 执行 git pull --rebase origin main"
    if git pull --rebase origin main 2>&1 | tee -a "$LOG_FILE"; then
        log "${stage}: git pull --rebase 成功"
        return 0
    fi

    log "${stage}: git pull --rebase 失败，安全停止；不使用 ours/theirs、不 force push、不自动覆盖"
    git status --short --branch 2>&1 | tee -a "$LOG_FILE"
    if [ -d "$REPO_DIR/.git/rebase-merge" ] || [ -d "$REPO_DIR/.git/rebase-apply" ]; then
        log "${stage}: 检测到 rebase 进行中，执行 git rebase --abort 保持本地状态"
        git rebase --abort 2>&1 | tee -a "$LOG_FILE" || true
    fi
    tg_notify "❌ AlphaXiv $(date +%m.%d) Git rebase失败，已安全停止；未覆盖、未force push，请手动检查"
    exit 1
}

log "=========================================="
log "开始每日alphaxiv同步任务"
log "深度解读执行器: ${DEEP_READ_EXECUTOR}"
log "=========================================="

# 检查Python脚本是否存在
if [ ! -f "$PYTHON_SCRIPT" ]; then
    log "错误: Python脚本不存在: $PYTHON_SCRIPT"
    exit 1
fi

if [ ! -d "$REPO_DIR" ]; then
    log "错误: 目标仓库不存在: $REPO_DIR"
    tg_notify "❌ AlphaXiv $(date +%m.%d) 任务失败：目标仓库不存在"
    exit 1
fi

# 检查网络连接
if ! ping -c 1 -W 5 www.alphaxiv.org &> /dev/null; then
    log "警告: 无法连接到alphaxiv.org"
    log "尝试继续执行..."
fi

# ==================== 阶段0: 生成前同步远端 ====================
git_pull_rebase_or_stop "[阶段0/3] 生成前同步"

# ==================== 阶段1: 基础框架抓取 ====================
log "[阶段1/3] 执行数据获取脚本..."
STAGE1_START=$(date +%s)

python3 "$PYTHON_SCRIPT" 2>&1 | tee -a "$LOG_FILE"
FETCH_EXIT=${PIPESTATUS[0]}

STAGE1_END=$(date +%s)
log "[阶段1/3] 基础框架完成，耗时 $((STAGE1_END - STAGE1_START)) 秒"

if [ $FETCH_EXIT -ne 0 ]; then
    log "基础框架抓取失败，跳过后续步骤"
    tg_notify "❌ AlphaXiv $(date +%m.%d) 基础抓取失败，深度解读未执行"
    exit 1
fi

# ==================== 阶段2: LLM深度解读（循环重试直到完成） ====================
TODAY_FILE="$REPO_DIR/FrontierPaper/alphaXiv解读/$(date +%Y)/$(date +%m)/$(date +%Y.%m.%d)-AlphaXiv-Top10.md"
DEEP_READ_COMPLETE=false
ATTEMPT=0
STAGE2_START=$(date +%s)

if [ "$DEEP_READ_EXECUTOR" = "none" ]; then
    log "[阶段2/3] DEEP_READ_EXECUTOR=none，已跳过深度解读和git推送"
    tg_notify "ℹ️ AlphaXiv $(date +%m.%d) 基础框架已生成，深度解读已跳过"
    exit 0
fi

build_prompt() {
    local attempt="$1"
    local executor_hint="$2"
    local action="深度解读"
    if [ "$attempt" -gt 1 ]; then
        action="继续完成"
    fi

    cat <<EOF
请按照 .claude/commands/alphaxiv-deep-read.md 中的指令，${action}今天(${TODAY_SHORT})的论文。年份${TARGET_YEAR}。

当前运行在 ${executor_hint} 中。如果指令里提到其他工具体系的能力，请用当前环境可用的等价能力执行：读取本地文件、用 shell/curl 获取 arXiv 页面或 PDF、用 pdftotext/pypdf 提取文本、再直接编辑目标 markdown 文件。

部分论文可能已完成，请只处理仍有「待补充」标记的部分。务必保持原有解读逻辑和费曼学习法风格，用类比和大白话解释。
EOF
}

run_deep_read() {
    local prompt="$1"
    local output_file="$2"

    case "$DEEP_READ_EXECUTOR" in
        codex)
            if [ ! -x "$CODEX_BIN" ]; then
                log "错误: Codex CLI不存在或不可执行: $CODEX_BIN"
                return 127
            fi
            timeout "$DEEP_READ_TIMEOUT_SECONDS" "$CODEX_BIN" \
                -a never \
                -s danger-full-access \
                exec \
                --cd "$REPO_DIR" \
                --output-last-message "$output_file" \
                "$prompt"
            ;;
        claude)
            if ! command -v "$CLAUDE_BIN" >/dev/null 2>&1; then
                log "错误: Claude CLI不存在或不可执行: $CLAUDE_BIN"
                return 127
            fi
            cd "$REPO_DIR" || return 1
            timeout "$DEEP_READ_TIMEOUT_SECONDS" "$CLAUDE_BIN" -p "$prompt" | tee "$output_file"
            ;;
        none)
            log "[阶段2/3] DEEP_READ_EXECUTOR=none，跳过深度解读"
            return 0
            ;;
        *)
            log "错误: 不支持的 DEEP_READ_EXECUTOR: $DEEP_READ_EXECUTOR（支持 codex|claude|none）"
            return 2
            ;;
    esac
}

case "$DEEP_READ_EXECUTOR" in
    codex) EXECUTOR_HINT="Codex CLI" ;;
    claude) EXECUTOR_HINT="Claude CLI" ;;
    *) EXECUTOR_HINT="$DEEP_READ_EXECUTOR" ;;
esac

while [ "$DEEP_READ_EXECUTOR" != "none" ] && [ "$DEEP_READ_COMPLETE" = false ] && [ $ATTEMPT -lt $MAX_RETRIES ]; do
    ATTEMPT=$((ATTEMPT + 1))
    log "[阶段2/3] 第${ATTEMPT}轮深度解读（最多${MAX_RETRIES}轮）..."

    PROMPT="$(build_prompt "$ATTEMPT" "$EXECUTOR_HINT")"

    cd "$REPO_DIR"
    ROUND_OUTPUT="$LOG_DIR/${DEEP_READ_EXECUTOR}-deep-read-$(date +%Y-%m-%d)-attempt-${ATTEMPT}.out"
    run_deep_read "$PROMPT" "$ROUND_OUTPUT" 2>&1 | tee -a "$LOG_FILE"
    LLM_EXIT=${PIPESTATUS[0]}

    ROUND_END=$(date +%s)
    log "[阶段2/3] 第${ATTEMPT}轮完成，耗时 $((ROUND_END - STAGE2_START)) 秒累计，退出码 $LLM_EXIT"

    if [ $LLM_EXIT -eq 124 ]; then
        log "[阶段2/3] 第${ATTEMPT}轮超时(${DEEP_READ_TIMEOUT_SECONDS}秒)"
    elif [ $LLM_EXIT -ne 0 ]; then
        log "[阶段2/3] 第${ATTEMPT}轮异常退出(退出码$LLM_EXIT)"
    fi

    if [ -f "$ROUND_OUTPUT" ] && grep -Eiq "not logged in|please run /login|authentication|auth failed|unauthorized" "$ROUND_OUTPUT"; then
        log "[阶段2/3] 第${ATTEMPT}轮输出疑似认证失败，停止重试"
        break
    fi

    # 校验完成度
    if [ ! -f "$TODAY_FILE" ]; then
        log "[校验] 错误: 今日文件不存在: $TODAY_FILE"
        break
    fi

    PENDING_COUNT=$(grep -c "待补充" "$TODAY_FILE" 2>/dev/null)
    PENDING_COUNT=${PENDING_COUNT:-0}
    if [ "$PENDING_COUNT" -eq 0 ] || [ "$PENDING_COUNT" = "0" ]; then
        log "[校验] 深度解读全部完成，无「待补充」标记"
        DEEP_READ_COMPLETE=true
    else
        log "[校验] 仍有 ${PENDING_COUNT} 处「待补充」标记"
    fi
done

STAGE2_END=$(date +%s)
log "[阶段2/3] 深度解读阶段结束，共${ATTEMPT}轮，总耗时 $((STAGE2_END - STAGE2_START)) 秒，完成: $DEEP_READ_COMPLETE"

if [ "$DEEP_READ_COMPLETE" = false ]; then
    log "[阶段2/3] 深度解读未完成，不执行git push"
    tg_notify "❌ AlphaXiv $(date +%m.%d) 深度解读失败，${MAX_RETRIES}轮后仍有待补充，未推送"
    exit 1
fi

# ==================== 阶段3: Git推送 ====================
log "[阶段3/3] 推送到远端仓库..."
STAGE3_START=$(date +%s)

cd "$REPO_DIR"
DATE_STR=$(date +%Y.%m.%d)
if [ ! -f "$TODAY_FILE" ]; then
    log "[阶段3/3] 错误: 今日文件不存在，拒绝提交: $TODAY_FILE"
    tg_notify "❌ AlphaXiv $(date +%m.%d) Git提交失败：今日文件不存在"
    exit 1
fi
git add -- "$TODAY_FILE"

if [ "$DEEP_READ_COMPLETE" = true ]; then
    COMMIT_MSG="自动同步+深度解读: ${DATE_STR} AlphaXiv Top10 论文"
else
    COMMIT_MSG="自动同步(深度解读部分完成): ${DATE_STR} AlphaXiv Top10 论文"
fi

# 检查是否有变更需要提交
if git diff --cached --quiet; then
    log "无新变更，跳过提交"
elif [ "$ENABLE_GIT_PUSH" != "true" ]; then
    log "检测到新变更，但 ENABLE_GIT_PUSH=${ENABLE_GIT_PUSH}，跳过提交推送"
else
    git commit -m "$COMMIT_MSG" 2>&1 | tee -a "$LOG_FILE"
    COMMIT_EXIT=${PIPESTATUS[0]}
    if [ $COMMIT_EXIT -ne 0 ]; then
        log "Git提交失败(退出码${COMMIT_EXIT})，停止推送"
        tg_notify "❌ AlphaXiv $(date +%m.%d) Git提交失败，未推送"
        exit 1
    fi

    git_pull_rebase_or_stop "[阶段3/3] push前同步"

    git push 2>&1 | tee -a "$LOG_FILE"
    PUSH_EXIT=${PIPESTATUS[0]}

    if [ $PUSH_EXIT -eq 0 ]; then
        log "Git推送成功"
        tg_notify "✅ AlphaXiv $(date +%m.%d) 深度解读完成，已推送到GitHub（${ATTEMPT}轮，耗时$((STAGE2_END - STAGE2_START))秒）"
    else
        log "Git推送失败(退出码${PUSH_EXIT})，已停止；不重试rebase、不force push"
        tg_notify "⚠️ AlphaXiv $(date +%m.%d) 深度解读完成但Git推送失败，已安全停止，请手动检查"
        exit 1
    fi
fi

STAGE3_END=$(date +%s)
TOTAL_TIME=$((STAGE3_END - STAGE1_START))

log "=========================================="
log "全部完成! 总耗时 ${TOTAL_TIME} 秒"
log "  阶段1 基础抓取: $((STAGE1_END - STAGE1_START))s"
log "  阶段2 深度解读: $((STAGE2_END - STAGE2_START))s"
if [ -n "$RETRY_START" ]; then
    log "  阶段2 重试:     $((RETRY_END - RETRY_START))s"
fi
log "  阶段3 Git推送:  $((STAGE3_END - STAGE3_START))s"
log "  深度解读完成:   $DEEP_READ_COMPLETE"
log "=========================================="

# 清理超过7天的日志
find "$LOG_DIR" -name "alphaxiv-sync-*.log" -mtime +7 -delete

exit 0
