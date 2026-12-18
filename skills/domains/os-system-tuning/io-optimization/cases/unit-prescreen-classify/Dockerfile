# tier A 纯逻辑用例环境：python3 标准库 + bash + gawk（detect_bottleneck.sh
# 的 awk 使用 gawk 的 match($0, /re/, array) 语法）。
FROM openeuler/openeuler:24.03-lts

RUN dnf install -y \
        --disablerepo='everything' \
        --disablerepo='source' \
        --disablerepo='debuginfo' \
        --disablerepo='update-source' \
        --setopt=install_weak_deps=0 \
        python3 \
        gawk \
    && dnf clean all

# 被测对象：io-optimization（被测 skill，scripts/ + references/）与其父 skill
# kpbot-app-tuner 的 scripts/detect_bottleneck.sh。PR14 后二者是同级目录，镜像内
# 在 /staging 下复刻同样的兄弟关系；cases 不随镜像分发。
COPY workflows/kpbot-app-tuner/scripts/ /staging/kpbot-app-tuner/scripts/
COPY domains/os-system-tuning/io-optimization/ /staging/io-optimization/
RUN rm -rf /staging/io-optimization/cases

# 用例自身：单测 + mock 工具 + 执行器
COPY domains/os-system-tuning/io-optimization/cases/unit-prescreen-classify/tests/ /workspace/tests/
COPY domains/os-system-tuning/io-optimization/cases/unit-prescreen-classify/entrypoint.sh /workspace/entrypoint.sh

RUN mkdir -p /workspace/results \
    && chmod +x /workspace/entrypoint.sh /workspace/tests/mockbin/*

ENTRYPOINT ["/workspace/entrypoint.sh"]
