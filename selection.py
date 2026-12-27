"""只精简已确认的原生拼图选图请求。不改普通聊天、候选图、选图结果或工具调用。"""

import re
from dataclasses import dataclass
from typing import NamedTuple

from .compat import SEND
from .cues import MESSAGE_ID, is_reaction_notice, message
from .languages import EN, JA, KO, TW
from .settings import Settings
from .text_views import words


class Window(NamedTuple):
    normal: int
    extended: int

    @property
    def label(self) -> str:
        if self.extended == self.normal:
            return f"{self.normal} 条"
        return f"{self.normal}–{self.extended} 条"


MODES = {"省 Token": Window(4, 4), "均衡": Window(6, 12), "准确优先": Window(12, 20)}
FIXED = {"最近 6 条": Window(6, 6), "最近 12 条": Window(12, 12)}
REFERENCE = re.compile(
    r"刚才|刚刚|之前|前面|上面|上次|上一个|刚说|你说的|那张|那个|这样|同款|接着|再来|继续|同上"
)


REFERENCES = {
    TW: re.compile(r"剛才那張|剛剛那個|前面那張|上次那張"),
    EN: re.compile(
        r"(?<![a-z0-9_])(?:that (?:one|sticker) from earlier|the previous sticker|the same one as before)(?![a-z0-9_])"
    ),
    JA: re.compile(r"さっきの|前のスタンプ|先ほどのスタンプ"),
    KO: re.compile(r"아까 ?(?:그거|그 ?이모티콘|그 ?스티커)|이전 ?스티커"),
}


def _points_back(body: str, enabled: tuple[str, ...]) -> bool:
    if REFERENCE.search(body):
        return True
    if not enabled or len(body) > 4096:
        return False
    text = words(body)
    return any(name in enabled and pattern.search(text) for name, pattern in REFERENCES.items())


def selection_window(settings: Settings) -> Window | None:
    history = settings.compatibility.selection_history
    return MODES.get(settings.policy.mode) if history == "跟随策略" else FIXED.get(history)


# 只有 1.3 的这套中文原生选图协议经过验证。遇到自定义模板或新协议原样放行。
TASK = re.compile(
    r"\[表情包选择任务\]\n\[选择任务\]\n候选总数: ([1-9][0-9]?)\n"
    r"拼图布局: ([1-9][0-9]?)x([1-9][0-9]?)\n请只输出 JSON。"
)
NICKNAME = re.compile(r"(?:你在(?: [^\r\n]{1,64} 平台|本群)的昵称是“[^\r\n]{1,256}”。){1,2}\n\n")
SYSTEM = (
    "你需要根据上下文和当前语气,选择一个合适的表情包来发送\n"
    "其中包含一张 {rows}x{cols} 的表情包拼图，一共 {n} 个位置。\n"
    "每张小图左上角都有一个较大的序号，范围是 1 到 {n}。\n"
    "你需要从这 {n} 张图里选出最合适的一张表情包。\n"
    "你必须返回一个 JSON 对象（json object），不要输出任何 JSON 之外的内容。\n"
    '返回格式为：{{"emoji_index":1,"reason":"简短理由"}}'
)
HISTORY_TOOLS = {SEND, "reply", "stop", "wait"}
INTERNAL = {"ProviderActivityItem", "ReasoningItem", "AssistantMessageItem"}


def _text(item: dict, role: str = "UserMessageItem") -> str:
    parts = item.get("parts", ())
    if item["item_type"] != role or len(parts) != 1 or parts[0]["type"] != "text":
        return ""
    return parts[0]["text"].replace("\r\n", "\n").strip()


