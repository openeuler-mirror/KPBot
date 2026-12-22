# ----------------------------------------------------------------------------------------------------------
# Copyright (c) 2026 Huawei Technologies Co., Ltd.
# KPBot install.sh — Install KPBot skills into AI coding tools (Claude Code / OpenCode)
# ----------------------------------------------------------------------------------------------------------

set -e

# --- Plugin selection: --plugins <a,b> / --plugins=<a,b> / --list-plugins ---
# Stripped from the positional arguments before anything else reads them, so the
# level/tool/install_path parsing below (and the Codex/DSH dispatch) never sees
# them. --plugins limits the install set to the named plugins plus their
# dependency closure (tools/catalog_select.py); without it everything is installed.
KPBOT_PLUGINS=""
KPBOT_HAS_PLUGINS=0
KPBOT_LIST_PLUGINS=0
_kp_args=()
_kp_expect=0
for _kp_arg in "$@"; do
    if [ "$_kp_expect" -eq 1 ]; then
        KPBOT_PLUGINS="${KPBOT_PLUGINS:+$KPBOT_PLUGINS,}$_kp_arg"
        _kp_expect=0
        continue
    fi
    case "$_kp_arg" in
        --plugins)      KPBOT_HAS_PLUGINS=1; _kp_expect=1 ;;
        --plugins=*)    KPBOT_HAS_PLUGINS=1; KPBOT_PLUGINS="${KPBOT_PLUGINS:+$KPBOT_PLUGINS,}${_kp_arg#--plugins=}" ;;
        --list-plugins) KPBOT_LIST_PLUGINS=1 ;;
        *)              _kp_args+=("$_kp_arg") ;;
    esac
done
if [ "$_kp_expect" -eq 1 ] || { [ "$KPBOT_HAS_PLUGINS" -eq 1 ] && [ -z "${KPBOT_PLUGINS//[ ,	]/}" ]; }; then
    echo "install.sh: --plugins needs a comma-separated list of plugin names (see --list-plugins)" >&2
    exit 1
fi
set -- ${_kp_args[@]+"${_kp_args[@]}"}

case "${1:-}:${2:-}" in
    codex:*|project:codex|global:codex)
        _codex_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
        if [ "$KPBOT_LIST_PLUGINS" -eq 1 ]; then
            _codex_py_cands=()
            [ -n "${KPBOT_PYTHON:-}" ] && _codex_py_cands+=("$KPBOT_PYTHON")
            _codex_py_cands+=(python3 python)
            for _cand in "${_codex_py_cands[@]}"; do
                if command -v "$_cand" >/dev/null 2>&1 && \
                   "$_cand" -c 'import sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' >/dev/null 2>&1; then
                    exec "$_cand" "$_codex_root/tools/catalog_select.py" codex --list-plugins
                fi
            done
            echo "install.sh: python 3 is required for --list-plugins" >&2
            exit 1
        fi
        if [ -n "$KPBOT_PLUGINS" ]; then
            exec bash "$_codex_root/bin/_codex.sh" install "$@" --plugins "$KPBOT_PLUGINS"
        fi
        exec bash "$_codex_root/bin/_codex.sh" install "$@"
        ;;
esac

# DSH is the first argument, or follows an explicit installation level.
# Later arguments may be legacy install paths named "dsh".
case "${1:-}:${2:-}" in
    dsh:*|project:dsh|global:dsh)
        _dsh_root="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
        _dsh_extra=()
        [ "$KPBOT_LIST_PLUGINS" -eq 1 ] && _dsh_extra+=(--list-plugins)
        [ -n "$KPBOT_PLUGINS" ] && _dsh_extra+=(--plugins "$KPBOT_PLUGINS")
        exec node "$_dsh_root/adapters/dsh/install.mjs" install "$@" ${_dsh_extra[@]+"${_dsh_extra[@]}"}
        ;;
esac

# --- Color & output helpers ---
if [ -t 1 ]; then
  GREEN='\033[0;32m'; YELLOW='\033[0;33m'; RED='\033[0;31m'
  CYAN='\033[0;36m'; BOLD='\033[1m'; DIM='\033[2m'; NC='\033[0m'
else
  GREEN=''; YELLOW=''; RED=''; CYAN=''; BOLD=''; DIM=''; NC=''
fi

ok()   { echo -e "  ${DIM}${GREEN}✓${NC}${DIM} $*${NC}"; }
warn() { echo -e "  ${YELLOW}⚠${NC}${DIM} $*${NC}"; }
err()  { echo -e "  ${RED}✗${NC}${DIM} $*${NC}"; }
info() { echo -e "  ${DIM}${CYAN}→${NC}${DIM} $*${NC}"; }
step() { echo -e "${DIM}$*${NC}"; }

