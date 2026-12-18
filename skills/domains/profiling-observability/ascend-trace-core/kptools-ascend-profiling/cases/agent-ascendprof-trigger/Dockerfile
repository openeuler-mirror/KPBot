FROM openeuler/openeuler:24.03-lts

WORKDIR /workspace

RUN dnf install -y --disablerepo='everything' --disablerepo='source'         --disablerepo='debuginfo' --disablerepo='update-source'         --setopt=install_weak_deps=0 \
        bash coreutils python3 findutils \
    && dnf clean all

COPY domains/profiling-observability/ascend-trace-core/kptools-ascend-profiling/ /staging/skill/
RUN rm -rf /staging/skill/cases

COPY domains/profiling-observability/ascend-trace-core/kptools-ascend-profiling/cases/agent-ascendprof-trigger/prompts/ /workspace/prompts/
COPY domains/profiling-observability/ascend-trace-core/kptools-ascend-profiling/cases/agent-ascendprof-trigger/entrypoint.sh /workspace/entrypoint.sh
RUN mkdir -p /workspace/results && chmod +x /workspace/entrypoint.sh

ENTRYPOINT ["/workspace/entrypoint.sh"]
