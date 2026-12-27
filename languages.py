"""可选正向规则。输入已经去掉引用和媒体说明，不做整句语言猜测。"""

import re
from enum import Enum

from .guards import LEFT, RIGHT

CN, TW, EN, JA, KO = "简体中文", "繁體中文", "English", "日本語", "한국어"


class Request(Enum):
    ORIGINAL = "原有索图"
    EXPLICIT = "新增明确索图"
    LIMITED = "普通索图"


# 只有完整动作与对象才有新增越过资格。修饰词和接收者都有限制。
EN_NOUN = r"(?:(?:an?|one|some|another|the) )?(?:(?:cute|funny|happy|sad|cat|dog|kitty|panda|cool|silly|nice|reaction) ){0,2}(?:sticker|meme|emoji)s?"
EN_ASK = re.compile(
    r"(?:please,? )?(?:(?:could|would|can|will) you (?:please )?)?"
    r"(?:(?:send|show|give|drop|post)(?: me)?|(?:reply|respond|answer) with) (?:please )?"
    + EN_NOUN
    + r"(?: (?:to|for) me)?(?:,? (?:please|pls|plz|thanks))?"
)
EN_SOFT = re.compile(
    r"(?:(?:can|could|may) i (?:get|have|see)|i(?:'d| would) like|i want) "
    + EN_NOUN
    + r"(?:,? (?:please|pls|plz))?|(?:a )?(?:sticker|meme|emoji),? (?:please|pls|plz)"
)
JA_NOUN = r"(?:かわいい|可愛い|面白い|おもしろい|(?:猫|犬|ねこ|ネコ|いぬ)の)?スタンプ"
JA_ASK = re.compile(
    r"(?:(?:私|僕|わたし|ぼく)に)?" + JA_NOUN + r"(?:(?:を)?(?:ひとつ|一つ|一個|1つ|1個)?"
    r"(?:送って(?:ください|下さい|くれる|もらえる|くれない|ほしい|欲しい)?|ちょうだい|頂戴|ください|下さい|くれない)|"
    r"で(?:返して|返信して|返事して)(?:ください|下さい|くれる)?)"
    r"(?:ね|よ|な|よね)?"
)
JA_SOFT = re.compile(JA_NOUN + r"(?:を)?(?:お願い|おねがい)(?:し(?:ます|まーす))?")
# 韩语的空格变化只在这些短而完整的句型里宽容处理。
KO_NOUN = r"(?:이모티콘|스티커)"
KO_ASK = re.compile(
    r"(?:나한테|내게|저한테|제게)?(?:고양이|강아지|귀여운|웃긴)?"
    + KO_NOUN
    + r"(?:을|를)?(?:하나만?|좀|하나만좀)?(?:(?:으로|로)(?:답장해|답해|대답해)|보내)?"
    r"(?:줘요?|주세요|줄래요?|줄수있어(?:요)?|주실래요?|주시겠어요?|주라)"
)
KO_SOFT = re.compile(KO_NOUN + r"(?:하나만?|좀)?부탁해(?:요)?")
ZH_COUNT = r"(?:一?[個个張张份]|[點点])?"
ZH_MOD = r"(?:(?:可愛|可爱|開心|开心|搞笑|貓咪|猫咪|貓貓|猫猫|狗狗|好笑|有趣)的?)?"
TW_NOUN = r"(?:貼圖|梗圖|表情包)"
TW_ASK = re.compile(
    r"(?:唔該|麻煩|請|拜託)?(?:能不能|可不可以|可以|幫我|給我|你)?"
    r"(?:(?:傳送|傳|發送|發|來|送|丟|給我|給|畀|俾|配|求)(?:給我)?"
    + ZH_COUNT
    + ZH_MOD
    + TW_NOUN
    + r"(?:給我|我|給我看|來|看看)?|"
    r"用" + ZH_COUNT + TW_NOUN + r"(?:回|回覆|回復)(?:我|一下)?)"
    r"(?:吧|呢|啦|呀|啊|嘛|嗎|好嗎|可以嗎|唔該)?"
)
CN_MORE = re.compile(
    r"(?:请|麻烦)?(?:给我|能不能|可以)?(?:拿|发|传|来|给|整|送|用|甩|丢)"
    + ZH_COUNT
    + ZH_MOD
    + r"(?:贴图|梗图|表情包)(?:来|回复我|给我)?(?:吧|吗|呀|呗)?"
)

