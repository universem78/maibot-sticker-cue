"""此处应有表情包。只参与已有规划和选图请求，不发送消息，不调用模型。"""

from math import ceil
from time import monotonic
from typing import ClassVar, cast

from maibot_sdk import ConfigWidget, ConfigWidgetState, HookHandler, MaiBotPlugin
from maibot_sdk.types import HookOrder

from .compat import FINAL, SEND, STANDALONE, Route, Skip, choose_route, planner_language
from .cues import apply_hint, decide
from .selection import SelectionWindow, selection_window
from .settings import Settings
from .signals import StickerSignals


def _preview(settings: Settings, route: Route) -> str:
    """让九组虚构的消息走真实判断逻辑。仅在手动点击时运行，不读取会话。"""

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

    def check(history: list[dict], reason: str = "") -> str:
        system = {"item_type": "SystemMessageItem", "parts": []}
        last = dict(user(FINAL), meta={"timestamp": "2026-01-01T12:00:01"})
        result = decide([system, *history, last], route, settings)
        if result.scene:
            return "提醒 · " + result.reason
        detail = reason if reason and result.reason == "未匹配或已排除" else result.reason
        return "跳过 · " + detail

    config = settings.incoming
    choices = {
        "English": ("Send me a sticker.", "LOL", "sticker battle", "playful"),
        "繁體中文": ("來張貼圖吧", "笑噴", "鬥圖", "調侃"),
        "日本語": ("スタンプ送って", "笑った", "スタンプ合戦", "冗談"),
        "한국어": ("이모티콘 보내줘", "ㅋㅋㅋ", "이모티콘 대결", "장난"),
        "简体中文": ("来张梗图", "哈哈哈", "斗图", "打趣"),
    }
    active = config.active_languages
    language = next((key for key in choices if key in active), "English")
    sample, joke_text, game, tone = choices[language]
    chinese = not active or "简体中文" in active
    if chinese:
        _, joke_text, game, tone = choices["简体中文"]
    sample_reason = "未开启此语言" if not active else ""
    history = [reply(i) for i in range(settings.policy.replies - 1)]
    incoming = '<message msg_id="100" time="12:00:00" user="示例">' + "\n"
    joke = user(incoming + joke_text)
    call = {
        "item_type": "FunctionCallItem",
        "tool_call": {
            "func_name": "reply",
            "call_id": "20",
            "args": {"msg_id": "100", "expression_intent": {"tone": tone}},
        },
    }
    own = user('<message msg_id="101" time="12:00:00" user="麦麦" is_self_message="true">' + "\n嘿")
    ready = [*history, reply(20)]
    # 原有规则不重复演示未启用的英语。单选其他语言时，也用该语言检查时间间隔。
    recent = dict(reply(21), tool_name=SEND)
    time_check = (f"刚发过图「{joke_text}」", [recent, *ready, joke], "")
    scenarios = (
        ("次数不足时「来个表情包」", [user(incoming + "来个表情包")], "") if chinese else time_check,
        (f"间隔满足后「{joke_text}」", [*ready, joke], ""),
        (f"间隔满足后「{game}」", [*ready, user(incoming + game)], ""),
        ("短玩笑后 1 秒补图 ", [*history, joke, call, reply(20), own], ""),
        ("「哈哈，别发图」", [*ready, user(incoming + "哈哈，别发图")], "拒绝发图"),
        (f"间隔满足后「{sample}」", [*ready, user(incoming + sample)], sample_reason),
        (f"次数不足时「{sample}」", [user(incoming + sample)], "") if active else time_check,
        ("「来个表情包，never mind」", [*ready, user(incoming + "来个表情包，never mind")], "已撤回请求"),
        ("表情包附「no stickers」", [*ready, user(incoming + "[emoji] no stickers")], "拒绝发图"),
    )
    return "\n".join(
        [f"模拟使用 {route.name}", *(f"{label}→ {check(seq, why)}" for label, seq, why in scenarios)]
    )


def _scope(settings: Settings) -> str:
    incoming = settings.incoming
    label = incoming.language_scope
    if label == "自选语言":
        label += f" {len(incoming.languages)} 种"
    if incoming.active_languages and incoming.direct:
        bypass = incoming.bypass_interval and incoming.bypass_new_direct
        label += " · 新增明确索图可跳过间隔" if bypass else " · 新增索图按间隔"
    if incoming.extra_jokes:
        label += f" · 自定义短句 {len(incoming.extra_jokes)} 条" + ("" if incoming.jokes else "（已停用）")
    return label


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
            f"\n{policy.mode} · 原生选图{manual} {scope}{legacy}\n识别范围 · {_scope(settings)}"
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
                visible=not self._example, disabled=not active or bool(remaining) or bool(self._example)
            ),
            "dismiss": ConfigWidgetState(visible=bool(self._example), disabled=not self._example),
            "pause": ConfigWidgetState(visible=not remaining, disabled=not active or bool(remaining)),
            "resume": ConfigWidgetState(visible=bool(remaining), disabled=not active or not remaining),
            "example": ConfigWidgetState(visible=bool(example), text=example),
        }

    async def on_config_widget_action(self, action_id: str) -> None:
        settings = cast(Settings, self.config)
        if action_id == "preview":
            if not settings.plugin.enabled or monotonic() < self._pause_until:
                self._example = ""
                return
            fallback = {
                "仅用 select_emoji": "select_emoji",
                "仅用 select_emoji_with_text": "select_emoji_with_text",
            }
            route = self._last_route or Route(fallback.get(settings.compatibility.tool, SEND))
            self._example = _preview(settings, route)
        elif action_id == "dismiss":
            self._example = ""
        elif action_id == "pause":
            self._example = ""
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
            locale = planner_language(items, extended=settings.incoming.language_scope != "原有规则")
            if locale is None:
                if limit and kwargs.get("item_schema_version") == 1 and kwargs.get("tool_definitions") == []:
                    platform = kwargs.get("platform", "")
                    if (
                        settings.compatibility.qq_only
                        and platform
                        and platform.strip().lower() not in ("qq", "qq_official")
                    ):
                        return {}
                    reduced = self._selection.select(kwargs, limit, now, settings.incoming.active_languages)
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
                    locale == "zh-CN"
                    and isinstance(route, Route)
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
            decision = decide(
                items,
                route,
                settings,
                sticker_signal=lambda mid: self._stickers.matches(kwargs.get("session_id"), mid, now),
            )
            updated = apply_hint(items, route, settings, decision, locale=locale)
            # 仅保留本轮的静态状态和数字，不复制消息、身份、语气或命中的排除词。
            if updated and decision.scene:
                outcome = f"已建议配图（{decision.scene.value}）"
            else:
                outcome = f"本轮未提醒（{decision.reason}）"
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