PYTHON_BIN=""
_py_cands=()
[ -n "${KPBOT_PYTHON:-}" ] && _py_cands+=("$KPBOT_PYTHON")
_py_cands+=(python3 python)
for _cand in "${_py_cands[@]}"; do
    if command -v "$_cand" >/dev/null 2>&1 && \
       "$_cand" -c 'import json,sys; sys.exit(0 if sys.version_info[0] >= 3 else 1)' >/dev/null 2>&1; then
        PYTHON_BIN="$_cand"
        break
    fi
done

python_path() {
    if command -v cygpath >/dev/null 2>&1; then
        cygpath -am "$1"
    else
        printf '%s' "$1"
    fi
}

# Safe install config file with backup and conflict handling.
# $1 = generated temp file path
# $2 = target file path
# $3 = display name
# $4 = install level (global/project)
safe_install_file() {
    local tmpfile="$1"
    local target="$2"
    local name="$3"
    local level="$4"

    # Idempotency: skip if identical
    if [ -e "$target" ] && diff -q "$tmpfile" "$target" > /dev/null 2>&1; then
        info "$name already up to date"
        rm -f "$tmpfile"
        return 0
    fi

    # Backup existing file before overwriting
    if [ -e "$target" ] || [ -L "$target" ]; then
        local backup
        backup="${target}.bak.$(date +%Y%m%d_%H%M%S)"
        cp -a "$target" "$backup"
        warn "$name already exists, backed up to $(basename "$backup")"

        # Interactive prompt for global mode
        if [ "$level" = "global" ] && [ -t 0 ] && [ -t 1 ]; then
            echo ""
            echo -e "  ${BOLD}${YELLOW}⚠  $name 存在自定义内容，请选择操作：${NC}"
            echo -e "    ${BOLD}[O]${NC} 覆盖      - 用插件内容替换（原内容已备份）"
            echo -e "    ${BOLD}[M]${NC} 合并      - 插件内容置顶，保留原自定义内容"
            echo -e "    ${BOLD}[S]${NC} 跳过      - 保持现有文件不变"
            printf "  ${BOLD}${CYAN}→${NC} ${BOLD}请输入选择 [O/M/S]:${NC} "
            read -r choice < /dev/tty
            case "$choice" in
                [Mm]*)
                    cat "$tmpfile" > "${target}.new"
                    echo "" >> "${target}.new"
                    echo "<!-- === User custom content below === -->" >> "${target}.new"
                    echo "" >> "${target}.new"
                    cat "$target" >> "${target}.new"
                    mv "${target}.new" "$target"
                    ok "$name (merged with backup)"
                    rm -f "$tmpfile"
                    return 0
                    ;;
                [Ss]*)
                    info "$name skipped (backup preserved)"
                    rm -f "$tmpfile"
                    return 0
                    ;;
                *) ;; # default: overwrite
            esac
        fi
    fi

    # Overwrite (default for project mode or non-interactive)
    mv "$tmpfile" "$target"
    ok "$name installed"
}


BRAND="kpbot"

show_banner() {
  echo ""
  echo -e "${CYAN}"
  cat << 'BANNER'

██╗  ██╗██████╗ ██████╗  ██████╗ ████████╗
██║ ██╔╝██╔══██╗██╔══██╗██╔═══██╗╚══██╔══╝
█████╔╝ ██████╔╝██████╔╝██║   ██║   ██║   
██╔═██╗ ██╔═══╝ ██╔══██╗██║   ██║   ██║   
██║  ██╗██║     ██████╔╝╚██████╔╝   ██║   
╚═╝  ╚═╝╚═╝     ╚═════╝  ╚═════╝    ╚═╝   
                                          
BANNER
  echo -e "${NC}"
  echo -e "  ${BOLD}鲲鹏/ARM 高性能计算工具集${NC}"
  echo ""
}