def _native_task(items: list[dict]) -> bool:
    if len(items) < 5 or not re.fullmatch(
        r"时间：[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", _text(items[-1])
    ):
        return False
    task = TASK.fullmatch(_text(items[-3]))
    if not task:
        return False
    count, rows, cols = map(int, task.groups())
    if not (count <= 64 and rows * cols >= count and rows <= count and cols <= count):
        return False
    prompt = _text(items[0], "SystemMessageItem")
    original = SYSTEM.format(n=count, rows=rows, cols=cols)
    if prompt != original and not (
        prompt.endswith(original) and NICKNAME.fullmatch(prompt[: -len(original)])
    ):
        return False
    # 宿主 1.3 固定使用这条图注，真实行列和数量以上面的任务与系统提示为准。
    grid = items[-2]
    parts = grid.get("parts", ())
    return (
        grid["item_type"] == "UserMessageItem"
        and len(parts) == 2
        and parts[0]["type"] == "text"
        and parts[0]["text"] == "请从这张 5x5 拼图中选择一个序号。"
        and parts[1]["type"] == "image"
        and isinstance(parts[1].get("image_base64"), str)
        and bool(parts[1]["image_base64"])
    )


@dataclass(slots=True)
class _Plan:
    expires: float
    built_count: int
    latest: int
    target: int | None = None


def _known_call(call: dict) -> bool:
    """适配器的消息反应只在参数符合已确认的协议，且调用与结果配对时可省略。"""
    if call["func_name"] in HISTORY_TOOLS:
        args = call.get("args", {})
        return isinstance(args, dict) and "session_id" not in args and not args.get("plugin_options")
    if call["func_name"] != "react_emoji":
        return False
    args = call.get("args")
    return (
        isinstance(args, dict)
        and args.keys() == {"message_id", "emoji_id"}
        and isinstance(args["message_id"], str)
        and bool(MESSAGE_ID.fullmatch(args["message_id"]))
        and type(args["emoji_id"]) is int
        and args["emoji_id"] > 0
    )


def _compact(
    items: list[dict], plan: _Plan, window: Window, enabled: tuple[str, ...] = ()
) -> list[dict] | None:
    """保留最近对话、指定对象及引用链。未识别的工具、消息结构和不完整调用均不动。"""
    latest = message(items[-4])
    if not latest or hash((items[-4]["meta"]["item_id"], latest.msg_id)) != plan.latest:
        return None
    chat: dict[str, tuple[int, str]] = {}
    keep = set()
    calls = {}
    for i in range(1, len(items) - 3):
        item = items[i]
        kind = item["item_type"]
        if kind == "UserMessageItem":
            if is_reaction_notice(item):
                keep.add(i)
                continue
            msg = message(item)
            if not msg:
                # 保留其他插件的独立提示及宿主的术语、摘要等上下文。
                text = _text(item)
                if not text or text.startswith("<message"):
                    return None
                keep.add(i)
                continue
            if msg.msg_id in chat or (
                msg.quote and not all(MESSAGE_ID.fullmatch(q) for q in msg.quote.split(","))
            ):
                return None
            chat[msg.msg_id] = (i, msg.quote)
        elif kind == "FunctionCallItem":
            call = item["tool_call"]
            if not _known_call(call) or not call["call_id"] or call["call_id"] in calls:
                return None
            calls[call["call_id"]] = call["func_name"]
        elif kind == "FunctionCallOutputItem":
            if not item.get("tool_name") or calls.pop(item["call_id"], None) != item["tool_name"]:
                return None
        elif kind not in INTERNAL:
            return None
    if calls or not chat or chat[next(reversed(chat))][0] != len(items) - 4:
        return None
    targets = [mid for mid in chat if hash(mid) == plan.target]
    if len(targets) != 1:
        return None
    ordered = list(chat)
    target = targets[0]
    limit = window.normal
    if limit < window.extended:
        # 引用、远处目标或承接上文的指代语需要更多语境。范围之外的指定目标仍单独保留。
        pivot = ordered.index(target)
        msg = message(items[chat[target][0]])
        if not msg:
            return None
        if pivot < len(ordered) - limit or msg.quote or _points_back(msg.body, enabled):
            limit = window.extended
            if pivot < len(ordered) - limit:
                radius = 2 if window.normal >= 12 else 1
                targets.extend(ordered[max(0, pivot - radius) : pivot + radius + 1])
    todo = ordered[-limit:] + targets
    while todo:
        idx, quote = chat[todo.pop()]
        if idx in keep:
            continue
        keep.add(idx)
        todo.extend(mid for mid in quote.split(",") if mid in chat)
    if len(keep) == len(items) - 4:
        return None
    return [items[0], *(items[i] for i in sorted(keep)), *items[-3:]]


