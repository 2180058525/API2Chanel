from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


class IsolatedPhaseOrchestrationTests(unittest.TestCase):
    def test_skill_requires_two_fresh_sequential_agents(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn('fork_turns="none"', skill)
        self.assertIn("spawn_agent", skill)
        self.assertIn("Discovery Agent 执行 Phase 1→2", skill)
        self.assertIn("Model Agent 执行 Phase 3→4", skill)
        self.assertIn("内部子阶段不是新 Agent", skill)
        self.assertIn("status: pass | repair_required | infeasible | blocked", skill)
        self.assertIn("owner_agent: <discovery|model|null>", skill)
        self.assertNotIn("四个隔离 Agent", skill)

    def test_exactly_two_agent_entrypoints(self) -> None:
        entrypoints = ("discovery_agent.md", "model_agent.md")
        for name in entrypoints:
            with self.subTest(name=name):
                guidance = (ROOT / "agents" / name).read_text(encoding="utf-8")
                self.assertIn('fork_turns="none"', guidance)
                self.assertIn("不得启动", guidance)
                self.assertIn("## Agent Result", guidance)
                self.assertIn("不要向 parent 发送周期性进度或 heartbeat", guidance)

        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("agents/discovery_agent.md", skill)
        self.assertIn("agents/model_agent.md", skill)

    def test_parent_uses_low_frequency_terminal_waits(self) -> None:
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("wait_agent(timeout_ms=600000)", skill)
        self.assertIn("禁止固定 30 秒轮询", skill)
        self.assertIn("禁止把 `spawn_agent`、`wait_agent` 包在 `functions.exec`", skill)
        self.assertIn("每个 Agent 的每次 attempt 只调用一次 `spawn_agent`", skill)
        self.assertIn("只有收到 `pass`、`repair_required`、`infeasible` 或 `blocked` 终态", skill)

    def test_phase_guidance_is_internal_to_two_agents(self) -> None:
        phase_files = (
            "api_acquisition_agent.md",
            "resource_graph_agent.md",
            "topology_model_agent.md",
            "credential_agent.md",
        )
        for name in phase_files:
            with self.subTest(name=name):
                guidance = (ROOT / "agents" / name).read_text(encoding="utf-8")
                self.assertTrue("不启动" in guidance or "不得启动" in guidance)
                self.assertIn("子阶段", guidance)
                self.assertIn("不向 parent 返回独立 phase-result", guidance)

    def test_pipeline_preserves_nested_isolation_boundary(self) -> None:
        pipeline = (REPO_ROOT / "api2channel-pipeline" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        model_agent = (
            REPO_ROOT / "api2channel-pipeline" / "agents" / "model-gen-agent.md"
        ).read_text(encoding="utf-8")
        self.assertIn('fork_turns="none"', pipeline)
        self.assertIn('fork_turns="none"', model_agent)
        self.assertIn("两个", pipeline)
        self.assertIn("Discovery", model_agent)
        self.assertIn("Model", model_agent)
        self.assertIn("并先创建 `api_match.json`", model_agent)
        self.assertIn("wait_agent(timeout_ms=600000)", pipeline)
        self.assertIn("不得将它们包在 `functions.exec`", model_agent)
        self.assertIn("禁止30秒固定轮询", model_agent)
        self.assertNotIn("四个独立执行上下文", model_agent)


if __name__ == "__main__":
    unittest.main()
