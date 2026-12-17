"""Observe a single AstrBot conversation runner. Never issue model requests."""

import asyncio
import contextvars
import hashlib
import re
import time
from contextlib import aclosing
from datetime import datetime

from astrbot.api.event import MessageChain


def error_label(exc):
    # Never retain exception messages, prompts, payloads or request headers.
    code = getattr(exc, "status_code", None)
    if isinstance(code, int) and 400 <= code < 600:
        return f"HTTP {code}"
    if isinstance(exc, TimeoutError):
        return "请求超时"
    return {
        "InternalServerError": "服务端错误（5xx）",
        "APITimeoutError": "请求超时",
        "APIConnectionError": "连接失败",
        "RateLimitError": "请求限流",
        "AuthenticationError": "认证失败",
        "EmptyModelOutputError": "模型返回空内容",
    }.get(type(exc).__name__, "模型请求异常")


def provider_id(runner):
    return str(getattr(runner.provider, "provider_config", {}).get("id") or "")


def observe_turn(runner, primary, report):
    """Keep the core's own retry/fallback order. Only wrap this turn's instance."""
    attempt = getattr(runner, "_iter_llm_responses", None)
    chain = getattr(runner, "_iter_llm_responses_with_fallback", None)
    stopped = getattr(runner, "_is_stop_requested", None)
    if not all(callable(fn) for fn in (attempt, chain, stopped)):
        return False
    if getattr(runner, "_model_switch_observed", False):
        return True
    reason = ""
    attempted = False
    recorded = False

    async def observe_attempt(*args, **kwargs):
        nonlocal reason, attempted
        is_primary = provider_id(runner) == primary
        if is_primary:
            attempted = True
        try:
            async with aclosing(attempt(*args, **kwargs)) as stream:
                async for response in stream:
                    if is_primary and not response.is_chunk:
                        reason = "模型返回错误" if response.role == "err" else ""
                    yield response
        except Exception as exc:
            if is_primary:
                reason = error_label(exc)
            raise

    async def observe_chain(*args, **kwargs):
        nonlocal recorded
        async with aclosing(chain(*args, **kwargs)) as stream:
            async for response in stream:
                # Intermediate chunks, tool rounds and empty-output retries
                # are not separate turns. An exhausted chain yields role=err
                # and AstrBot skips on_agent_done in that case.
                if (attempted and not recorded and not response.is_chunk
                        and (response.role == "err" or not getattr(response, "tools_call_name", None))
                        and not stopped()):
                    final = "" if response.role == "err" else provider_id(runner)
                    recorded = True
                    report(primary, final, reason if final != primary else "")
                yield response

    runner._iter_llm_responses = observe_attempt
    runner._iter_llm_responses_with_fallback = observe_chain
    runner._model_switch_observed = True
    return True


