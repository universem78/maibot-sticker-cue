"""纯判断逻辑。频率只取决于当前会话可见的工具结果，不保存会话状态。"""

import re
from collections.abc import Callable
from datetime import datetime
from typing import NamedTuple

from . import languages as lang
from .compat import STANDALONE, Route, Scene, brief_hint, hint_for
from .intent import blocked, classify, distress, identify
from .international import suggestion
from .settings import Policy, Settings
from .text_views import words

__all__ = ["adapt", "apply_hint", "classify", "decide", "is_reaction_notice", "message"]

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
    spaced: str = ""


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
    if len(parts) > 128:
        raise ValueError("消息分段过多")
    segments = [text[head.end() :], *(p["text"] for p in parts[1:] if p.get("type") == "text")]
    body = "".join(segments)
    spaced = " ".join(segments).strip() if len(segments) > 1 else ""
    return Message(
        msg_id,
        own == "true",
        body.strip(),
        len(parts),
        attrs.get("quote", ""),
        any(p.get("type") == "image" for p in parts),
        spaced if spaced != body.strip() else "",
    )


def elapsed(now: dict, previous: dict) -> float:
    return (
        datetime.fromisoformat(now["meta"]["timestamp"])
        - datetime.fromisoformat(previous["meta"]["timestamp"])
    ).total_seconds()


def _interval_reason(items: list[dict], policy: Policy) -> str:
    """同一冷却适用于独立发图和随文配图。按 call_id 配对，避免将并行工具误当成文字回复。"""
    attached = set()
    for item in items:
        if item["item_type"] == "FunctionCallItem":
            call = item["tool_call"]
            if call.get("func_name") == "reply" and call["args"].get("attach_emoji"):
                attached.add(call["call_id"])

    within_interval = False
    successful = set()
    for item in reversed(items):
        if item["item_type"] != "FunctionCallOutputItem":
            continue
        name = item["tool_name"]
        if name in STANDALONE or (name == "reply" and item.get("call_id") in attached):
            within_interval = elapsed(items[-1], item) < policy.minutes * 60
            break
        if name == "reply" and item["success"] is True and item.get("call_id"):
            # 同一工具结果被重复带入历史时，仍然只算一次回复。
            successful.add(item["call_id"])
    missing = policy.replies - len(successful)
    if missing > 0:
        return f"还差 {missing} 次回复" + ("，间隔未满" if within_interval else "")
    return "间隔未满" if within_interval else ""


def eligible(items: list[dict], policy: Policy) -> bool:
    return not _interval_reason(items, policy)


def _already_attempted(items: list[dict], msg_id: str, *, require_source: bool) -> bool:
    """倒查同一目标的结果、调用和原消息。普通场景仅凭历史工具编号不拦截。"""
    completed = set()
    find_source = False
    for item in reversed(items):
        if find_source:
            if item["item_type"] == "UserMessageItem" and not is_reaction_notice(item):
                source = message(item)
                if source and not source.own and source.msg_id == msg_id:
                    return True
            continue
        if item["item_type"] == "FunctionCallOutputItem":
            if item.get("call_id") and item["tool_name"] in (*STANDALONE, "reply"):
                completed.add((item["call_id"], item["tool_name"]))
        elif item["item_type"] == "FunctionCallItem":
            call = item["tool_call"]
            name = call["func_name"]
            pair = (call.get("call_id"), name)
            if pair not in completed:
                continue
            completed.remove(pair)
            args = call["args"]
            if "session_id" in args:
                continue
            if str(args.get("msg_id")) == msg_id and (name != "reply" or args.get("attach_emoji")):
                if not require_source:
                    return True
                find_source = True
    return False


class Decision(NamedTuple):
    """试算与聊天共用判断。原因只含预定义类别，不包含消息内容。"""

    scene: Scene | None
    reason: str
    request: lang.Request | None = None


