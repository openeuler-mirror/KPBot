#!/bin/bash
# ============================================================================
# File:    modules/pkg_info.sh
# Desc:    软件包/依赖库版本采集模块
# ============================================================================

collect_pkg() {
    section "软件包信息"

    # --- 系统 RPM 包 ---
    if check_cmd rpm; then
        run_pipe "已安装 RPM 包数量" "rpm -qa | wc -l"
        run_pipe "已安装 RPM 包列表" \
            "rpm -qa --queryformat '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort"
    elif check_cmd dpkg; then
        run_pipe "已安装 DEB 包数量" "dpkg -l | tail -n +6 | wc -l"
        run_pipe "已安装 DEB 包列表" \
            "dpkg -l | tail -n +6 | awk '{print \$2, \$3}' | sort"
    else
        log_warn "rpm 和 dpkg 均未安装，跳过系统软件包列表"
    fi

    # --- 关键库版本 ---
    section "关键库版本"

    local key_libs=(
        glibc
        libstdc++
        openssl
        zlib
        libaio
        numactl
        libibverbs
        librdmacm
        rdma-core
        smartmontools
        sysstat
        dmidecode
        ethtool
        lshw
        hwinfo
        boost
        protobuf
        grpc
        libevent
        libhiredis
        libcurl
        libxml2
        sqlite
        postgresql-libs
        unixODBC
    )

    if check_cmd ldconfig; then
        run_pipe_silent "关键库 ldconfig -p" \
            "ldconfig -p 2>/dev/null | grep -E 'lib(ssl|crypto|stdc\\+\\+|aio|numa|ibverbs|rdmacm|z)\\.so' | sort -u || echo 'ldconfig 无匹配'"
    else
        log_warn "ldconfig 未安装，跳过动态库缓存版本"
    fi

    if check_cmd rpm; then
        for lib in "${key_libs[@]}"; do
            run_pipe_silent "关键库版本 (${lib})" \
                "rpm -qa --queryformat '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\n' 2>/dev/null | grep -i '^${lib}' || echo '${lib}: 未安装'"
        done
    elif check_cmd dpkg; then
        for lib in "${key_libs[@]}"; do
            run_pipe_silent "关键库版本 (${lib})" \
                "dpkg -l 2>/dev/null | grep -iE \"^ii  ${lib}\" | awk '{print \$2, \$3}' || echo '${lib}: 未安装'"
        done
    fi

    # --- 编译器/工具链版本 ---
    section "编译器/工具链版本"

    if check_cmd gcc; then
        run_cmd "gcc 版本" gcc --version
    else
        log_debug "gcc 未安装"
    fi
    if check_cmd g++; then
        run_cmd "g++ 版本" g++ --version
    else
        log_debug "g++ 未安装"
    fi
    if check_cmd clang; then
        run_cmd "clang 版本" clang --version
    else
        log_debug "clang 未安装"
    fi
    if check_cmd make; then
        run_cmd "make 版本" make --version
    else
        log_debug "make 未安装"
    fi
    if check_cmd cmake; then
        run_cmd "cmake 版本" cmake --version
    else
        log_debug "cmake 未安装"
    fi
    if check_cmd ld; then
        run_cmd "ld (binutils) 版本" ld --version
    else
        log_debug "ld 未安装"
    fi
    if check_cmd go; then
        run_cmd "go 版本" go version
    else
        log_debug "go 未安装"
    fi
    if check_cmd rustc; then
        run_cmd "rustc 版本" rustc --version
    else
        log_debug "rustc 未安装"
    fi

    # --- Python 环境 ---
    section "Python 环境"

    if check_cmd python3; then
        run_cmd "Python3 版本" python3 --version
        run_pipe "Python3 路径" "which python3"
        run_cmd "pip3 已安装包列表" pip3 list 2>/dev/null || true
        run_pipe "pip3 已安装包 (带版本)" \
            "pip3 list --format=freeze 2>/dev/null | sort || echo 'pip3 list 不可用'"
    else
        log_warn "python3 未安装，跳过 Python 环境"
    fi

    if check_cmd python; then
        run_cmd "Python2 版本" python --version 2>&1 || true
        run_cmd "pip2 已安装包列表" pip list 2>/dev/null || true
    else
        log_debug "python2 未安装，跳过"
    fi

    if check_cmd conda; then
        run_cmd "Conda 版本" conda --version 2>/dev/null || true
        run_cmd "Conda 环境列表" conda env list 2>/dev/null || true
        run_cmd "Conda 已安装包列表" conda list 2>/dev/null || true
    else
        log_debug "conda 未安装，跳过"
    fi

    if check_cmd pipenv; then
        run_cmd "pipenv 版本" pipenv --version 2>/dev/null || true
    fi

    # --- AI/深度学习框架 ---
    section "AI/深度学习框架"

    if check_cmd python3; then
        for pkg in torch tensorflow keras mindspore pandas numpy scipy scikit-learn \
                   onnx onnxruntime transformers accelerate datasets torch_npu vllm; do
            run_pipe_silent "Python 包版本 (${pkg})" \
                "python3 -c 'import ${pkg}; print(\"${pkg}:\", ${pkg}.__version__)' 2>/dev/null || echo '${pkg}: 未安装'"
        done

        # CANN/Ascend 相关
        run_pipe_silent "CANN 安装信息 (ascend_toolkit_install.info)" \
            "cat /usr/local/Ascend/ascend-toolkit/latest/aarch64-linux/ascend_toolkit_install.info 2>/dev/null || echo '未找到 ascend_toolkit_install.info'"
        run_pipe_silent "CANN OPP 版本信息 (cann*/opp/version.info)" \
            "cat /usr/local/Ascend/cann*/opp/version.info 2>/dev/null || echo '未找到 CANN opp/version.info'"
        # 只采集安装路径/版本类白名单字段，并过滤凭据值后落盘。
        run_pipe_silent "Ascend 环境变量 (白名单)" \
            "env | grep -E '^(ASCEND_HOME_PATH|ASCEND_OPP_PATH|ASCEND_TOOLKIT_HOME|ASCEND_AICPU_PATH|ASCEND_CUSTOM_OPP_PATH|ASCEND_RT_VISIBLE_DEVICES|ASCEND_VISIBLE_DEVICES|CANN_VERSION|NNRT_|KERNELS_)' | sed -E 's/^([^=]*(TOKEN|KEY|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)[^=]*)=.*/\\1=***/I' | sort || echo '无 ASCEND 相关环境变量'"
    fi

    # --- Docker/容器 ---
    section "Docker/容器"

    if check_cmd docker; then
        run_cmd "Docker 版本" docker --version
        run_cmd "Docker 镜像列表" docker images 2>/dev/null || true
        run_cmd "Docker 容器列表" docker ps -a 2>/dev/null || true
        run_pipe "Docker info" \
            "docker info 2>/dev/null | head -50 || echo 'docker info 不可用'"
    else
        log_debug "docker 未安装，跳过"
    fi

    if check_cmd podman; then
        run_cmd "Podman 版本" podman --version
        run_cmd "Podman 镜像列表" podman images 2>/dev/null || true
    else
        log_debug "podman 未安装，跳过"
    fi
}
