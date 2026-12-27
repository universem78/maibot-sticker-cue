"""纯判断逻辑。频率只取决于当前会话可见的工具结果，不保存会话状态。"""

import re
from collections.abc import Callable
from datetime import datetime
from typing import NamedTuple

from .compat import STANDALONE, Route, Scene, brief_hint, hint_for
from .intent import DISTRESS, blocked, classify, normalize
from .settings import Policy, Settings

PLAY = re.compile(
    r"接梗|玩梗|调侃|吐槽|打趣|玩笑|互损|拌嘴|自嘲|嘴硬|得意|俏皮|调皮|撒娇|害羞|庆祝|逗趣|斗图"
)
HEADER = re.compile(r'<message(?: [a-zA-Z_]\w*="[^"<>]*")+>\r?\n')
ATTRIBUTE = re.compile(r'([a-zA-Z_]\w*)="([^"]*)"')
MESSAGE_ID = re.compile(r"-?[0-9]+|m[a-z2-7]{6}")
REACTION_NOTICE = re.compile(
    r"\[事件-群消息表情回应\] [^\r\n]{1,256} 对消息\(ID:-?[0-9]+\)表达了 [^\r\n]{1,256}"
)
OLD_RULE = "已经回应过的消息到此为止"
FOLLOW_UP_RULE = "已经回应过的消息不要再回文字，本轮可以给刚说的玩笑补一张图"


class Message(NamedTuple):
    msg_id: str
    own: bool
    body: str
    parts: int
    quote: str = ""
    has_image: bool = False


def is_reaction_notice(item: dict) -> bool:
    """SnowLuma 会把贴表情通知放进历史，宿主有意省略通知的 msg_id。"""
    parts = item.get("parts", ())
    if item["item_type"] != "UserMessageItem" or len(parts) != 1 or parts[0].get("type") != "text":
        return False
    text = parts[0]["text"]
    if not text.startswith('<message time="') or not (head := HEADER.match(text, 0, 4098)):
        return False
    attrs = ATTRIBUTE.findall(head[0])
    return (
        [key for key, _ in attrs] in (["time", "user"], ["time", "user", "group_card"])
        and bool(re.fullmatch(r"\d\d:\d\d:\d\d", attrs[0][1]))
        and bool(REACTION_NOTICE.fullmatch(text[head.end() :].strip()))
    )


def message(item: dict) -> Message | None:
    """只读开头的消息标签。群名片可能跨行，正文中的仿造标签不参与身份判断。"""
    if item["item_type"] != "UserMessageItem" or not item.get("parts"):
        return None
    parts = item["parts"]
    text = parts[0].get("text", "")
    if not text.startswith("<message "):
        return None
    head = HEADER.match(text, 0, 4098)
    if not head or len(head[0].rstrip("\r\n")) > 4096:
        raise ValueError("无法识别的消息头")
    pairs = ATTRIBUTE.findall(head[0])
    attrs = dict(pairs)
    msg_id = attrs.get("msg_id", "")
    own = attrs.get("is_self_message", "false")
    if (
        len(attrs) != len(pairs)
        or "session_id" in attrs
        or any(k != "group_card" and ("\r" in v or "\n" in v) for k, v in pairs)
        or own not in ("true", "false")
        or not MESSAGE_ID.fullmatch(msg_id)
    ):
        raise ValueError("消息身份不明确")
    body = text[head.end() :] + "".join(part["text"] for part in parts[1:] if part.get("type") == "text")
    return Message(
        msg_id,
        own == "true",
        body.strip(),
        len(parts),
        attrs.get("quote", ""),
        any(p.get("type") == "image" for p in parts),
    )


def elapsed(now: dict, previous: dict) -> float:
    return (
        datetime.fromisoformat(now["meta"]["timestamp"])
        - datetime.fromisoformat(previous["meta"]["timestamp"])
    ).total_seconds()


def eligible(items: list[dict], policy: Policy) -> bool:
    """同一冷却适用于独立发图和随文配图。按 call_id 配对，避免将并行工具误当成文字回复。"""
    attached = set()
    for item in items:
        if item["item_type"] == "FunctionCallItem":
            call = item["tool_call"]
            if call.get("func_name") == "reply" and call["args"].get("attach_emoji"):
                attached.add(call["call_id"])

    successful = set()
    for item in reversed(items):
        if item["item_type"] != "FunctionCallOutputItem":
            continue
        name = item["tool_name"]
        if name in STANDALONE or (name == "reply" and item.get("call_id") in attached):
            if elapsed(items[-1], item) < policy.minutes * 60:
                return False
            break
        if name == "reply" and item["success"] is True and item.get("call_id"):
            # 同一工具结果被重复带入历史时，仍然只算一次回复。
            successful.add(item["call_id"])
    return len(successful) >= policy.replies


def _already_attempted(items: list[dict], msg_id: str) -> bool:
    """同一个索图目标已有发图记录时不再提醒。不同编号的连续索图仍按用户开关处理。"""
    completed = set()
    for item in reversed(items):
        if item["item_type"] == "FunctionCallOutputItem":
            if item.get("call_id") and item["tool_name"] in (*STANDALONE, "reply"):
                completed.add((item["call_id"], item["tool_name"]))
        elif item["item_type"] == "FunctionCallItem":
            call = item["tool_call"]
            name = call["func_name"]
            if (call.get("call_id"), name) not in completed:
                continue
            args = call["args"]
            if str(args.get("msg_id")) == msg_id and (name != "reply" or args.get("attach_emoji")):
                return True
    return False