show_help() {
    cat << EOF
KPBot - 鲲鹏/ARM 高性能计算工具集安装器

Usage: install.sh [level] [tool] [install_path]

Arguments:
  level        - Installation level: "project" (default) or "global"
  tool         - Target tool: "claude" (default), "opencode", "codex", or "dsh"
  install_path - Project-level installation directory (default: current working directory)

Options:
  --help                 - Show this help message
  --plugins <a,b,...>    - Install only these plugins and the plugins they depend on
                           (e.g. kpbot-db-mysql, or the bundle kpbot-database-storage).
                           The list replaces the previous KPBot install set: plugins left
                           out are uninstalled. Without --plugins every plugin is installed.
  --list-plugins         - List the plugins available for the tool and exit
                           (columns: plugin, kind, skills, dependencies)

Examples:
  install.sh                              # Project-level, Claude Code
  install.sh project claude               # Project-level, Claude Code
  install.sh global claude                # Global-level, Claude Code
  install.sh project opencode             # Project-level, OpenCode
  install.sh global opencode              # Global-level, OpenCode
  install.sh project codex "/my project" # Codex project skills
  install.sh global codex                 # Codex user skills
  install.sh project claude /path/to/proj # Project-level, Claude Code, custom path
  install.sh project claude --plugins kpbot-db-mysql      # MySQL plugin (+ its dependencies) only
  install.sh project opencode --plugins kpbot-database-storage  # every database-storage plugin
  install.sh global codex --list-plugins  # Plugins available for Codex
  install.sh project dsh "/my project"    # DSH project root (spaces supported)
  install.sh global dsh                    # DSH_HOME or ~/.dsh
  install.sh global dsh "/my dsh home"     # Custom DSH home

Installation paths:
  Claude:   .claude/skills/     + CLAUDE.md in project root (project)
            ~/.claude/skills/   + ~/.claude/CLAUDE.md (global)
  OpenCode: .opencode/skills/   + AGENTS.md in project root (project)
            ${XDG_CONFIG_HOME:-~/.config}/opencode/ + AGENTS.md (global)
  DSH:      .dsh/skills/ (project)
            DSH_HOME/skills/ or ~/.dsh/skills/ (global; explicit path overrides DSH home)
  Codex:    .agents/skills/ (project), ~/.agents/skills/ (global)

After installation, launch directly:
  Claude:   claude
  OpenCode: opencode
  Codex:    codex
EOF
}

LEVEL="project"
TOOL="claude"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$SCRIPT_DIR"
VERSION=$("${PYTHON_BIN}" -c 'import json,sys; sys.stdout.buffer.write(str(json.load(open(sys.argv[1], encoding="utf-8"))["version"]).encode("utf-8"))' "$(python_path "$PLUGIN_ROOT/package.json")" 2>/dev/null || echo "unknown")
# Plugins root (used for shared scripts under skills/shared/core/)
PLUGINS_DIR="$PLUGIN_ROOT/skills"

# --- No arguments: show error + usage ---
if [ $# -eq 0 ] && [ -z "$KPBOT_PLUGINS" ] && [ "$KPBOT_LIST_PLUGINS" -eq 0 ]; then
    echo -e "${RED}${BOLD}错误：未指定任何参数${NC}"
    echo ""
    show_help
    exit 1
fi

# --- Parse arguments ---
for arg in "$@"; do
    case "$arg" in
        -h|--help)         show_help; exit 0 ;;
        global|project)    LEVEL="$arg" ;;
        claude|opencode)   TOOL="$arg" ;;
    esac
done

# If last argument is not a known keyword, treat it as install_path
INSTALL_PATH=""
if [ $# -gt 0 ]; then
    last_arg="${!#}"
    case "$last_arg" in
        --help|global|project|claude|opencode) ;;
        *) INSTALL_PATH="$last_arg" ;;
    esac
fi

if [ -z "$PYTHON_BIN" ]; then
    err "python 3.x is required but not found in PATH (tried: KPBOT_PYTHON, python3, python). Install python3 and retry."
    exit 1
fi

if [ "$KPBOT_LIST_PLUGINS" -eq 1 ]; then
    exec "${PYTHON_BIN}" "$(python_path "$PLUGIN_ROOT/tools/catalog_select.py")" "$TOOL" --list-plugins
fi

