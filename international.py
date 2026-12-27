"""只为已核验的普通英日规划模板追加同语种的建议。"""

from .compat import ATTACH, GRID, Route, Scene


def _english(route: Route, scene: Scene, short: bool) -> str:
    if scene is Scene.FOLLOW_UP:
        extra = {
            "msg_id": " Keep the original msg_id.",
            "emotion_hint": " Put the tone in emotion_hint.",
        }.get(route.argument, "")
        return f"Only to finish your own joke, consider {route.name} once.{extra} No text or retry."
    condition = {
        Scene.DIRECT: "If asked for a sticker" if short else "If the sticker request is for you",
        Scene.STICKER: "If trading stickers fits" if short else "If a sticker exchange with you fits",
        Scene.JOKE: "If joking fits" if short else "If a playful reaction from you fits",
    }[scene]
    if route.name in (GRID, ATTACH):
        value = "an ID from show_emoji_list" if route.name == GRID else "an object with emotion"
        return f"{condition} and replying anyway, set reply.attach_emoji to {value}. No extra reply."
    extra = " Set emotion_hint to the tone." if route.argument == "emotion_hint" else ""
    return f"{condition}, consider {route.name} once.{extra} No retry or duplicate reply."


def _japanese(route: Route, scene: Scene, short: bool) -> str:
    if scene is Scene.FOLLOW_UP:
        extra = {"msg_id": "元の msg_id を使う。", "emotion_hint": "emotion_hint に口調を指定。"}.get(
            route.argument, ""
        )
        return f"自分の冗談に合えば {route.name} を一度だけ。{extra}再返信・再試行は不要。"
    condition = {
        Scene.DIRECT: "スタンプを頼まれ、" if short else "自分宛てのスタンプ依頼で、",
        Scene.STICKER: "スタンプ合戦で、" if short else "自分とのスタンプ合戦に合い、",
        Scene.JOKE: "冗談に合い、" if short else "自分が冗談に乗る場面で、",
    }[scene]
    if route.name in (GRID, ATTACH):
        reply = "返信する場合のみ" if short else "もともと返信する場合だけ"
        value = "show_emoji_list の番号" if route.name == GRID else "emotion を含むオブジェクト"
        return f"{condition}{reply} reply.attach_emoji に {value}を指定。追加返信は不要。"
    extra = "emotion_hint に口調を指定。" if route.argument == "emotion_hint" else ""
    if short:
        return f"{condition}{route.name} は一度だけ。{extra}再返信・再試行なし。"
    return f"{condition}適切なら {route.name} を一度だけ。{extra}重複返信・再試行は不要。"


def suggestion(locale: str, route: Route, scene: Scene, mode: str, compact: bool) -> str:
    """长短版均保留上游 wait 和 reply 指示。不带入聊天、编号或用户词表。"""
    short = compact and mode == "省 Token"
    precise = not compact or mode == "准确优先"
    if locale == "en-US":
        intro = "Check the addressee and quotes. Skip if refused or uncertain. " if precise else ""
        if not compact:
            intro += "Stay silent if uninvolved. A sticker is optional and must fit the conversation. "
        return intro + _english(route, scene, short)
    if locale == "ja-JP":
        intro = "宛先と引用を確認。拒否や迷いがあれば見送る。" if precise else ""
        if not compact:
            intro += "無関係なら静観し、スタンプは会話に自然に合う場合だけ検討する。"
        return intro + _japanese(route, scene, short)
    return ""
