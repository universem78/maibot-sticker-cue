"""仅根据 Planner 当轮公开的工具和参数选择提示，绝不注册或恢复工具。"""

import re
from enum import Enum
from hashlib import sha256
from typing import NamedTuple

from .settings import Compatibility

# 普通中文 Planner 的两种一次性提醒。Focus、被动回复和其他插件的改写不属于此集合。
FINAL = "请你进行分析，是不调用工具，进行思考和等待\n还是使用工具搜集处理信息或使用reply回复"
FINAL_WAIT = "请分析后决定下一步：用工具收集或处理信息，用 reply 回复，用无时间参数的 wait 静默结束本轮，或给 wait 指定时间稍后再判断。"
SEND = "send_emoji"
SELECT = "select_emoji"
SELECT_TEXT = "select_emoji_with_text"
ATTACH = "reply.attach_emoji"
GRID = "show_emoji_list + reply.attach_emoji"
STANDALONE = (SEND, SELECT, SELECT_TEXT)
QQ_MARKERS = {"react_emoji", "recall_message", "get_qq_by_msg_id", "send_poke", "emoji_like"}
DEFERRED_QQ = re.compile(r"^\d+\. (?:get_qq_by_msg_id|send_poke|emoji_like)(?::|$)", re.MULTILINE)


class Route(NamedTuple):
    name: str
    argument: str = ""


class Scene(Enum):
    JOKE = "接梗"
    STICKER = "斗图"
    DIRECT = "回应索图"
    FOLLOW_UP = "补图"


class Skip(Enum):
    MODE = "最近一轮没有普通回复工具，已跳过。"
    PLATFORM = "最近一轮未识别到 QQ 标记。仅在确实想放开其他平台时关闭 QQ 限制。"
    TOOL = "最近一轮没有匹配的发图工具。请检查选图方式和选择器的工具可见性。"


# 发行包的 planner_turn_action.prompt（去首尾空白并统一 CRLF 后的 UTF-8）。
# 只允许这四段已验证的外语原文，避免误改被动、专注、子任务或其他插件的提示。
ACTION_DIGESTS = {
    # 1.4.4–1.4.5
    "88d46d01bfb24f0235b457b904653ac165c8d5873b2010aa6e6600fcdfcc9ff0": "en-US",
    "dd033391d6c5d3106939ea75181c52d8a8f175251977c87ed5c850b0e2a6ade8": "ja-JP",
    # 1.4.6–1.5.0
    "544b1b3bff0b81cb663c79d9ac6f153d6c6f9d95a46b493fe47f81a89acb191b": "en-US",
    "507e73186755ef35b7fda64ea59ca997bfd2fcb08fab70c7644ab8fa0fe5aefc": "ja-JP",
}


def planner_language(items: list[dict], *, extended: bool) -> str | None:
    if not isinstance(items, list) or len(items) < 3 or items[0]["item_type"] != "SystemMessageItem":
        return None
    last = items[-1]
    if last["item_type"] != "UserMessageItem":
        return None
    parts = last["parts"]
    if len(parts) != 1 or parts[0]["type"] != "text":
        return None
    text = parts[0]["text"]
    if not isinstance(text, str) or len(text) > 1024:
        return None
    final = text.strip().replace("\r\n", "\n")
    if final in (FINAL, FINAL_WAIT):
        return "zh-CN"
    if extended:
        return ACTION_DIGESTS.get(sha256(final.encode("utf-8")).hexdigest())
    return None


def standard_request(items: list[dict]) -> bool:
    """保留旧版中文识别入口。"""
    return planner_language(items, extended=False) is not None


def _qq_directory(item: dict) -> bool:
    """只看宿主独立的工具目录，聊天正文和引用里的工具名不能作为平台证据。"""
    for part in item.get("parts", ()):
        text = part.get("text", "").strip()
        if (
            text.startswith("<system-reminder>")
            and text.endswith("</system-reminder>")
            and "tool_search" in text
            and DEFERRED_QQ.search(text)
        ):
            return True
    return False


def _qq_scope(items: list[dict], names: set[str], platform: str) -> bool:
    if platform:
        return platform.strip().lower() in {"qq", "qq_official"}
    if names & QQ_MARKERS or _qq_directory(items[0]):
        return True
    # 1.3 将目录放在历史之后，1.4 后期将它放在系统消息的单独段落。
    for index in range(len(items) - 2, 0, -1):
        item = items[index]
        if item["item_type"] != "UserMessageItem":
            break
        parts = item.get("parts", [])
        if parts and parts[0].get("text", "").startswith("<message "):
            break
        if len(parts) == 1 and _qq_directory(item):
            return True
    return False


def _attachment(props: dict, names: set[str]) -> str:
    param = props.get("attach_emoji") or {}
    if param.get("type") == "integer" and "show_emoji_list" in names:
        return GRID
    # 1.4+ 接受情绪对象，而 1.3 的拼图模式只接受编号。未知形状不猜参数。
    for variant in [param, *param.get("anyOf", [])]:
        if variant.get("type") == "object" and "emotion" in variant.get("properties", {}):
            return ATTACH
    return ""