class SelectionWindow:
    """仅保留短期进程内指纹，核对会话、上轮请求、实际调用目标及最新消息。"""

    MAX_PENDING = 128
    TTL = 60

    def __init__(self):
        self._plans: dict[int, _Plan] = {}
        self.count = self.removed = self.images = 0

    def clear(self) -> None:
        self._plans.clear()

    def _expire(self, now: float) -> None:
        while self._plans:
            first = next(iter(self._plans))
            if self._plans[first].expires > now:
                break
            del self._plans[first]

    @staticmethod
    def _key(data: dict) -> int | None:
        sid = data.get("session_id")
        return hash(sid) if isinstance(sid, str) and sid.strip() else None

    def start(self, data: dict, native: bool, now: float) -> None:
        self._expire(now)
        key = self._key(data)
        if key is None:
            return
        self._plans.pop(key, None)
        if (
            not native
            or data.get("built_message_count") != len(data["items"])
            or data.get("request_kind", "planner") != "planner"
        ):
            return
        for i in range(len(data["items"]) - 2, 0, -1):
            item = data["items"][i]
            if item.get("item_type") != "UserMessageItem":
                break
            parts = item.get("parts")
            if parts and parts[0].get("text", "").startswith("<message "):
                anchor = item.get("meta", {}).get("item_id")
                latest = message(item)
                if isinstance(anchor, str) and anchor.strip() and latest:
                    if len(self._plans) >= self.MAX_PENDING:
                        del self._plans[next(iter(self._plans))]
                    self._plans[key] = _Plan(
                        now + self.TTL, len(data["items"]), hash((anchor, latest.msg_id))
                    )
                return

    def confirm(self, data: dict, now: float) -> None:
        """仅观察模型实际返回的单个 send_emoji，不拦截、不添加或修改任何调用。"""
        self._expire(now)
        key = self._key(data)
        if key is None:
            return
        plan = self._plans.get(key)
        if (
            not plan
            or plan.target is not None
            or plan.built_count != data.get("built_message_count")
            or data.get("request_kind", "planner") != "planner"
        ):
            return
        del self._plans[key]
        calls = [x["tool_call"] for x in data["output_items"] if x["item_type"] == "FunctionCallItem"]
        if len(calls) != 1 or calls[0].get("func_name") != SEND:
            return
        call_id = calls[0].get("call_id")
        if not isinstance(call_id, str) or not call_id.strip():
            return
        # 只精简已核验的 1.3 原生协议。其他会话或扩展工具的参数语义未知。
        args = calls[0].get("args")
        if not isinstance(args, dict) or args.keys() != {"msg_id"}:
            return
        msg_id = str(args["msg_id"])
        if MESSAGE_ID.fullmatch(msg_id):
            self._plans[key] = _Plan(now + self.TTL, plan.built_count, plan.latest, hash(msg_id))

    def select(
        self, data: dict, window: Window, now: float, enabled: tuple[str, ...] = ()
    ) -> list[dict] | None:
        self._expire(now)
        key = self._key(data)
        if key is None:
            return None
        plan = self._plans.get(key)
        if not plan or plan.target is None or data.get("tool_definitions") != []:
            return None
        items = data["items"]
        if data.get("built_message_count") != len(items) or data.get("request_kind", "emotion") != "emotion":
            return None
        if not _native_task(items):
            return None
        del self._plans[key]
        result = _compact(items, plan, window, enabled)
        if result:
            kept = {id(x) for x in result}
            self.count += 1
            self.removed += len(items) - len(result)
            self.images += sum(
                part.get("type") == "image"
                for item in items
                if id(item) not in kept
                for part in item.get("parts", ())
            )
        return result
