"""WebUI 表单和 TOML 使用同一份配置模型。"""

from typing import Literal, get_args

from maibot_sdk import Field, PluginConfigBase
from pydantic import ConfigDict, field_validator, model_validator

from .text_views import literal, valid_phrase

Language = Literal["简体中文", "繁體中文", "English", "日本語", "한국어"]
LANGUAGES = get_args(Language)


def option(default, label: str, hint: str, *, widget: str = "", placeholder: str = "", **constraints):
    """Dashboard 1.9 在表单展示 hint，原始配置和其他客户端使用 description。"""
    ui = {"label": label, "hint": hint}
    if widget:
        ui["x-widget"] = widget
    if widget == "slider":
        ui["step"] = 1
    if widget == "list":
        ui["max_items"] = constraints["max_length"]
        ui["placeholder"] = placeholder or "例如「开会」"
    return Field(default, description=hint, json_schema_extra=ui, **constraints)


class Switch(PluginConfigBase):
    """关闭后停止本插件的提醒。麦麦和其他插件仍可自行发表情。"""

    __ui_label__ = "插件开关"
    __ui_order__ = 0

    enabled: bool = option(True, "启用此处应有表情包", "临时休息可用上方的暂停按钮。关闭此开关会卸载插件。")
    config_version: str = Field("1.4.0", json_schema_extra={"hidden": True})


class Policy(PluginConfigBase):
    """次数和时间要同时满足。调高任一项可减少提醒。只影响本插件，不限制麦麦自行发图。"""

    __ui_label__ = "频率与补图"
    __ui_order__ = 1

    mode: Literal["省 Token", "均衡", "准确优先"] = option(
        "均衡",
        "配图策略",
        "省 Token 看最近 4 条，均衡看 6–12 条，准确优先看 12–20 条。均保留目标和可见引用，不增加模型调用。可在「平台与工具」手动固定选图范围。",
        widget="select",
    )
    replies: int = option(
        3,
        "最少文字回复次数",
        "从上次尝试发表情后算起，刚发的也算。看不到上次尝试时，仍需满足次数。默认 3 次。",
        widget="slider",
        ge=1,
        le=20,
    )
    minutes: int = option(
        10,
        "最短间隔（分钟）",
        "从当前会话可见的上次发图尝试计时，失败也算。默认 10 分钟，设为 0 只检查次数。",
        widget="slider",
        ge=0,
        le=180,
    )
    follow_up: bool = option(
        True,
        "短玩笑后允许补一张图",
        "只在下一轮决策时考虑。有人插话、已带附件或只能随文字发图时跳过。",
    )
    follow_up_seconds: int = option(
        8,
        "补图有效期（秒）",
        "从文字发送成功算起，限 1–30 秒。不会定时唤醒麦麦。",
        ge=1,
        le=30,
    )
    max_reply_chars: int = option(
        42,
        "可补图的回复上限（字）",
        "仅在开启补图时生效。最多两段，字数合计，限 1–120 字。",
        ge=1,
        le=120,
    )


