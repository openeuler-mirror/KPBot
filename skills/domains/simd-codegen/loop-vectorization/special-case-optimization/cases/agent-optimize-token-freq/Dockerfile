FROM openeuler/openeuler:24.03-lts

WORKDIR /workspace

# Rust 工具链（同 case 1 策略）
RUN dnf install -y \
        --disablerepo='everything' \
        --disablerepo='source' \
        --disablerepo='debuginfo' \
        --disablerepo='update-source' \
        --setopt=install_weak_deps=0 \
        rustc cargo gcc binutils findutils coreutils glibc-headers shadow \
    && dnf clean all \
    && rustc --version && cargo --version

COPY domains/simd-codegen/loop-vectorization/special-case-optimization/ /staging/skill/
# the opencode overlay directory no longer exists (whole-file overlays were removed); the main source is what the installer renders from
COPY domains/simd-codegen/loop-vectorization/special-case-optimization/SKILL.md /staging/skill/SKILL.md
RUN rm -rf /staging/skill/cases

COPY domains/simd-codegen/loop-vectorization/special-case-optimization/cases/agent-optimize-token-freq/src/ /workspace/src/
COPY domains/simd-codegen/loop-vectorization/special-case-optimization/cases/agent-optimize-token-freq/bench/ /workspace/bench/
COPY domains/simd-codegen/loop-vectorization/special-case-optimization/cases/agent-optimize-token-freq/prompts/ /workspace/prompts/
COPY domains/simd-codegen/loop-vectorization/special-case-optimization/cases/agent-optimize-token-freq/verify.sh /workspace/verify.sh
COPY domains/simd-codegen/loop-vectorization/special-case-optimization/cases/agent-optimize-token-freq/entrypoint.sh /workspace/entrypoint.sh

# 非特权用户运行（useradd + 目录归属 + 可执行位一步完成）
# 构建期生成 pristine 源 sha256 清单（镜像层不可变）+ 防篡改 chmod（444/555 对 owner 也禁写）
RUN useradd -m optimizer \
    && mkdir -p /workspace/opt /workspace/results \
    && chown -R optimizer:optimizer /workspace \
    && chmod +x /workspace/verify.sh /workspace/entrypoint.sh \
    && sha256sum bench/main.rs src/kernel.rs verify.sh entrypoint.sh > /workspace/.pristine.sha256 \
    && chmod 444 bench/main.rs src/kernel.rs /workspace/.pristine.sha256 \
    && chmod 555 verify.sh entrypoint.sh

USER optimizer

ENTRYPOINT ["/workspace/entrypoint.sh"]
