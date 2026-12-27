"""本地判断当前来信的意图。是否在和麦麦说话仍由正常的聊天决策判断。"""

import re
import unicodedata

from .compat import Scene
from .settings import Incoming

# 区分选择问句与拒绝。例如“能不能发”和“不能发”需要不同处理。
CHOICE = re.compile(r"能不能|可不可以|敢不敢|要不要|行不行|愿不愿意|想不想")
SERIOUS = re.compile(
    r"认真|正经|严肃|伤心|难过|心情不好|不舒服|出事|救命|崩溃|安慰|安抚|关心|道歉|抱歉|对不起|澄清|解释|回答|求助|追问|询问|"
    r"确认|提醒|建议|指令|作业|报错|故障|生病|医院|受伤|去世|逝世|葬礼|住院|自残|自杀|轻生|抑郁|别闹|停下|别刷|别再来|不要了|别回|闭嘴|"
    r"难受|着急|焦虑|分手|被骗|裁员|失业|失恋|失眠|生气了|不开心|不高兴|摔伤|急救|怎么办|错误|异常|蓝屏|闪退|求救|"
    r"(?:不(?!一样)|(?<!特)别(?!的)|禁止|拒绝|谢绝|停止|少|勿|戒|免).{0,10}"
    r"(?:表情|斗图|贴纸|emoji|图片|(?:发|来|贴|回|刷|配|传|给|用|看|收|整|要|上).{0,3}图)|"
    r"(?:只|纯|仅|用|就发|就回).{0,6}(?:文字|打字|文本)|https?://|"
    r"(?:表情包|斗图|图片).{0,6}(?:不要|不想|别发|停了|够了|算了|到此为止|就免了)|文字就好|别再发|别发了|"
    r"(?:不|(?<!特)别|不要|禁止|停止|不适合|不宜)(?:再|跟我|和我)?(?:开玩笑|玩梗|接梗|调侃|打趣|逗我|打岔|搞笑)|"
    r"不想看|先停一下|停一停|到此为止|适可而止|不许发|无需配图|用文字|"
    r"(?:别|不要|不用|无需|请勿|禁止)(?:再|给我|真的|继续){0,3}(?:发|配图|贴图)(?!现|言|挥|财|展)|"
    r"(?:表情包|斗图|贴纸|emoji).{0,15}(?:不用了|不用发|先等等|撤回这句|开玩笑的|算了)",
    re.IGNORECASE,
)
DISTRESS = re.compile(r"去世|逝世|自杀|自残|轻生|跳楼|霸凌|抑郁|住院|急救|葬礼|伤亡|车祸|遇难|丧失亲人|抢救")
QUOTED = re.compile(r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|‘[^’]*(?:’|$)|"[^"]*(?:"|$)')
SPACE = re.compile(r"[\s\u200b-\u200f\u2060\ufeff]+")
SEPARATORS = re.compile(r"[,。.!?~、…;:]+")
STICKER = re.compile(r"\[表情包|【表情包|\[消息类型\]表情包|\[emoji\]", re.IGNORECASE)
CAPTION = re.compile(
    r"\[消息类型\]表情包|\[(?:表情包|动画表情|emoji|图片|动图|照片|视频)[^\[\]]*\]|"
    r"【(?:表情包|动画表情|emoji|图片|动图|照片|视频)[^【】]*】",
    re.IGNORECASE,
)
AUTO_DESCRIPTION = re.compile(r"^\[(?:动图(?:描述)?|图片|图片描述|视频描述)\]\s*")
DISCUSSION = re.compile(
    r"怎么|如何|为什么|为啥|咋|干嘛|是什么意思|什么意思|啥意思|翻译|教程|命令|指令|"
    r"功能|设置|插件|代码|配置|开关|权限|软件|上传|下载|保存|删除|禁用|关闭|关掉|屏蔽|生成器|发送失败|"
    r"据说|听说|(?:他|她|别人|有人|对方|刚才|之前)(?:说|问|发|给)|转发|转述|示例|例子|比如|"
    r"(?:说|问|写|提到)(?:过|道|了)?[:,]|(?:上|前面|刚才|那|这)一?句(?:话)?[:,]|"
    r"(?:他|她|朋友|同学|有人|对方)(?:叫我|让我)|"
    r"我(?:自己|刚刚|刚才|刚|想|要|会|来|已经|试试)(?:给你)?发(?:送)?[个张了过的]?表情包"
)

# 从短句开头判断动作和对象，不把“我发现一个表情包”中的“发”当成祈使动词。
PREFIX = r"(?:哈{2,}|嘿嘿|嘻嘻)?(?:拜托|请|麻烦|帮忙|帮我|你|您|能否|可以|给我|给咱|还|快点|快|再|也|能){0,5}"
END = r"(?:给我|让我|过来|看看|一下|试试|好吗|好么|行吗|可以吗|谢谢|[吧呗吗嘛呀啊哦噢呢啦哇不么捏咯]){0,5}"
# 只接受明确的目的短语。不能用任意后缀，否则“你发个表情包就跑了”也会绕过间隔。
PURPOSE = (
    r"(?:给我|让我)?(?:看看|瞧瞧|瞅瞅|看一看|看|表达|表示|展示|形容)(?:一下|下)?"
    r"(?:(?:你|你们)?(?:现在|此刻|当下)?的?(?:心情|感受|情绪|心态|状态|想法|反应))?"
)
REQUEST = re.compile(
    PREFIX
    + r"(?:发(?:送)?|来|整|回|给(?=我|咱|张|个|点|一|几|两|些)|求求|求|上|丢|甩|扔|换|贴|传|分享|安排|"
    + r"配|放|秀|开(?=一?[个张])|我?想(?:要|看看?))"
    + r"(?!了|过|的|现|完|给你|给他|给她|给别人|到|去|出过|视频|语音|消息)"
    + r"[^说发过了问提:]{0,12}表情包"
    + rf"(?:{PURPOSE}|就好|就行)?"
    + END
)
USE_STICKER = re.compile(
    PREFIX + r"用(?:一?[张个])?表情包" + rf"(?:回(?:复)?(?:我|一下|下)?|{PURPOSE})" + END
)
REVERSED_REQUEST = re.compile(
    r"(?:有[^,。!?]{0,9})?表情包(?:呢|(?:吗)?(?:给我|再|请)?(?:发|来|整|给|丢)(?:个|张|一张|一个|一份|点))"
    + END
)
GAME = re.compile(
    PREFIX
    + r"(?:一起来|一起|跟我|和我|来场|来一场|来|开始|继续|邀请你|咱们|我们|咱俩)?斗图(?:走起|开始|大赛)?"
    + END
)
JOKE = re.compile(
    r"哈{2,}|嘿嘿|嘻嘻|笑死|好耶|嘴硬|绷不住|被我发现|急了|破防|戳了戳|乐死|笑(?:不活|鼠|疯|喷|到打滚|麻了|出声|得肚子疼)|"
    r"太(?:好笑|逗|搞笑)了|蚌埠住了|笑拉了|[😂🤣]{2,}"
)
LAUGH = re.compile(r"(?:h{3,}|23{2,}|xswl|awsl|笑亖|乐了|笑晕|乐疯了|绝了|好好笑|笑哭|[😂🤣])", re.IGNORECASE)
# QQ 小表情也可能是普通文本。只认整句的轻松反应，不从正文中的单个表情推断语境。
FACE = re.compile(
    r"(?:\[(?:得意|调皮|偷笑|憨笑|抠鼻|坏笑|斜眼笑|笑哭|大笑|拍手|偷看|捂脸|吃瓜|无眼笑|狂笑|"
    r"魔鬼笑|庆祝|大怨种|耶|狗狗笑哭|企鹅笑哭|太好笑|偷感|嘿嘿|滑稽|狗头|旺柴)\]){1,4}[!。~]*"
)


def normalize(text: str) -> str:
    return SPACE.sub("", unicodedata.normalize("NFKC", text))


def blocked(text: str, config: Incoming) -> bool:
    """排除词也检查引文和媒体描述。拒绝和严肃信号优先。"""
    normalized = normalize(text)
    if DISTRESS.search(normalized) or SERIOUS.search(CHOICE.sub("可以", normalized)):
        return True
    if config.skip_words:
        folded = normalized.casefold()
        return any((key := normalize(word).casefold()) and key in folded for word in config.skip_words)
    return False


def classify(body: str, config: Incoming, *, typed_sticker: bool = False) -> Scene | None:
    """输出唯一场景。表情组件和画面描述不能自行获得索图特权。"""
    if len(body) > 4096 or body.startswith(("【合并转发", "[合并转发", "\x60\x60\x60", "<message ")):
        return None
    if len(body) > config.max_chars and not (
        body.startswith(("[表情包", "【表情包")) or (typed_sticker and AUTO_DESCRIPTION.match(body))
    ):
        return None
    if blocked(body, config):
        return None
    if AUTO_DESCRIPTION.match(body):
        return Scene.STICKER if typed_sticker else None
    # 保留被引用词语所占的位置，允许“发个「开心」表情包”，不解析引文里的动作。
    spoken = QUOTED.sub("◇", body)
    sticker = typed_sticker or bool(STICKER.search(spoken))
    spoken = CAPTION.sub("，", spoken)
    if re.search(r"[\[【](?:表情包|动画表情|emoji|图片|动图|照片|视频)", spoken, re.IGNORECASE):
        # 不完整的图注不能被解析成命令。
        return Scene.STICKER if sticker else None
    text = CHOICE.sub("可以", normalize(spoken))
    if DISCUSSION.search(text):
        return None
    clauses = [part for part in SEPARATORS.split(text) if part]
    if "表情包" in text and (
        any(
            REQUEST.fullmatch(part) or REVERSED_REQUEST.fullmatch(part) or USE_STICKER.fullmatch(part)
            for part in clauses
        )
        or REVERSED_REQUEST.fullmatch("".join(clauses))
    ):
        return Scene.DIRECT
    if sticker or ("斗图" in text and any(GAME.fullmatch(part) for part in clauses)):
        return Scene.STICKER
    if FACE.fullmatch(text) or JOKE.search(text) or any(LAUGH.fullmatch(part) for part in clauses):
        return Scene.JOKE
    return None