# --- Catalog selection (docs/governance/repo-structure.md section 1.1) ---
# Runs before any mkdir/rm below, so a bad catalog stops the install with the
# project directory and the previous installation untouched.
SKILL_COUNT=0
SKILLS_TO_INSTALL=""
# catalog/skills.json + catalog/packages.json are the single source of truth for
# which skills exist and which platforms they support; the install set always
# comes from tools/catalog_select.py. There is no directory walk to fall back
# to: the skills live in two layouts (package skills/ trees and skills/domains,
# workflows, tools), and only the catalog describes both. A missing, unreadable
# or stale catalog, or one that selects nothing for the tool, stops the install:
# an empty set would otherwise retire every previously installed skill.
# Output rows: <id>\t<source>\t<package_dir>\t<package>\t<plugin_root>.
# In published npm packages, catalog/skills.json + catalog/packages.json are
# pre-generated during prepublishOnly. In a fresh source checkout (where neither
# file is tracked in git), tools/catalog_select.py builds the catalog in memory
# from skills/ when tools/build_catalog.py is present (unless disabled via
# KPBOT_NO_AUTOBUILD_CATALOG=1). Half-missing or broken catalogs still abort.
if [ ! -f "$PLUGIN_ROOT/catalog/skills.json" ] || [ ! -f "$PLUGIN_ROOT/catalog/packages.json" ]; then
    if [ -f "$PLUGIN_ROOT/catalog/skills.json" ] || [ -f "$PLUGIN_ROOT/catalog/packages.json" ] || \
       [ "${KPBOT_NO_AUTOBUILD_CATALOG:-}" = "1" ] || [ ! -f "$PLUGIN_ROOT/tools/build_catalog.py" ]; then
        err "catalog/skills.json or catalog/packages.json is missing; run tools/build_catalog.py to regenerate it."
        exit 1
    fi
fi
catalog_err="$(mktemp)"
SELECT_ARGS=("$TOOL")
if [ -n "$KPBOT_PLUGINS" ]; then
    SELECT_ARGS+=(--plugins "$KPBOT_PLUGINS")
fi
# The selector path goes through python_path: the interpreter can be a native Windows
# binary under Git Bash, which does not read an MSYS-style /d/... path.
if ! CATALOG_ROWS="$("${PYTHON_BIN}" "$(python_path "$PLUGIN_ROOT/tools/catalog_select.py")" "${SELECT_ARGS[@]}" 2>"$catalog_err")"; then
    err "catalog unusable for $TOOL: $(cat "$catalog_err" 2>/dev/null)"
    err "Run tools/build_catalog.py and tools/validate_catalog.py, then retry."
    rm -f "$catalog_err"
    exit 1
fi
rm -f "$catalog_err"
SKILL_SOURCE=""
SKILL_PACKAGES=""
while IFS=$'\t' read -r name src pkgdir pkg plugin; do
    [ -n "$name" ] || continue
    case " $SKILLS_TO_INSTALL " in
        *" $name "*) continue ;;
    esac
    SKILLS_TO_INSTALL="$SKILLS_TO_INSTALL $name"
    SKILL_COUNT=$((SKILL_COUNT + 1))
    # src is consumed by cp below, which reads both the MSYS and the D:/ form;
    # keep it as the selector printed it (cygpath re-encodes non-ASCII names
    # under some Git Bash locales).
    SKILL_SOURCE="${SKILL_SOURCE:+$SKILL_SOURCE$'\n'}$name=$src"
    SKILL_PACKAGES="${SKILL_PACKAGES:+$SKILL_PACKAGES$'\n'}$name=$pkg"
done <<< "$CATALOG_ROWS"
if [ "$SKILL_COUNT" -eq 0 ]; then
    err "catalog selects no skill for $TOOL; run tools/build_catalog.py and tools/validate_catalog.py, then retry."
    exit 1
fi

# --- Determine config root directory ---
if [ "$LEVEL" = "global" ]; then
    if [ "$TOOL" = "opencode" ]; then
        CONFIG_ROOT="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
    else
        CONFIG_ROOT="$HOME/.claude"
    fi
else
    # Project-level: default to current directory, allow override via install_path arg
    if [ -n "$INSTALL_PATH" ]; then
        if ! mkdir -p "$INSTALL_PATH" 2>/dev/null; then
            err "Cannot create install path: $INSTALL_PATH"
            exit 1
        fi
        INSTALL_BASE="$(cd "$INSTALL_PATH" && pwd)"
    else
        INSTALL_BASE="$PWD"
    fi
    CONFIG_ROOT_BASE="$INSTALL_BASE"

    if [ "$TOOL" = "opencode" ]; then
        CONFIG_ROOT="$CONFIG_ROOT_BASE/.opencode"
    else
        CONFIG_ROOT="$CONFIG_ROOT_BASE/.claude"
    fi
fi

# --- Clean up legacy brand subdirectory ---
if [ -e "$CONFIG_ROOT/$BRAND" ] || [ -L "$CONFIG_ROOT/$BRAND" ]; then
    rm -rf "$CONFIG_ROOT/$BRAND"
fi