# 混合句只组合明确列出的动作和对象。不会在未选中的词库间补齐证据。
MIX_OBJECTS = {EN: r"(?:sticker|meme|emoji)", JA: r"スタンプ", KO: KO_NOUN}
MIX_ACTIONS = {
    CN: (
        r"(?:请|可以|麻烦)?(?:给我)?(?:发送|发|来|传|整|送|给|用)",
        r"(?:发|来|传|给)",
        r"(?:表情包|贴图|梗图)",
    ),
    TW: (r"(?:請|可以|麻煩)?(?:給我)?(?:發送|發|來|傳|送|給|畀|俾|用)", r"(?:發|來|傳|給)", TW_NOUN),
}
MIXED = {
    (zh, lang): re.compile(
        rf"(?:{prefix}{ZH_COUNT}{noun}(?:給我|给我|回我|回复我)?|{noun}{verb}{ZH_COUNT}(?:给我|給我|我)?)"
        r"(?:吧|吗|嗎|呀|呗|啦|啊)?"
    )
    for zh, (prefix, verb, _) in MIX_ACTIONS.items()
    for lang, noun in MIX_OBJECTS.items()
}
MIX_EN = {
    zh: re.compile(
        rf"(?:(?:please )?(?:(?:can|could) you )?(?:send(?: me)?|reply with) (?:a )?{obj}|"
        rf"(?:(?:{prefix})?{ZH_COUNT})?{obj} (?:please|pls))"
    )
    for zh, (prefix, _, obj) in MIX_ACTIONS.items()
}


def request(value: str, enabled: tuple[str, ...]) -> Request | None:
    """每次只检查一句完整的话。跨分句冲突由调用方先行排除。"""
    text = value.strip(" ,，、.!?~。…")
    tight = text.replace(" ", "")
    if EN in enabled:
        if EN_ASK.fullmatch(text):
            return Request.EXPLICIT
        if EN_SOFT.fullmatch(text):
            return Request.LIMITED
    if JA in enabled:
        if JA_ASK.fullmatch(tight):
            return Request.EXPLICIT
        if JA_SOFT.fullmatch(tight):
            return Request.LIMITED
    if KO in enabled:
        if KO_ASK.fullmatch(tight):
            return Request.EXPLICIT
        if KO_SOFT.fullmatch(tight):
            return Request.LIMITED
    if TW in enabled and TW_ASK.fullmatch(tight):
        return Request.EXPLICIT
    if CN in enabled and re.fullmatch(r"(?:你)?有(?:猫猫|狗狗|猫咪|可爱|搞笑)的?表情包吗", tight):
        return Request.LIMITED
    if CN in enabled and CN_MORE.fullmatch(tight):
        return Request.EXPLICIT
    for zh, pattern in MIX_EN.items():
        if zh in enabled and EN in enabled and pattern.fullmatch(text):
            return Request.LIMITED
    if any(
        zh in enabled and lang in enabled and pattern.fullmatch(tight)
        for (zh, lang), pattern in MIXED.items()
    ):
        return Request.LIMITED
    return None


