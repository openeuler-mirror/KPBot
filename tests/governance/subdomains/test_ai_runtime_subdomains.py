"""skills/domains/ai-runtime/ ships as eight subdomain plugins + bundle kpbot-ai-runtime."""

from __future__ import annotations

import unittest

from tests.governance.subdomains._base import SubdomainSplitMixin, catalog_select


class AiRuntimeSubdomainSplit(SubdomainSplitMixin, unittest.TestCase):
    DOMAIN = "ai-runtime"
    BUNDLE = "kpbot-ai-runtime"
    EXPECTED_SUBDOMAINS = {
        "vllm-serving": "kpbot-ai-vllm-serving",
        "vllm-tpsplit": "kpbot-ai-vllm-tpsplit",
        "ascend-pd-serving": "kpbot-ai-ascend-pd",
        "kv-cache-transport": "kpbot-ai-kv-cache",
        "ascend-training": "kpbot-ai-ascend-training",
        "pytorch-ort-cpu": "kpbot-ai-pytorch-ort",
        "tensorflow": "kpbot-ai-tensorflow",
        "ray-data": "kpbot-ai-ray-data",
    }
    EXPECTED_PACKAGE_COUNTS = {
        "kpbot-ai-vllm-serving": 39,    # 19 public + 20 internal children (+ ascend-vllm-src in kpbot-prof-ascend-core)
        "kpbot-ai-vllm-tpsplit": 7,
        "kpbot-ai-ascend-pd": 13,
        "kpbot-ai-kv-cache": 9,
        "kpbot-ai-ascend-training": 7,  # + accelerator-optimization in app-tuner
        "kpbot-ai-pytorch-ort": 11,
        "kpbot-ai-tensorflow": 8,
        "kpbot-ai-ray-data": 6,
    }
    BUNDLE_FULL_TOOLS = ("claude",)

    def test_internal_parent_ownership(self) -> None:
        self.assertEqual(self.skills_by_id["ascend-vllm-src"]["subdomain"], "vllm-serving")
        self.assertEqual(self.skills_by_id["ascend-vllm-src"]["package"], "kpbot-prof-ascend-core")
        self.assertEqual(self.skills_by_id["accelerator-optimization"]["subdomain"], "ascend-training")
        self.assertEqual(self.skills_by_id["accelerator-optimization"]["package"], "app-tuner")
        for sid in ("summarize-capture-findings", "summarize-fastokens-migration"):
            self.assertEqual(self.skills_by_id[sid]["domain"], "ai-runtime")
            self.assertEqual(self.skills_by_id[sid]["subdomain"], "vllm-serving")
            self.assertEqual(self.skills_by_id[sid]["package"], "kpbot-ai-vllm-serving")

    def test_tensorflow_codex_and_dsh_exclusions(self) -> None:
        # Codex and DSH exclude the 7 Claude-pipeline tf-* skills on kpbot-ai-tensorflow, keeping only tf-inference-opt
        for tool in ("codex", "dsh"):
            tf_ids = [row[0] for row in catalog_select.load(tool, plugins=["kpbot-ai-tensorflow"])]
            self.assertEqual(tf_ids, ["tf-inference-opt"], tool)


if __name__ == "__main__":
    unittest.main()