show_banner
echo "  Tool:      $TOOL"
echo "  Level:     $LEVEL"
echo "  Path:      $CONFIG_ROOT"
echo ""

# --- Step 0: Preview ---
step "[0/4] Checking items to be installed..."

echo ""
echo -e "${BOLD}以下内容将被安装/替换：${NC}"
echo ""

if [ "$SKILL_COUNT" -gt 0 ]; then
    echo -e "${CYAN}Skills (${SKILL_COUNT} 项)：${NC}"
    for name in $SKILLS_TO_INSTALL; do
        target="$CONFIG_ROOT/skills/$name"
        if [ -e "$target" ] || [ -L "$target" ]; then
            echo -e "  ${YELLOW}$name${NC}"
        else
            echo -e "  ${GREEN}$name${NC}"
        fi
    done
    echo ""
fi

# Config file preview
if [ "$TOOL" = "opencode" ]; then
    config_name="AGENTS.md"
else
    config_name="CLAUDE.md"
fi

if [ "$LEVEL" = "project" ]; then
    config_target="$INSTALL_BASE/$config_name"
else
    config_target="$CONFIG_ROOT/$config_name"
fi

echo -e "${CYAN}配置文件：${NC}"
if [ -e "$config_target" ] || [ -L "$config_target" ]; then
    echo -e "  ${YELLOW}$config_name${NC} (将被替换)"
else
    echo -e "  ${GREEN}$config_name${NC} (将创建)"
fi

echo ""
echo -e "${BOLD}${YELLOW}注意：仅替换上述 KPBot 相关内容，不影响其他已存在的 skills${NC}"
echo ""
ok "开始安装..."
echo ""

# --- Step 1: Copy skills (multi-plugin; OpenCode renders the staged copy) ---
step "[1/4] Setting up KPBot skills..."
mkdir -p "$CONFIG_ROOT/skills"

# 仅替换 KPBot 所属的 skills，保留用户自有的 skills：
# 1) 与当前插件源同名的 skill（KPBot 管理的名字，重装时整体刷新）
# 2) 上次安装清单 kpbot-manifest.json 中记录的 skill（覆盖已改名/下线的无主残留）
CLEAN_LIST="$SKILLS_TO_INSTALL"
if [ -f "$CONFIG_ROOT/kpbot-manifest.json" ]; then
    manifest_skills=$("${PYTHON_BIN}" - "$(python_path "$CONFIG_ROOT/kpbot-manifest.json")" "$TOOL" <<'PY'
import json, re, sys

def fail(reason, legacy=False):
    message = "KPBot manifest validation failed: " + reason + "\nManifest: " + sys.argv[1]
    if legacy:
        message += ("\nA legacy manifest may have recorded user-created skill directories."
                    "\nBack up the installation directory and manifest, then remove only the manifest file: "
                    + sys.argv[1] + "\nRetry the command after checking the backed-up skill directories.")
    else:
        message += "\nNo managed skills were removed. Restore a valid manifest from backup before retrying."
    sys.stderr.buffer.write((message + "\n").encode("utf-8"))
    raise SystemExit(1)

try:
    with open(sys.argv[1], encoding="utf-8") as stream:
        manifest = json.load(stream)
except (OSError, ValueError) as error:
    fail("Cannot read manifest: " + str(error))
if not isinstance(manifest, dict) or manifest.get("brand") != "KPBot" or manifest.get("tool") != sys.argv[2]:
    fail("Invalid KPBot installation manifest")
names = manifest.get("installed_skills")
if not isinstance(names, list):
    fail("Invalid installed_skills: expected an array")
for name in names:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
        fail("Invalid installed_skills entry: " + repr(name), legacy=True)
if len(names) != len(set(names)):
    fail("Invalid duplicate installed_skills in KPBot manifest")
sys.stdout.buffer.write(("\n".join(names) + "\n").encode("utf-8"))
PY
    )
    for ms in $manifest_skills; do
        case " $CLEAN_LIST " in
            *" $ms "*) ;;
            *) CLEAN_LIST="$CLEAN_LIST $ms" ;;
        esac
    done
fi
# 先拷到配置目录下的暂存目录，OpenCode 的平台渲染在暂存目录上完成；全部成功后才替换已安装的技能，
# 渲染失败时用户原有的安装保持原样（与 install.ps1 的 staging 做法一致）。
STAGE="$(mktemp -d "$CONFIG_ROOT/.kpbot-stage.XXXXXX")"
clean_count=0