def _incoming(
    msg: Message, items: list[dict], settings: Settings, *, typed_sticker: bool = False
) -> Scene | None:
    config = settings.incoming
    scene = classify(msg.body, config, typed_sticker=typed_sticker)
    if scene is None:
        return None
    if scene is Scene.DIRECT:
        if not config.direct or _already_attempted(items, msg.msg_id):
            return None
        if config.bypass_interval:
            return scene
    elif (scene is Scene.STICKER and not config.stickers) or (scene is Scene.JOKE and not config.jokes):
        return None
    return scene if eligible(items, settings.policy) else None


def _sensitive_context(items: list[dict], index: int, current: Message, settings: Settings) -> bool:
    """引用中的拒绝也有效。只回看两分钟内最近三条对话的强烈负面信号。"""
    quotes = set(current.quote.split(",")) if current.quote else set()
    remaining = 3
    for j in range(index - 1, max(0, index - 65), -1):
        if not remaining and not quotes:
            break
        if is_reaction_notice(items[j]):
            continue
        previous = message(items[j])
        if not previous:
            continue
        if previous.msg_id in quotes:
            quotes.remove(previous.msg_id)
            if blocked(previous.body, settings.incoming):
                return True
            # 沿可见引用向前找，仍然只扫描一次，最多检查 64 个条目。
            if previous.quote:
                quotes.update(previous.quote.split(","))
        if remaining:
            remaining -= 1
            if DISTRESS.search(normalize(previous.body[:4096])) and 0 <= elapsed(items[-1], items[j]) <= 120:
                return True
    return False


def _follow_up(tail: list[Message], items: list[dict], i: int, settings: Settings) -> bool:
    policy = settings.policy
    if not policy.follow_up or i < 3 or len(tail) > 2 or not all(m.own and m.parts == 1 for m in tail):
        return False
    result = items[i]
    if (
        result["item_type"] != "FunctionCallOutputItem"
        or result["tool_name"] != "reply"
        or result["success"] is not True
        or not result.get("call_id")
        or not 0 <= elapsed(items[-1], result) <= policy.follow_up_seconds
        or items[i - 1]["item_type"] != "FunctionCallItem"
    ):
        return False
    call = items[i - 1]["tool_call"]
    args = call["args"]
    if (
        call["func_name"] != "reply"
        or call["call_id"] != result["call_id"]
        or any(value for key, value in args.items() if key.startswith("attach_") or key == "plugin_options")
    ):
        return False
    intent = args.get("expression_intent") or {}
    mood = " ".join(str(intent.get(k) or "") for k in ("reply_act", "tone", "scene"))
    sent = "".join(m.body for m in reversed(tail))
    if (
        not PLAY.search(mood)
        or not 0 < len(sent) <= policy.max_reply_chars
        or blocked(mood + "\n" + sent, settings.incoming)
    ):
        return False
    for index in range(i - 2, 0, -1):
        target = message(items[index])
        if target:
            return (
                not target.own
                and target.msg_id == str(args.get("msg_id"))
                and len(target.body) <= 100
                and not blocked(target.body, settings.incoming)
                and eligible(items, policy)
                and not _sensitive_context(items, index, target, settings)
            )
    return False


def adapt(
    items: list[dict],
    route: Route,
    settings: Settings,
    *,
    sticker_signal: Callable[[str], bool] | None = None,
) -> list[dict] | None:
    """只复制要修改的段落，保留其他插件的工具、消息、分段元数据和上下文顺序。"""
    tail = []
    i = len(items) - 2
    while i > 0 and items[i]["item_type"] == "UserMessageItem":
        if msg := message(items[i]):
            tail.append(msg)
            if not msg.own or len(tail) > 2:
                break
        i -= 1
    if not tail:
        return None
    follow_up = tail[0].own
    if follow_up:
        if route.name not in STANDALONE or not _follow_up(tail, items, i, settings):
            return None
        scene = Scene.FOLLOW_UP
    else:
        typed = bool(sticker_signal and tail[0].has_image and sticker_signal(tail[0].msg_id))
        scene = _incoming(tail[0], items, settings, typed_sticker=typed)
        if not scene or _sensitive_context(items, i, tail[0], settings):
            return None

    updated = list(items)
    compact = settings.compatibility.compact_hints
    if follow_up and not compact:
        # 只放宽一次本机已有的防重复文字规则，不重建整段系统提示词。
        parts = list(items[0]["parts"])
        for index, part in enumerate(parts):
            if part.get("type") == "text" and OLD_RULE in part["text"]:
                parts[index] = dict(part, text=part["text"].replace(OLD_RULE, FOLLOW_UP_RULE, 1))
                updated[0] = dict(items[0], parts=parts)
                break
    hint = brief_hint(route, scene, settings.policy.mode) if compact else hint_for(route, follow_up)
    text_part = dict(items[-1]["parts"][0], text=hint)
    updated[-1] = dict(items[-1], parts=[text_part])
    return updated
