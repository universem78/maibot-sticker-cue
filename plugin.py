"""此处应有表情包。只参与已有规划和选图请求，不发送消息，不调用模型。"""

from math import ceil
from time import monotonic
from typing import ClassVar, cast

from maibot_sdk import ConfigWidget, ConfigWidgetState, HookHandler, MaiBotPlugin
from maibot_sdk.types import HookOrder

from .compat import FINAL, SEND, STANDALONE, Route, Skip, choose_route, standard_request
from .cues import adapt
from .selection import SelectionWindow, selection_window
from .settings import Settings
from .signals import StickerSignals


def _preview(settings: Settings, route: Route) -> str:
    """让五组虚构的消息走真实判断逻辑。仅在手动点击时运行，不读取会话。"""

    def user(text: str) -> dict:
        return {"item_type": "UserMessageItem", "parts": [{"type": "text", "text": text}]}

    def reply(index: int) -> dict:
        return {
            "item_type": "FunctionCallOutputItem",
            "tool_name": "reply",
            "success": True,
            "call_id": str(index),
            "meta": {"timestamp": "2026-01-01T12:00:00"},
        }

    def check(history: list[dict]) -> str:
        system = {"item_type": "SystemMessageItem", "parts": []}
        last = dict(user(FINAL), meta={"timestamp": "2026-01-01T12:00:01"})
        return "提醒" if adapt([system, *history, last], route, settings) else "跳过"

    history = [reply(i) for i in range(settings.policy.replies - 1)]
    incoming = '<message msg_id="100" time="12:00:00" user="示例">' + "\n"
    joke = user(incoming + "哈哈哈")
    call = {
        "item_type": "FunctionCallItem",
        "tool_call": {
            "func_name": "reply",
            "call_id": "20",
            "args": {"msg_id": "100", "expression_intent": {"tone": "打趣"}},
        },
    }
    own = user('<message msg_id="101" time="12:00:00" user="麦麦" is_self_message="true">' + "\n嘿")
    return (
        f"模拟使用 {route.name}\n"
        f"次数不足时「来个表情包」→ {check([user(incoming + '来个表情包')])}\n"
        f"间隔满足后「哈哈哈」→ {check([*history, reply(20), joke])}\n"
        f"间隔满足后「斗图」→ {check([*history, reply(20), user(incoming + '斗图')])}\n"
        f"短玩笑后 1 秒补图 → {check([*history, joke, call, reply(20), own])}\n"
        f"「哈哈，别发图」→ {check([*history, reply(20), user(incoming + '哈哈，别发图')])}"
    )