class Incoming(PluginConfigBase):
    """独立控制收到消息时的提醒。严肃话题、拒绝发图和排除词始终优先。"""

    model_config = ConfigDict(hide_input_in_errors=True)
    __ui_label__ = "接梗与索图"
    __ui_order__ = 2

    language_scope: Literal["原有规则", "多语言", "自选语言"] = option(
        "原有规则",
        "识别范围",
        "原有规则保留当前习惯。多语言支持简繁中文、英语、日语和韩语。拒绝和撤回始终优先。",
        widget="select",
    )
    languages: list[Language] = option(
        ["简体中文"],
        "自选语言（仅自选时生效）",
        "至少选一种。只影响来信和玩笑语气的识别，不改变麦麦的回复语言。",
        widget="select",
    )
    jokes: bool = option(True, "接文字梗", "遇到「哈哈」「笑死」「好耶」等轻松短句时，按间隔提醒。")
    stickers: bool = option(
        True, "接表情包和斗图", "识别斗图邀请、表情包标记和适配器确认的表情组件。普通图片不会自动视为斗图。"
    )
    direct: bool = option(
        True, "回应明确索图", "例如「来个表情包」。关闭后，即使同一句带「哈哈」也不提示索图。"
    )
    bypass_interval: bool = option(
        True,
        "明确索图可跳过间隔",
        "沿用原有中文索图规则。关闭后，所有索图都要满足次数和分钟数。",
    )
    bypass_new_direct: bool = option(
        False,
        "新增索图可跳过间隔",
        "需选多语言或自选语言，并开启明确索图跳过间隔。只限完整请求，混合、引用和省略表达仍按间隔。",
    )
    max_chars: int = option(
        70,
        "对方的消息上限（字）",
        "限 1–300 字，默认 70 字。以「[表情包」开头的图片描述不受此限。",
        ge=1,
        le=300,
    )
    extra_jokes: list[str] = option(
        [],
        "自定义接梗短句",
        "每项 2–32 字，整句匹配。三种识别范围均可用，仍受接梗开关和间隔限制。",
        widget="list",
        max_length=30,
        placeholder="例如「猫猫点头」",
    )
    skip_words: list[str] = option(
        [],
        "额外排除词（可选）",
        "每项填一个词，忽略空白、全半角和英文大小写。来信或待补图回复包含任一词就跳过。",
        widget="list",
        max_length=50,
    )

    @field_validator("languages")
    @classmethod
    def ordered_languages(cls, values: list[Language]) -> list[Language]:
        return [name for name in LANGUAGES if name in values]

    @field_validator("extra_jokes")
    @classmethod
    def check_phrases(cls, values: list[str]) -> list[str]:
        seen = set()
        for index, value in enumerate(values, 1):
            if not valid_phrase(value):
                raise ValueError(f"接梗短句第 {index} 项需为 2–32 字，不能有换行或隐藏字符")
            key = literal(value)
            if key in seen:
                raise ValueError(f"接梗短句第 {index} 项重复")
            seen.add(key)
        return [x.strip() for x in values]

    @model_validator(mode="after")
    def check_languages(self):
        if self.language_scope == "自选语言" and not self.languages:
            raise ValueError("自选语言时请至少选择一种语言")
        return self

    @property
    def active_languages(self) -> tuple[str, ...]:
        if self.language_scope == "多语言":
            return LANGUAGES
        if self.language_scope == "自选语言":
            return tuple(self.languages)
        return ()


class Compatibility(PluginConfigBase):
    """只建议使用当轮可见的工具。指定工具不可用时跳过，不会启用或改写其他插件。"""

    __ui_label__ = "平台与工具"
    __ui_order__ = 3

    qq_only: bool = option(
        True,
        "仅在识别为 QQ 时提醒",
        "默认按平台标记或 QQ 适配器工具识别。若适配器隐藏了所有标记，关闭后会放开到所有平台。",
    )
    tool: Literal["自动选择", "仅用原生", "仅用 select_emoji", "仅用 select_emoji_with_text"] = option(
        "自动选择",
        "选图方式",
        "自动模式优先用原生独立发图，其次是文字选择器，最后是随文配图。每次只选一种。",
        widget="select",
    )
    compact_hints: bool = option(
        True,
        "精简配图提醒",
        "根据配图策略和当前场景选用提示语。关闭后固定用旧版长提示，不影响选图范围。",
    )
    selection_history: Literal["跟随策略", "最近 6 条", "最近 12 条", "完整上下文"] = option(
        "跟随策略",
        "原生选图上下文",
        "默认跟随配图策略。手动指定后优先使用这里的范围。仅影响原生独立选图，保留目标、引用和候选拼图。",
        widget="select",
    )


class Settings(PluginConfigBase):
    model_config = ConfigDict(hide_input_in_errors=True)
    plugin: Switch = Field(default_factory=Switch)
    policy: Policy = Field(default_factory=Policy)
    incoming: Incoming = Field(default_factory=Incoming)
    compatibility: Compatibility = Field(default_factory=Compatibility)
