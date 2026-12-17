"""Offline tests using AstrBot's fallback loop with fake model and QQ transports."""

import asyncio
import copy
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from astrbot_plugin_model_switch.main import ModelSwitchPlugin
from astrbot.core.agent.runners.tool_loop_agent_runner import LLMResponse, ToolLoopAgentRunner
from astrbot.core.exceptions import EmptyModelOutputError
from astrbot.core.pipeline.process_stage.follow_up import _ACTIVE_AGENT_RUNNERS


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sent = []
        self.store = {}
        self.platform = "aiocqhttp"
        self.event = NS(
            unified_msg_origin="test:GroupMessage:99999",
            get_platform_name=lambda: self.platform,
            get_platform_id=lambda: "test",
            get_sender_id=lambda: "12345",
            plain_result=lambda text: text,
        )
        self.context = NS(get_config=lambda: {"admins_id": ["12345", "67890"]},
                          send_message=AsyncMock(side_effect=self.send))
        self.make_plugin()

    def make_plugin(self):
        self.plugin = ModelSwitchPlugin(self.context)
        self.plugin._current = lambda: "primary"
        self.plugin._catalog = lambda: [{"id": "primary"}, {"id": "other"}]
        self.plugin.put_kv_data = AsyncMock(side_effect=lambda k, v: self.store.update({k: copy.deepcopy(v)}))
        self.plugin.get_kv_data = AsyncMock(side_effect=self.store.get)
        self.health = self.plugin._health

    def send(self, session, chain):
        self.sent.append((session, chain.chain[0].text))
        return True

    async def turn(self, outcomes, primary="primary", fallback=True):
        runner = object.__new__(ToolLoopAgentRunner)
        runner.provider = NS(provider_config={"id": primary})
        runner.fallback_providers = [NS(provider_config={"id": "backup"})] if fallback else []
        runner.run_context = NS(context=NS(event=self.event), messages=["sample"])
        runner._is_stop_requested = lambda: False
        runner.EMPTY_OUTPUT_RETRY_WAIT_MIN_S = runner.EMPTY_OUTPUT_RETRY_WAIT_MAX_S = 0
        steps = iter(outcomes)

        async def attempt(**kwargs):
            result = next(steps)
            if result == "empty":
                raise EmptyModelOutputError("empty")
            if result == "cancel":
                raise asyncio.CancelledError()
            if result == "exception":
                error = RuntimeError("sensitive data")
                error.status_code = 503
                raise error
            if result == "stream":
                yield LLMResponse(role="assistant", is_chunk=True, completion_text="chunk")
            yield LLMResponse(role="err" if result == "err" else "assistant",
                              tools_call_name=["sample"] if result == "tool" else [])

        runner._iter_llm_responses = attempt
        with patch.dict(_ACTIVE_AGENT_RUNNERS, {self.event.unified_msg_origin: runner}):
            await self.plugin.observe_chat(self.event, runner.run_context)
            while True:
                responses = [item async for item in runner._iter_llm_responses_with_fallback()]
                if not responses[-1].tools_call_name:
                    break
        if self.health.tasks:
            await asyncio.gather(*self.health.tasks)
        return responses[-1]

    async def test_long_incident_restored_and_recovered_once(self):
        for i in range(11):
            result = await self.turn(["exception", "tool", "stream"])
            self.assertEqual(result.role, "assistant")
            self.assertEqual(len(self.sent), int(i >= 2))
            if i == 4:
                await self.plugin.terminate()
                self.make_plugin()
                await self.health.load()
        self.assertEqual(self.sent[0][0], "test:FriendMessage:12345")
        self.assertIn("503", self.sent[0][1])
        self.assertIn("backup", self.sent[0][1])
        self.assertNotIn("sensitive", json.dumps(self.store))
        self.assertEqual(self.health.states["primary"]["fallback"], 11)
        await self.turn(["stream"])
        await self.turn(["ok"])
        self.assertEqual(len(self.sent), 2)
        self.assertIn("恢复", self.sent[-1][1])
        for _ in range(3):
            await self.turn(["err", "ok"])
        self.assertEqual(len(self.sent), 2)
        self.health.states["primary"]["last_alert"] -= 1801
        await self.turn(["err", "ok"])
        self.assertEqual(len(self.sent), 3)

    async def test_error_without_takeover(self):
        for _ in range(3):
            result = await self.turn(["err", "exception"])
            self.assertEqual(result.role, "err")
        self.assertEqual(len(self.sent), 1)
        self.assertIn("没有模型", self.sent[0][1])
        self.assertEqual(self.health.states["primary"]["fallback"], 0)
        self.assertIn("整轮失败 3", self.health.summary("primary"))

    async def test_retries_and_cancellation(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.turn(["cancel"])
        self.assertFalse(self.health.states)
        await self.turn(["empty", "empty", "ok"])
        await self.turn(["empty", "empty", "empty", "stream"])
        self.assertEqual(self.health.states["primary"]["failure"], 1)
        self.assertEqual(self.health.states["primary"]["success"], 1)
        self.assertEqual(self.health.states["primary"]["fallback"], 1)
        self.assertFalse(self.sent)

    async def test_only_consecutive_and_opt_out(self):
        await self.turn(["exception"], fallback=False)
        await self.turn(["ok"])
        for _ in range(2):
            await self.turn(["err", "ok"])
        self.assertEqual(self.health.states["primary"]["streak"], 2)
        self.plugin.config["notify_failures"] = False
        await self.turn(["err", "ok"])
        await self.turn(["ok"])
        self.assertFalse(self.sent)
        self.assertEqual(self.health.states["primary"]["failure"], 4)

    async def test_skip_overrides_and_no_public_messages(self):
        await self.turn(["ok"], primary="other")
        self.assertFalse(self.health.states)
        self.platform = "webchat"
        for _ in range(3):
            await self.turn(["err", "stream"])
        self.assertFalse(self.sent)
        self.event.message_str = "/切换主模型 统计 1"
        replies = [x async for x in self.plugin.cmd_model_switch(self.event)]
        self.assertIn("备用接管 3", replies[0])
        self.event.get_sender_id = lambda: "55555"
        self.event.is_admin = lambda: False
        self.assertEqual([x async for x in self.plugin.cmd_model_switch(self.event)], ["仅主人可用。"])

    async def test_concurrent_turns_and_delivery_failure(self):
        self.context.send_message.side_effect = TimeoutError()
        await asyncio.gather(*(self.health.record("test", "primary", "backup", "err") for _ in range(10)))
        self.assertEqual(self.context.send_message.await_count, 1)
        self.assertEqual(self.health.states["primary"]["streak"], 10)
        await self.turn(["ok"])
        self.assertEqual(self.context.send_message.await_count, 1)

    async def test_owner_change_does_not_leak_recovery(self):
        self.plugin.config["owner_ids"] = "55555，66666"
        for _ in range(3):
            await self.turn(["exception", "ok"])
        self.assertEqual(self.sent[0][0], "test:FriendMessage:55555")
        self.assertNotIn("FriendMessage", json.dumps(self.store))
        self.plugin.config["owner_ids"] = "66666"
        await self.turn(["ok"])
        self.assertEqual(len(self.sent), 1)

    async def test_disabled_monitor_and_separate_providers(self):
        self.plugin.config["enabled"] = False
        await self.turn(["ok"])
        self.assertFalse(self.health.states)
        self.plugin.config["enabled"] = True
        for _ in range(2):
            await self.turn(["err", "ok"])
        self.plugin._current = lambda: "other"
        await self.turn(["err", "ok"], primary="other")
        self.assertFalse(self.sent)
        self.assertEqual(self.health.states["other"]["streak"], 1)
        self.assertEqual(self.health.states["primary"]["streak"], 2)