class StickerCue(MaiBotPlugin):
    config_model = Settings
    config_widgets: ClassVar[list[ConfigWidget]] = [
        ConfigWidget(id="summary", kind="status", label="当前生效的设置"),
        ConfigWidget(id="preview", kind="action", label="试算规则"),
        ConfigWidget(id="dismiss", kind="action", label="收起试算"),
        ConfigWidget(id="pause", kind="action", label="暂停 30 分钟"),
        ConfigWidget(id="resume", kind="action", label="立即恢复"),
        ConfigWidget(id="example", kind="status", label="模拟结果（不发送消息）"),
    ]

    @classmethod
    def build_config_schema(cls, **kwargs) -> dict:
        # Dashboard 页首已有宿主总开关。避免移动端默认选中一个重复、折叠的标签页。
        schema = super().build_config_schema(**kwargs)
        schema["sections"].pop("plugin", None)
        return schema

    def __init__(self) -> None:
        super().__init__()
        self._pause_until = 0.0
        self._example = ""
        self._selection = SelectionWindow()
        self._stickers = StickerSignals()
        self._last_route: Route | None = None
        self._status = "等待普通聊天，尚未识别工具。"

    async def on_load(self) -> None:
        """无需后台任务。"""

    async def on_unload(self) -> None:
        self._selection.clear()
        self._stickers.clear()

    async def on_config_update(self, scope: str, config_data: dict, version: str) -> None:
        if scope == "self":
            self.set_plugin_config(config_data)
            self._selection.clear()
            self._stickers.clear()
            self._last_route = None
            self._example = ""
            self._status = "新设置已生效，等待下一次普通聊天。"

    async def get_config_widget_state(self) -> dict[str, ConfigWidgetState]:
        settings = cast(Settings, self.config)
        policy = settings.policy
        remaining = max(0, ceil((self._pause_until - monotonic()) / 60))
        active = settings.plugin.enabled
        incoming = settings.incoming
        if not active:
            state = "插件已关闭"
        elif remaining:
            state = f"全部会话已暂停提醒，约 {remaining} 分钟后自动恢复"
        elif not (incoming.jokes or incoming.stickers or incoming.direct or policy.follow_up):
            state = "所有提醒场景均已关闭"
        else:
            state = "已开启"
        follow = f"{policy.follow_up_seconds} 秒内补图" if policy.follow_up else "不补图"
        if self._last_route and self._last_route.name not in STANDALONE:
            follow = "只能随文字配图，不单独补图"
        interval = f"回复 {policy.replies} 次"
        if policy.minutes:
            interval += f" + {policy.minutes} 分钟"
        window = selection_window(settings)
        scope = window.label if window else "完整上下文"
        manual = "固定" if settings.compatibility.selection_history != "跟随策略" else ""
        legacy = "" if settings.compatibility.compact_hints else " · 原版提醒"
        text = (
            f"{state} · {interval} · {follow}\n{self._status}\n试算只用已保存的设置，不会发消息。"
            f"\n{policy.mode} · 原生选图{manual} {scope}{legacy}"
        )
        example = self._example
        stats = self._selection
        if example and stats.count:
            example += (
                f"\n本次加载后精简选图 {stats.count} 次，少带 {stats.removed} 条历史记录、"
                f"{stats.images} 张历史图片。"
            )
        return {
            "summary": ConfigWidgetState(text=text, tone="warning" if remaining or not active else "neutral"),
            "preview": ConfigWidgetState(
                visible=not self._example, disabled=not active or bool(self._example)
            ),
            "dismiss": ConfigWidgetState(visible=bool(self._example), disabled=not self._example),
            "pause": ConfigWidgetState(visible=not remaining, disabled=not active or bool(remaining)),
            "resume": ConfigWidgetState(visible=bool(remaining), disabled=not active or not remaining),
            "example": ConfigWidgetState(visible=bool(example), text=example),
        }

    async def on_config_widget_action(self, action_id: str) -> None:
        settings = cast(Settings, self.config)
        if action_id == "preview":
            fallback = {
                "仅用 select_emoji": "select_emoji",
                "仅用 select_emoji_with_text": "select_emoji_with_text",
            }
            route = self._last_route or Route(fallback.get(settings.compatibility.tool, SEND))
            self._example = _preview(settings, route)
        elif action_id == "dismiss":
            self._example = ""
        elif action_id == "pause":
            self._selection.clear()
            self._stickers.clear()
            self._pause_until = monotonic() + 30 * 60
        elif action_id == "resume":
            self._pause_until = 0.0
        else:
            raise ValueError("未知的配置操作")

    @HookHandler(
        "maisaka.planner.before_request",
        order=HookOrder.LATE,
        description="等其他插件筛选工具后，在合适的普通聊天中建议配一张表情包",
    )
    async def suggest_sticker(self, **kwargs) -> dict:
        try:
            settings = cast(Settings, self.config)
            now = monotonic()
            if not settings.plugin.enabled or now < self._pause_until:
                return {}
            version = kwargs.get("item_schema_version", 1)
            if type(version) is not int or version != 1:
                return {}
            items = kwargs["items"]
            limit = selection_window(settings)
            if not standard_request(items):
                if limit and kwargs.get("item_schema_version") == 1 and kwargs.get("tool_definitions") == []:
                    platform = kwargs.get("platform", "")
                    if (
                        settings.compatibility.qq_only
                        and platform
                        and platform.strip().lower() not in ("qq", "qq_official")
                    ):
                        return {}
                    reduced = self._selection.select(kwargs, limit, now)
                    if reduced:
                        return {"modified_kwargs": {**kwargs, "items": reduced}}
                return {}
            # 子任务可能复用普通聊天的末尾文案，显式任务类型优先。
            if kwargs.get("request_kind", "planner") != "planner":
                return {}
            route = choose_route(
                items, kwargs["tool_definitions"], settings.compatibility, kwargs.get("platform", "")
            )
            incoming = settings.incoming
            if limit:
                native = (
                    isinstance(route, Route)
                    and route.name == SEND
                    and route.argument == "msg_id"
                    and kwargs.get("item_schema_version") == 1
                    and any((incoming.jokes, incoming.direct, incoming.stickers, settings.policy.follow_up))
                )
                self._selection.start(kwargs, native, now)
            if isinstance(route, Skip):
                self._last_route = None
                self._status = route.value
                return {}
            self._last_route = route
            updated = adapt(
                items,
                route,
                settings,
                sticker_signal=lambda mid: self._stickers.matches(kwargs.get("session_id"), mid, now),
            )
            outcome = "已建议配图" if updated else "本轮未提醒"
            self._status = f"最近一次普通聊天识别到 {route.name}，{outcome}。"
            if updated:
                return {"modified_kwargs": {**kwargs, "items": updated}}
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, RuntimeError, OverflowError):
            # 协议不明时交还原请求。状态中不显示原始异常、聊天内容、用户或会话编号。
            self._status = "本轮消息格式或时间信息不完整，已跳过。"
        return {}

    @HookHandler(
        "maisaka.planner.after_response",
        order=HookOrder.LATE,
        description="确认原生发图实际指向的消息，只用于下一次选图的上下文精简",
    )
    async def observe_choice(self, **kwargs) -> dict:
        try:
            settings = cast(Settings, self.config)
            now = monotonic()
            version = kwargs.get("item_schema_version")
            if (
                settings.plugin.enabled
                and now >= self._pause_until
                and selection_window(settings)
                and type(version) is int
                and version == 1
            ):
                self._selection.confirm(kwargs, now)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError, OverflowError):
            # 没有可靠的目标就不精简。始终交还原始模型输出。
            pass
        return {}

    @HookHandler(
        "chat.receive.after_process",
        order=HookOrder.LATE,
        description="只核对入站组件类型，短暂关联同会话的表情包，不改变消息",
    )
    async def observe_sticker(self, message: dict | None = None, **kwargs) -> dict:
        try:
            settings = cast(Settings, self.config)
            now = monotonic()
            if (
                settings.plugin.enabled
                and now >= self._pause_until
                and settings.incoming.stickers
                and isinstance(message, dict)
            ):
                self._stickers.observe(message, now, qq_only=settings.compatibility.qq_only)
        except (AttributeError, KeyError, ValueError, TypeError, OverflowError):
            pass
        return {}


def create_plugin() -> StickerCue:
    return StickerCue()