# 基底：拷贝目标工具支持的 plugins 的 skills（claude 格式）
INSTALLED_NAMES=()   # 本次安装的 KPBot 技能名：安装期渲染只作用于这些目录
# Step 0 recorded <name>=<src> per skill in SKILL_SOURCE
    while IFS= read -r line; do
        [ -n "$line" ] || continue
        name="${line%%=*}"
        src="${line#*=}"
        rm -rf "${STAGE:?}/$name"
        cp -r "$src" "$STAGE/$name"
        INSTALLED_NAMES+=("$name")
    done <<< "$SKILL_SOURCE"
if [ "$TOOL" = "opencode" ]; then
    # 平台差异由渲染器应用到暂存目录中的本次安装技能（主源保持中立，规则见 docs/platforms/platform-adapters.md §3）。
    # 只传本次安装的技能名；此时已安装的技能尚未改动，失败时清理暂存目录即可退出。
    render_args=()
    for name in ${INSTALLED_NAMES[@]+"${INSTALLED_NAMES[@]}"}; do
        render_args+=(--skill "$name")
    done
    # Paths go through python_path: the interpreter is a native Windows binary under Git Bash,
    # which does not read an MSYS-style /d/... path for every argument shape.
    if ! "$PYTHON_BIN" "$(python_path "$PLUGIN_ROOT/tools/render_skills.py")" --installed-root "$(python_path "$STAGE")" --platform opencode ${render_args[@]+"${render_args[@]}"}; then
        err "OpenCode platform rendering failed; the skills listed above were not fully rendered."
        err "An agent definition that still carries a scalar tools key can stop OpenCode from starting, so the install stops here."
        rm -rf "${STAGE:?}"
        exit 1
    fi
    ok "OpenCode platform rendering applied to ${#INSTALLED_NAMES[@]} skills"
fi

# 渲染成功后才替换已安装的技能：先按 CLEAN_LIST 清理 KPBot 所属的旧目录，再把暂存目录里的技能移到位。
for name in $CLEAN_LIST; do
    if [ -e "$CONFIG_ROOT/skills/$name" ] || [ -L "$CONFIG_ROOT/skills/$name" ]; then
        rm -rf "$CONFIG_ROOT/skills/$name"
        clean_count=$((clean_count + 1))
    fi
done
for name in ${INSTALLED_NAMES[@]+"${INSTALLED_NAMES[@]}"}; do
    mv "$STAGE/$name" "$CONFIG_ROOT/skills/$name"