GAME_RULES = {
    EN: re.compile(
        r"(?:(?:let's|lets|wanna|want to) (?:(?:have|start|play|do) )?(?:a )?)?sticker (?:battle|fight|war)"
    ),
    TW: re.compile(
        r"(?:你|我們|咱們)?(?:敢不敢|來|繼續|一起來?|跟我|和我|來一場|來場|開始)?鬥圖(?:開始|走起|吧|嗎|嘛|呀|啊)?"
    ),
    JA: re.compile(r"スタンプ(?:合戦|バトル|対決)(?:しよ(?:う|うよ)?|しない|やろう)?"),
    KO: re.compile(KO_NOUN + r"(?:대결|배틀)(?:하자|하자고|할래)?"),
}
MIX_GAME = re.compile(
    r"(?:(?:来|來)(?:一?[场場个個])?|一起)?sticker(?:battle|大战|大戰)(?:吧)?|let's(?:斗图|鬥圖)"
)
JOKES = {
    EN: re.compile(
        r"(?:lo+l(?:ol)*|lma[o]+|rofl|(?:ha[ ]*){2,}|(?:that's |that is )?hilarious|so funny|too funny)"
    ),
    TW: re.compile(
        r"(?:我|真的?|超|好|實在|你也|也)?(?:繃不住|笑(?:瘋|噴|爛|到肚子痛|到碌地|到翻)|超好笑|好好笑|太好笑)了?"
    ),
    JA: re.compile(
        r"(?:w{3,}|(?:大草原|草)w{3,}|(?:めっちゃ|超|マジで)?(?:わろた|ワロタ|笑った|大?爆笑|ウケる|面白すぎる|笑いすぎた)w*|\(笑\))"
    ),
    KO: re.compile(
        r"(?:아|와)?(?:ᄏ{3,}|ᄒ{3,})|(?:아|진짜|너무|완전|개)?(?:웃겨요?|웃기다|빵터졌어|빵터짐)[ᄏᄒ]*"
    ),
}
MOODS = {
    TW: re.compile(r"調侃|玩笑|打趣|開玩笑|鬥圖|調皮|俏皮|慶祝|接梗|吐槽|撒嬌"),
    EN: re.compile(
        LEFT
        + r"(?:playful(?:ly)?|jok(?:ing|ey|e)|teas(?:ing|e)|banter|witty|tongue-in-cheek|celebratory)"
        + RIGHT
    ),
    JA: re.compile(r"冗談|お茶目|からかい|ふざけ|じゃれ合い|軽口|ツッコミ|お祝い"),
    KO: re.compile(r"장난|농담|놀리기|유쾌|축하|티키타카"),
}
REACTION = re.compile(r"(?:[😂🤣]\ufe0f?\s*)+[!~。]*")
EMOTICONS = frozenset(("(≧▽≦)", "(≧∇≦)", "(≧∀≦)", "o(≧▽≦)o", "(๑>◡<๑)"))


def game(value: str, enabled: tuple[str, ...]) -> bool:
    text = value.strip(" ,、.!?~。…")
    tight = text.replace(" ", "")
    if any(
        lang in enabled and rule.fullmatch(text if lang == EN else tight) for lang, rule in GAME_RULES.items()
    ):
        return True
    return bool(
        (CN in enabled or TW in enabled)
        and (
            (EN in enabled and MIX_GAME.fullmatch(tight))
            or (JA in enabled and re.fullmatch(r"(?:来|來)(?:场|場)?スタンプ合戦", tight))
        )
    )


def joke(value: str, enabled: tuple[str, ...]) -> bool:
    text = value.strip(" ,、.!?~。…😂🤣\ufe0f")
    return any(
        lang in enabled and rule.fullmatch(text if lang == EN else text.replace(" ", ""))
        for lang, rule in JOKES.items()
    )


def mixed_reaction(
    value: str, enabled: tuple[str, ...], chinese_game: re.Pattern, chinese_laugh: re.Pattern
) -> str:
    """只拆成两段完整反应，不在普通外语句子里找零散笑词。"""
    parts = value.strip(" ,、。.!?~…").split()
    if len(parts) != 2:
        return ""
    for base, accent in (parts, parts[::-1]):
        if not joke(accent, enabled):
            continue
        if game(base, enabled) or (CN in enabled and chinese_game.fullmatch(base)):
            return "game"
        if joke(base, enabled) or ((CN in enabled or TW in enabled) and chinese_laugh.fullmatch(base)):
            return "joke"
    return ""


def playful(value: str, enabled: tuple[str, ...]) -> bool:
    return any(lang in enabled and rule.search(value) for lang, rule in MOODS.items())