def _incoming(
    msg: Message, items: list[dict], settings: Settings, *, typed_sticker: bool = False
) -> Decision:
    config = settings.incoming
    if msg.spaced and blocked(msg.spaced, config):
        return Decision(None, "分段内容已排除")
    hit = identify(msg.body, config, typed_sticker=typed_sticker)
    if hit is None:
        return Decision(None, "未匹配或已排除")
    scene = hit.scene
    if _already_attempted(items, msg.msg_id, require_source=scene is not Scene.DIRECT):
        return Decision(None, "已尝试配图")
    if scene is Scene.DIRECT:
        if not config.direct:
            return Decision(None, "索图已关闭")
        can_bypass = hit.request is lang.Request.ORIGINAL or (
            hit.request is lang.Request.EXPLICIT
            and config.bypass_new_direct
            and not msg.quote
            and not msg.has_image
            and msg.parts == 1
        )
        if config.bypass_interval and can_bypass:
            return Decision(scene, "允许跳过间隔", hit.request)
    elif scene is Scene.STICKER and not config.stickers:
        return Decision(None, "斗图已关闭")
    elif scene is Scene.JOKE and not config.jokes:
        return Decision(None, "接梗已关闭")
    if reason := _interval_reason(items, settings.policy):
        return Decision(None, reason, hit.request)
    return Decision(scene, scene.value, hit.request)


def _excluded(msg: Message, settings: Settings) -> bool:
    return blocked(msg.body, settings.incoming) or bool(msg.spaced and blocked(msg.spaced, settings.incoming))


def _quotes(msg: Message) -> set[str]:
    if not msg.quote:
        return set()
    refs = msg.quote.split(",")
    if len(refs) > 64 or len(refs) != len(set(refs)) or any(not MESSAGE_ID.fullmatch(k) for k in refs):
        raise ValueError("引用编号不明确")
    return set(refs)


def _sensitive_context(items: list[dict], index: int, current: Message, settings: Settings) -> bool:
    """最多回看 64 项。未出现在窗口里的旧引用不改变原有频率，新增索图有引用就不越过。"""
    quotes = _quotes(current)
    chain = bool(quotes)
    seen = {current.msg_id}
    remaining = 3
    budget = 6144
    for j in range(index - 1, max(0, index - 65), -1):
        if not remaining and not chain:
            break
        if is_reaction_notice(items[j]):
            continue
        previous = message(items[j])
        if not previous:
            continue
        if chain:
            if previous.msg_id in seen:
                return True
            seen.add(previous.msg_id)
        if previous.msg_id in quotes:
            quotes.remove(previous.msg_id)
            budget -= len(previous.body) + len(previous.spaced)
            if budget < 0 or _excluded(previous, settings):
                return True
            extra = _quotes(previous)
            if seen.intersection(extra):
                return True
            quotes.update(extra)
        if remaining:
            remaining -= 1
            if (
                len(previous.body) > 4096
                or distress(previous.body)
                or (previous.spaced and distress(previous.spaced))
            ) and 0 <= elapsed(items[-1], items[j]) <= 120:
                return True
    return current.msg_id in quotes


def _follow_up_target(tail: list[Message], items: list[dict], i: int, settings: Settings) -> Message | None:
    policy = settings.policy
    if not policy.follow_up or i < 3 or len(tail) > 2 or not all(m.own and m.parts == 1 for m in tail):
        return None
    result = items[i]
    if (
        result["item_type"] != "FunctionCallOutputItem"
        or result["tool_name"] != "reply"
        or result["success"] is not True
        or not result.get("call_id")
        or not 0 <= elapsed(items[-1], result) <= policy.follow_up_seconds
        or items[i - 1]["item_type"] != "FunctionCallItem"
    ):
        return None
    call = items[i - 1]["tool_call"]
    args = call["args"]
    if (
        call["func_name"] != "reply"
        or call["call_id"] != result["call_id"]
        or "session_id" in args
        or any(value for key, value in args.items() if key.startswith("attach_") or key == "plugin_options")
    ):
        return None
    intent = args.get("expression_intent") or {}
    fields = [intent.get(k) or "" for k in ("reply_act", "tone", "scene")]
    if any(not isinstance(s, str) or len(s) > 256 for s in fields):
        return None
    config = settings.incoming
    enabled = config.active_languages
    mood = " ".join(fields)
    old_play = (config.language_scope == "原有规则" or lang.CN in enabled) and PLAY.search(mood)
    sent = "".join(m.body for m in reversed(tail))
    if (
        not 0 < len(sent) <= policy.max_reply_chars
        or not (old_play or lang.playful(words(mood), enabled))
        # 单独检查语气和原回复，避免拼接后短促的叫停失去整句边界。
        or any(blocked(field, config) for field in fields if field)
        or any(blocked(part.body, config) for part in tail)
        or blocked(mood + "\n" + sent, config)
        or (len(tail) > 1 and blocked(" ".join(m.body for m in reversed(tail)), config))
    ):
        return None
    for index in range(i - 2, 0, -1):
        target = message(items[index])
        if target:
            if (
                target.own
                or target.msg_id != str(args.get("msg_id"))
                or len(target.body) > 100
                or _excluded(target, settings)
                or _sensitive_context(items, index, target, settings)
            ):
                return None
            return target
    return None


