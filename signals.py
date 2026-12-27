"""把入站表情组件同本次会话的消息配对。只存有期限的进程内指纹，不解析图片。"""

from .cues import MESSAGE_ID


class StickerSignals:
    TTL = 180
    CAPACITY = 256

    def __init__(self) -> None:
        self._recent: dict[int, float] = {}

    def clear(self) -> None:
        self._recent.clear()

    def _expire(self, now: float) -> None:
        while self._recent:
            key = next(iter(self._recent))
            if self._recent[key] > now:
                break
            del self._recent[key]

    def observe(self, data: dict, now: float, *, qq_only: bool) -> None:
        self._expire(now)
        sid = data.get("session_id")
        mid = data.get("message_id")
        if not isinstance(sid, str) or not sid.strip() or not isinstance(mid, str):
            return
        # 长平台编号会被宿主转换成短别名。不能直接配对时不猜测。
        if len(mid) > 12 or not MESSAGE_ID.fullmatch(mid):
            return
        key = hash((sid, mid))
        self._recent.pop(key, None)
        parts = data.get("raw_message")
        if (
            (qq_only and data.get("platform") not in ("qq", "qq_official"))
            or data.get("is_command")
            or data.get("is_notify")
            or data.get("is_picture")
            or not isinstance(parts, list)
            or not 1 <= len(parts) <= 32
        ):
            return
        # SnowLuma 可在 is_emoji=False 时仍提供 type=emoji。只看段类型，
        # 不取二进制、描述或用户字段。混合图片、转发等不明附件不推断。
        kinds = {part.get("type") if isinstance(part, dict) else None for part in parts}
        if "emoji" not in kinds or not kinds <= {"emoji", "text", "reply", "at"}:
            return
        if len(self._recent) >= self.CAPACITY:
            del self._recent[next(iter(self._recent))]
        self._recent[key] = now + self.TTL

    def matches(self, sid: str, mid: str, now: float) -> bool:
        self._expire(now)
        return bool(isinstance(sid, str) and sid and hash((sid, mid)) in self._recent)