def choose_route(
    items: list[dict], tools: list[dict], config: Compatibility, platform: str = ""
) -> Route | Skip:
    """按顺序挑一个入口。目录里的延迟工具只用于辨认平台，不能作为发图入口。"""
    properties = {}
    for entry in tools:
        if not isinstance(entry, dict) or entry.get("type", "function") != "function":
            continue
        fn = entry.get("function", entry)
        if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
            continue
        name = fn["name"]
        # 两个插件声明同名入口时无法判断实际调用协议，不能依赖它们的加载顺序。
        if name in properties and name in (*STANDALONE, "reply", "show_emoji_list"):
            return Skip.MODE if name == "reply" else Skip.TOOL
        properties[name] = (fn.get("parameters") or {}).get("properties", {})
    if "reply" not in properties or "session_id" in properties["reply"]:
        return Skip.MODE
    names = {name for name, params in properties.items() if "session_id" not in params}
    if config.qq_only and not _qq_scope(items, names, platform):
        return Skip.PLATFORM
    for name in STANDALONE:
        allowed = "仅用原生" if name == SEND else f"仅用 {name}"
        if name in names and config.tool in ("自动选择", allowed):
            arg = "msg_id" if name == SEND else "emotion_hint"
            return Route(name, arg if arg in properties[name] else "")
    if config.tool in ("自动选择", "仅用原生") and (attachment := _attachment(properties["reply"], names)):
        return Route(attachment)
    return Skip.TOOL


def brief_hint(route: Route, scene: Scene, mode: str = "均衡") -> str:
    """只拼接已核验的工具名和固定场景，不把聊天正文或消息编号复制到提示里。"""
    if mode == "省 Token":
        if scene is Scene.FOLLOW_UP:
            arg = "，msg_id 沿用原回复对象" if route.argument == "msg_id" else ""
            if route.argument == "emotion_hint":
                arg = "，emotion_hint 写语气"
            return f"合适才用一次 {route.name} 补图{arg}。不回文字，不重试。"
        if route.name in (GRID, ATTACH):
            value = "用 show_emoji_list 的编号" if route.name == GRID else "用含 emotion 的对象"
            return f"适合{scene.value}且本就要 reply 才配图，attach_emoji {value}。别另回。"
        extra = "，emotion_hint 写语气" if route.argument == "emotion_hint" else ""
        return f"无关就旁听。适合{scene.value}才用一次 {route.name}{extra}。别重复回应。"
    if mode == "准确优先":
        check = (
            "核对原回复对象和刚才的语气。"
            if scene is Scene.FOLLOW_UP
            else "先核对说话对象和引用关系。转述、反话、拒绝或没把握就别配图。"
        )
        return check + brief_hint(route, scene)
    if scene is Scene.FOLLOW_UP:
        argument = "，msg_id 沿用刚才 reply 的对象" if route.argument == "msg_id" else ""
        if route.argument == "emotion_hint":
            argument = "，用 emotion_hint 描述语气，没匹配就停止"
        return (
            f"只给自己的玩笑收尾。合适就用一次 {route.name} 补图{argument}。"
            "别再回文字，严肃、被拒或不合适就结束。"
        )
    condition = "若对方在向你索图" if scene is Scene.DIRECT else f"若适合{scene.value}"
    if route.name in (GRID, ATTACH):
        value = "填已有拼图编号，必要时先用 show_emoji_list" if route.name == GRID else "用含 emotion 的对象"
        return f"{condition}且本就要回文字，可随 reply 配图。attach_emoji {value}。别额外回复。"
    extra = "用 emotion_hint 描述情绪，没匹配就停止。" if route.argument == "emotion_hint" else ""
    return f"无关就旁听。{condition}，优先用一次 {route.name} 回图。{extra}有具体内容才用 reply，别重复回应。"


def hint_for(route: Route, follow_up: bool) -> str:
    """原生独立发图沿用原来的文案，文字选择器不接收 msg_id，随文配图不重复回复。"""
    if route.name in (GRID, ATTACH):
        instruction = (
            "从已有拼图中选一个有效编号填入 reply 的 attach_emoji，需要时可先用 show_emoji_list 看图。"
            if route.name == GRID
            else "在同一次 reply 的 attach_emoji 中用对象填写 emotion，有画面要求时再填 content。"
        )
        return (
            "先判断对方是不是在和你互动，和自己无关就继续旁听。值得接的梗、斗图或索要表情包时，"
            "如果本来就要回文字，可以随这条回复配一张合适的表情包。"
            + instruction
            + "不合适就省略，不要为了发图额外回复。"
        )
    if not follow_up:
        extra = (
            "用 emotion_hint 描述情绪，没有匹配的图就结束，不要重试。"
            if route.argument == "emotion_hint"
            else ""
        )
        return (
            "先判断对方是不是在和你互动，和自己无关就继续旁听。值得接的梗、斗图或索要表情包时，"
            f"优先用一次 {route.name} 直接回一张图。{extra}需要说具体内容才用 reply。不要重复回应，仍可等待或使用其他工具。"
        )
    argument = {
        "msg_id": "msg_id 填先前 reply 指向的对方消息编号，别填自己的。",
        "emotion_hint": "用 emotion_hint 简短描述刚才的情绪。没有合适的图就结束，不要重试。",
        "": "",
    }[route.argument]
    return (
        "刚才的短句已经发出。这一轮只考虑给自己的玩笑配一个表情，不要再回文字。"
        f"现在优先调用一次 {route.name}，用一张符合刚才语气的表情包收尾。{argument}"
        "如果对方不想看图、气氛严肃、会冒犯人或不适合配图，就直接结束。"
    )