done
rm -rf "${STAGE:?}"
skill_count=$(ls -d "$CONFIG_ROOT/skills"/*/ 2>/dev/null | wc -l | tr -d ' ')

# Register skill-owned agents (agents/*.md) into the platform agent directory.
# 目录名 "agents" 在两种平台均被识别：
#   - Claude Code : .claude/agents/<name>.md
#   - OpenCode    : .opencode/agent/<name>.md 或 .opencode/agents/<name>.md（复数目录兼容）
# 使用 symlink 保持插件源为唯一事实源（single source of truth）。
mkdir -p "$CONFIG_ROOT/agents"
# Clean stale links pointing at skills that were just re-installed (idempotent)
find "$CONFIG_ROOT/agents" -maxdepth 1 -type l ! -exec test -e {} \; -delete 2>/dev/null || true
agent_count=0
for skill_dir in "$CONFIG_ROOT/skills"/*/; do
    [ -d "$skill_dir" ] || continue
    skill_name=$(basename "$skill_dir")
    [ -d "$skill_dir/agents" ] || continue
    for agent_file in "$skill_dir"/agents/*.md; do
        [ -f "$agent_file" ] || continue
        agent_name=$(basename "$agent_file")
        target="$CONFIG_ROOT/agents/$agent_name"
        if [ -e "$target" ] || [ -L "$target" ]; then
            continue
        fi
        ln -s "../skills/$skill_name/agents/$agent_name" "$target"
        agent_count=$((agent_count + 1))
        ok "Agent: $skill_name/agents/$agent_name"
    done
done

# Copy shared scripts (e.g. print_logo.sh) into skills whose SKILL.md references them
for skill_dir in "$CONFIG_ROOT/skills"/*/; do
    [ -d "$skill_dir" ] || continue
    [ -f "$skill_dir/SKILL.md" ] || continue
        for shared_script in "$PLUGINS_DIR/shared/core/"*.sh; do
        [ -f "$shared_script" ] || continue
        script_name=$(basename "$shared_script")
        if grep -q "$script_name" "$skill_dir/SKILL.md" 2>/dev/null; then
            mkdir -p "$skill_dir/scripts"
            [ -f "$skill_dir/scripts/$script_name" ] && continue
            cp "$shared_script" "$skill_dir/scripts/"
        fi
    done
done

# Ensure helper scripts (e.g. print_logo.sh) are executable
chmod +x "$CONFIG_ROOT/skills/"*"/scripts/"*.sh 2>/dev/null || true
# Also cover nested helper scripts (e.g. skills/<name>/scripts/tools/*.sh)
chmod +x "$CONFIG_ROOT/skills/"*"/scripts/"*"/"*.sh 2>/dev/null || true

# Final count
skill_count=$(ls -d "$CONFIG_ROOT/skills"/*/ 2>/dev/null | wc -l | tr -d ' ')
ok "Skills: $skill_count installed ($TOOL)"
echo ""

# --- Step 2: Install config file ---
step "[2/4] Installing configuration..."

config_src="$PLUGIN_ROOT/CLAUDE.md"

if [ "$TOOL" = "opencode" ]; then
    if [ "$LEVEL" = "project" ]; then
        config_target="$INSTALL_BASE/AGENTS.md"
    else
        config_target="$CONFIG_ROOT/AGENTS.md"
    fi
else
    if [ "$LEVEL" = "project" ]; then
        config_target="$INSTALL_BASE/CLAUDE.md"
    else
        config_target="$CONFIG_ROOT/CLAUDE.md"
    fi
fi

if [ ! -f "$config_src" ]; then
    # 配置文件不存在（仓库未提供 CLAUDE.md），跳过此步
    info "No CLAUDE.md in plugin root, skip config install"
elif [ "$config_src" = "$config_target" ]; then
    # Already at target location (running from plugin root with matching name)
    ok "$config_name already in place"
elif [ "$LEVEL" = "global" ] || { [ "$LEVEL" = "project" ] && [ "$INSTALL_BASE" != "$SCRIPT_DIR" ]; }; then
    # Need to rewrite relative paths to absolute
    PLUGIN_ROOT_ABS="$(realpath "$PLUGIN_ROOT")"
    ESCAPED_ROOT="$(echo "$PLUGIN_ROOT_ABS" | sed 's/#/\\#/g')"
    tmpfile=$(mktemp)
    sed \
      -e "s#](skills/#](${ESCAPED_ROOT}/skills/#g" \
      -e "s#\`skills/#\`${ESCAPED_ROOT}/skills/#g" \
      "$config_src" > "$tmpfile"
    safe_install_file "$tmpfile" "$config_target" "$config_name" "$LEVEL"
else
    # Project-level, same directory: create symlink
    if [ -e "$config_target" ] && [ ! -L "$config_target" ]; then
        backup="${config_target}.bak.$(date +%Y%m%d_%H%M%S)"
        cp -a "$config_target" "$backup"
        warn "$config_name already exists, backed up to $(basename "$backup")"
    fi
    ln -sf "$config_src" "$config_target"
    ok "$config_name"
fi
echo ""

# --- Step 3: Tool discovery ---
step "[3/4] Configuring tool discovery..."

if [ "$TOOL" = "opencode" ]; then
    # OpenCode auto-scans .opencode/skills/ — Step 1 already done
    ok "Auto-scan: skills/"
    if [ "$agent_count" -gt 0 ]; then
        ok "Auto-scan: agents/ ($agent_count subagent definition(s) registered)"
    fi
else
    # Claude: skills installed to .claude/skills/ in Step 1
    ok "Skills: $skill_count ready in .claude/skills/"
    if [ "$agent_count" -gt 0 ]; then
        ok "Agent files: $agent_count registered in .claude/agents/"
    fi
fi
echo ""

# --- Step 4: Health check & manifest ---
step "[4/4] Running health check..."
health_ok=true
health_errors=""

# Check skills directory
skills_dir="$CONFIG_ROOT/skills"
if [ -d "$skills_dir" ]; then
    count=$(ls -d "$skills_dir"/*/ 2>/dev/null | wc -l)
    [ "$count" -eq 0 ] && { health_errors="${health_errors}\n  ${YELLOW}⚠${NC} skills/ is empty"; }
else
    health_errors="${health_errors}\n  ${RED}✗${NC} skills/ missing"
    health_ok=false
fi

# Check config file (warning only — config is optional when plugin omits CLAUDE.md)
if [ "$TOOL" = "opencode" ]; then
    if [ "$LEVEL" = "project" ]; then
        [ -f "$INSTALL_BASE/AGENTS.md" ] || { health_errors="${health_errors}\n  ${YELLOW}⚠${NC} AGENTS.md not installed (no CLAUDE.md in plugin)"; }
    else
        [ -f "$CONFIG_ROOT/AGENTS.md" ] || { health_errors="${health_errors}\n  ${YELLOW}⚠${NC} AGENTS.md not installed (no CLAUDE.md in plugin)"; }
    fi
else
    if [ "$LEVEL" = "project" ]; then
        [ -f "$INSTALL_BASE/CLAUDE.md" ] || { health_errors="${health_errors}\n  ${YELLOW}⚠${NC} CLAUDE.md not installed (no CLAUDE.md in plugin)"; }
    else
        [ -f "$CONFIG_ROOT/CLAUDE.md" ] || { health_errors="${health_errors}\n  ${YELLOW}⚠${NC} CLAUDE.md not installed (no CLAUDE.md in plugin)"; }
    fi
fi

# Check for broken symlinks
broken=$(find "$CONFIG_ROOT/skills" -maxdepth 1 -type l ! -exec test -e {} \; -print 2>/dev/null | wc -l)
[ "$broken" -gt 0 ] && { health_errors="${health_errors}\n  ${YELLOW}⚠${NC} $broken broken symlinks in skills/"; }

# Generate manifest
MANIFEST="$CONFIG_ROOT/kpbot-manifest.json"
manifest_pkg_file="$(mktemp)"
printf '%s\n' "$SKILL_PACKAGES" > "$manifest_pkg_file"

"${PYTHON_BIN}" - \
  "$(python_path "$MANIFEST")" \
  "$VERSION" "$LEVEL" "$TOOL" "$CONFIG_ROOT" \
  "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  "$KPBOT_HAS_PLUGINS" "$KPBOT_PLUGINS" \
  "$(python_path "$CONFIG_ROOT/skills")" \
  "$(python_path "$manifest_pkg_file")" <<'PY'
import json, os, sys

(manifest_path, version, level, tool, brand_dir, install_time,
 has_plugins, raw_plugins, skills_dir, pkg_map_file) = sys.argv[1:11]

if has_plugins == "1":
    requested_plugins = sorted({p.strip() for p in raw_plugins.split(",") if p.strip()})
else:
    requested_plugins = ["*"]

ordered_skills = []
pkg_by_skill = {}
with open(pkg_map_file, encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if "=" in line:
            sname, pname = line.split("=", 1)
            if sname not in pkg_by_skill:
                ordered_skills.append(sname)
            pkg_by_skill[sname] = pname

installed_skills = []
if os.path.isdir(skills_dir):
    for name in ordered_skills:
        if os.path.isdir(os.path.join(skills_dir, name)):
            installed_skills.append(name)

installed_plugins = sorted({pkg_by_skill[s] for s in installed_skills if pkg_by_skill.get(s)})

payload = {
    "brand": "KPBot",
    "version": version,
    "level": level,
    "tool": tool,
    "requested_plugins": requested_plugins,
    "installed_plugins": installed_plugins,
    "installed_skills": installed_skills,
    "brand_dir": brand_dir,
    "install_time": install_time,
}
with open(manifest_path, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
PY
rm -f "$manifest_pkg_file"

[ -f "$MANIFEST" ] || { health_errors="${health_errors}\n  ${RED}✗${NC} Manifest generation failed"; health_ok=false; }

if [ "$health_ok" = true ] && [ -z "$health_errors" ]; then
  ok "All checks passed"
else
  echo -e "$health_errors"
  [ "$health_ok" = true ] && warn "Some warnings, see above" || err "Some checks failed, see above"
fi

# --- Summary & Quick Start ---
echo ""
echo -e "  ${GREEN}${BOLD}✓ KPBot installed successfully!${NC}"
echo ""
echo -e "  ${BOLD}Quick Start:${NC}"
if [ "$TOOL" = "opencode" ]; then
  echo -e "  ${CYAN}1.${NC} 启动 CLI: ${GREEN}opencode${NC}"
  echo -e "  ${CYAN}2.${NC} 告诉 KPBot: ${GREEN}${BOLD}帮我优化这个函数的性能，目标是 Kunpeng-0xd01 平台${NC}"
else
  echo -e "  ${CYAN}1.${NC} 启动 CLI: ${GREEN}claude${NC}"
  echo -e "  ${CYAN}2.${NC} 告诉 KPBot: ${GREEN}${BOLD}帮我优化这个函数的性能，目标是 Kunpeng-0xd01 平台${NC}"
fi
echo ""
