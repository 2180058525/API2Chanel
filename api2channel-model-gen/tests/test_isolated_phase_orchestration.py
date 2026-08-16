from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class IsolatedPhaseOrchestrationTests(unittest.TestCase):
    def test_skill_requires_fresh_sequential_phase_agents(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('fork_turns="none"', skill)
        self.assertIn("spawn_agent", skill)
        self.assertIn("同一时刻只运行一个 Phase Agent", skill)
        self.assertIn("status: pass | repair_required | infeasible | blocked", skill)
        self.assertIn("owner_phase: <1|2|3|null>", skill)
        self.assertNotIn("## 共享上下文执行语义", skill)

    def test_each_phase_guidance_declares_isolated_context(self) -> None:
        phase_files = (
            "api_acquisition_agent.md",
            "resource_graph_agent.md",
            "topology_model_agent.md",
            "credential_agent.md",
        )
        for name in phase_files:
            with self.subTest(name=name):
                guidance = (ROOT / "agents" / name).read_text(encoding="utf-8")
                self.assertIn('fork_turns="none"', guidance)
                self.assertTrue("不启动" in guidance or "不得启动" in guidance)
                self.assertIn("phase-result contract", guidance)

    def test_pipeline_preserves_nested_isolation_boundary(self) -> None:
        pipeline = (REPO_ROOT / "api2channel-pipeline" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        model_agent = (
            REPO_ROOT / "api2channel-pipeline" / "agents" / "model-gen-agent.md"
        ).read_text(encoding="utf-8")
        self.assertIn('fork_turns="none"', pipeline)
        self.assertIn('fork_turns="none"', model_agent)
        self.assertIn("并先创建 `api_match.json`", model_agent)
        self.assertNotIn("不启动四个内部 child agent", pipeline)


if __name__ == "__main__":
    unittest.main()