class HealthMonitor:
    KEY = "chat_health_v1"
    THRESHOLD = 3
    COOLDOWN = 1800

    def __init__(self, plugin):
        self.plugin = plugin
        self.states = {}
        self.lock = asyncio.Lock()
        self.tasks = set()
        self.closed = False
        self.unavailable = False

    async def load(self):
        try:
            states = await self.plugin.get_kv_data(self.KEY, {})
            if isinstance(states, dict):
                self.states = states
        except Exception:
            self.plugin.logger.warning("未能读取历史模型统计")

    def attach(self, event, run_context):
        if self.closed or not self.plugin.config.get("enabled", True):
            return
        try:
            from astrbot.core.pipeline.process_stage.follow_up import _ACTIVE_AGENT_RUNNERS

            runner = _ACTIVE_AGENT_RUNNERS.get(event.unified_msg_origin)
            if runner is None or runner.run_context is not run_context or run_context.context.event is not event:
                return
            primary = self.plugin._current()
            if not primary or provider_id(runner) != primary:
                return  # Session override or image routing, not a failed primary.
            platform = event.get_platform_id() if event.get_platform_name() == "aiocqhttp" else ""
            if observe_turn(runner, primary, lambda *args: self.submit(platform, *args)):
                return
        except Exception:
            pass
        if not self.unavailable:
            self.plugin.logger.warning("当前 AstrBot 对话接口不支持模型统计，已跳过监测")
            self.unavailable = True

    def submit(self, platform, primary, final, reason):
        if self.closed:
            return
        # Do not inherit the chat event's trace or block replies on database/QQ I/O.
        task = contextvars.Context().run(
            asyncio.create_task, self.record(platform, primary, final, reason)
        )
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def close(self):
        self.closed = True
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)

    def recipient(self, platform):
        if not platform or ":" in platform or not self.plugin.config.get("notify_failures", True):
            return ""
        owners = str(self.plugin.config.get("owner_ids") or "").replace("，", ",")
        ids = owners.split(",") if owners.strip() else self.plugin.context.get_config().get("admins_id", [])
        for value in ids or []:
            if re.fullmatch(r"[1-9][0-9]{4,11}", str(value).strip()):
                return f"{platform}:FriendMessage:{str(value).strip()}"
        return ""

    async def record(self, platform, primary, final, reason):
        async with self.lock:
            try:
                await self._update(platform, primary, final, reason)
                await self.plugin.put_kv_data(self.KEY, self.states)
            except Exception as exc:
                self.plugin.logger.warning("模型统计更新失败 (%s)", type(exc).__name__)

    async def _update(self, platform, primary, final, reason):
        now = time.time()
        state = self.states.setdefault(primary, {
            "success": 0, "failure": 0, "fallback": 0, "streak": 0,
            "since": now, "last_alert": 0, "notified": "",
        })
        state.update(last=now, final=final)
        target = self.recipient(platform)
        # Only the original recipient should receive recovery, even after a
        # settings change. No QQ number or session ID is needed in the store.
        recipient_key = hashlib.sha256(target.encode()).hexdigest() if target else ""
        text = ""
        if final == primary:
            state["success"] += 1
            if target and recipient_key == state["notified"]:
                text = f"✅ 主模型已恢复\n{primary} 连续失败 {state['streak']} 轮后已成功回复。"
            state.update(streak=0, notified="")
        else:
            state["failure"] += 1
            state["fallback"] += int(bool(final))
            state["streak"] += 1
            state["reason"] = reason or "主模型未正常返回"
            if (target and not state["notified"] and state["streak"] >= self.THRESHOLD
                    and now - state["last_alert"] >= self.COOLDOWN):
                state["last_alert"] = now
                result = f"本轮备用接管：{final}" if final else "本轮没有模型成功回复"
                text = (f"⚠️ 主模型连续失败 {state['streak']} 轮\n{primary}\n"
                        f"最近错误：{state['reason']}\n{result}")
        if not text or self.plugin._current() != primary:
            return
        try:
            sent = await asyncio.wait_for(
                self.plugin.context.send_message(target, MessageChain().message(text)), timeout=8
            )
            if sent and final != primary:
                state["notified"] = recipient_key
            if not sent:
                self.plugin.logger.warning("未找到可发送模型提醒的 QQ 适配器")
        except Exception as exc:
            self.plugin.logger.warning("模型私聊提醒发送失败 (%s)", type(exc).__name__)

    def summary(self, primary):
        state = self.states.get(primary)
        if self.unavailable and not state:
            return "当前 AstrBot 对话接口不支持模型统计。"
        if not state:
            return f"{primary} 暂无统计。仅记录启用监测后作为全局主模型参与的对话。"
        since = datetime.fromtimestamp(state["since"]).strftime("%m-%d %H:%M")
        last = datetime.fromtimestamp(state["last"]).strftime("%m-%d %H:%M")
        lines = [
            f"模型统计 · {primary}",
            f"{since} 起，按对话轮次累计",
            f"主模型成功 {state['success']} 轮，失败 {state['failure']} 轮",
            f"备用接管 {state['fallback']} 轮，整轮失败 {state['failure'] - state['fallback']} 轮",
            f"最近回复（{last}）：{state['final'] or '未成功'}",
        ]
        if state["streak"]:
            lines.append(f"连续失败 {state['streak']} 轮，最近错误：{state['reason']}")
        return "\n".join(lines)