def decide(
    items: list[dict],
    route: Route,
    settings: Settings,
    sticker_signal: Callable[[str], bool] | None = None,
) -> Decision:
    """只根据当前请求和配置做决定，不更改上下文或保存试算数据。"""
    tail = []
    i = len(items) - 2
    while i > 0 and items[i]["item_type"] == "UserMessageItem":
        if msg := message(items[i]):
            if msg.own and msg.quote and _sensitive_context(items, i, msg, settings):
                return Decision(None, "引用或上下文不合适")
            tail.append(msg)
            if not msg.own or len(tail) > 2:
                break
        i -= 1
    if not tail:
        return Decision(None, "无有效来信")
    last = tail[0]
    if last.own:
        if route.name not in STANDALONE:
            return Decision(None, "仅随文配图")
        if not settings.policy.follow_up:
            return Decision(None, "补图已关闭")
        target = _follow_up_target(tail, items, i, settings)
        if target is None:
            return Decision(None, "不满足补图条件")
        if _already_attempted(items, target.msg_id, require_source=True):
            return Decision(None, "已尝试配图")
        if reason := _interval_reason(items, settings.policy):
            return Decision(None, reason)
        return Decision(Scene.FOLLOW_UP, "短玩笑补图")
    typed = bool(sticker_signal and last.has_image and sticker_signal(last.msg_id))
    result = _incoming(last, items, settings, typed_sticker=typed)
    if result.scene and _sensitive_context(items, i, last, settings):
        return Decision(None, "引用或上下文不合适")
    return result


def adapt(
    items: list[dict],
    route: Route,
    settings: Settings,
    *,
    locale: str = "zh-CN",
    sticker_signal: Callable[[str], bool] | None = None,
) -> list[dict] | None:
    """只复制要修改的段落，保留其他插件的工具、消息、分段元数据和上下文顺序。"""
    decision = decide(items, route, settings, sticker_signal)
    return apply_hint(items, route, settings, decision, locale=locale)


def apply_hint(
    items: list[dict], route: Route, settings: Settings, decision: Decision, *, locale: str
) -> list[dict] | None:
    """使用同一份判断生成提示和本机摘要，避免重复执行规则。"""
    scene = decision.scene
    if not scene:
        return None
    follow_up = scene is Scene.FOLLOW_UP
    updated = list(items)
    compact = settings.compatibility.compact_hints
    if follow_up and not compact and locale == "zh-CN":
        # 只放宽一次本机已有的防重复文字规则，不重建整段系统提示词。
        parts = list(items[0]["parts"])
        for index, part in enumerate(parts):
            if part.get("type") == "text" and OLD_RULE in part["text"]:
                parts[index] = dict(part, text=part["text"].replace(OLD_RULE, FOLLOW_UP_RULE, 1))
                updated[0] = dict(items[0], parts=parts)
                break
    if locale == "zh-CN":
        hint = brief_hint(route, scene, settings.policy.mode) if compact else hint_for(route, follow_up)
    else:
        extra = suggestion(locale, route, scene, settings.policy.mode, compact)
        if not extra:
            return None
        hint = items[-1]["parts"][0]["text"] + "\n" + extra
    text_part = dict(items[-1]["parts"][0], text=hint)
    updated[-1] = dict(items[-1], parts=[text_part])
    return updated
