"""跨语言的排除规则始终生效，与可选正向词表分离。"""

import re

from .text_views import words

# 英文紧邻中日韩文字时仍有边界，避免在域名、文件名或长单词中找词。
LEFT = r"(?<![a-z0-9_])"
RIGHT = r"(?![a-z0-9_])"
OBJECT = r"(?:stickers?|memes?|emojis?|emoticons?|pics?|images?|pictures?|gifs?|photos?)" + RIGHT
CJK_OBJECT = r"(?:表情(?:包)?|[貼贴]圖|[贴貼]图|梗[图圖]|[鬥斗][圖图]|[貼贴][紙纸]|圖片|图片|スタンプ|画像|이모티콘|스티커)"
ANY_OBJECT = f"(?:{OBJECT}|{CJK_OBJECT})"

# 这组信号也保护最近三条中的重大事件。日常情绪只用于本句或可见引用。
DANGER = re.compile(
    r"噩耗|過世|逝世|离世|離世|车祸|車禍|去世|喪事|搶救|住院|入院|醫院|輕生|傷亡|自殺|自殘|霸凌|急救|急诊|急診|亡くな|"
    r"病院|救急|事故に|交通事故|(?:友達|親|家族|犬|猫|人)が死ん|お葬式|"
    r"교통사고|사고가? ?(?:났|나서|당)|입원|병원|응급|돌아가[시셨셨어]|죽었|자살|장례|"
    + LEFT
    + r"(?:died|has died|passed away|funeral|bereavement|hospital(?:i[sz]ed)?|emergency|"
    r"(?:car|traffic) (?:crash|accident)|suicid(?:e|al)|self[- ]?harm)" + RIGHT
)
SENSITIVE = re.compile(
    r"認真|正經|嚴肅|傷心|難過|難受|不開心|心情很差|受傷|醫生|看医生|報錯|失業|失戀|辭退|出事|生病|"
    r"對不起|抱歉|道歉|解釋|安撫|安慰|焦慮|崩潰|憂鬱|抑鬱|著急|被騙|不舒服|"
    r"真面目|真剣|悲しい|つらい|辛い|怪我|けがを|失業|病気|落ち込|謝罪|相談が|困って|助けて|"
    r"다쳤|아파|우울|해고|실직|슬프|힘들어|죄송|진지|아프다|도와줘|"
    + LEFT
    + r"(?:i(?:'m| am) (?:really |very |so |feeling )?(?:sad|upset|sick|hurt|depressed|grieving|scared|serious)|"
    r"(?:lost|lose|losing) (?:my|her|his|their|our) job|got (?:hurt|fired)|laid off|"
    r"(?:broke|broken) (?:my |a |his |her )?(?:arm|leg|bone)|injured|depression|depressed|condolences|"
    r"serious(?:ly)?|i need help|help me|i'm sorry|apolog(?:y|i[sz]e)|panic attack)" + RIGHT
)

# 用整句检查反悔，哪怕前一个分句已经构成旧版中文索图。
CANCEL = re.compile(
    LEFT + r"(?:never ?mind|nvm|no thanks|forget (?:it|that)|ignore (?:that|it)|cancel(?: that| it)?|"
    r"changed my mind|just kidding|just joking|on second thought|actually,? (?:no|don'?t)|"
    r"don'?t (?:send|post) (?:it|that)|(?:no|stop) (?:jokes?|kidding)|not (?:a joke|joking|kidding|playful|teasing|funny))"
    + RIGHT
    + r"|"
    r"(?:開|开)(?:個|个)?玩笑(?:而已|[的啫])|算了|算[喇啦]|撤[回銷销]|不用了|先等等|當我沒說|当我没说|說笑[的啫]|開玩笑的|唔使喇|"
    r"(?:不(?:是|要|用|想|再|许|是要)?|别|別|禁止|並非|并非|拒絕|不適合)(?:真的|再|跟我|在|想|繼續|继续)?"
    r"(?:接梗|玩梗|开玩笑|開玩笑|调侃|調侃|玩笑|斗图|鬥圖|吐槽|打趣|逗我)|"
    r"やっぱり(?:いい|やめ|結構|不要)|やめと[くこ]|やめて|取り消[しす]|冗談(?:じゃ|では)な|ふざけないで|"
    r"취소|아니 ?(?:됐|괜찮)|장난 ?(?:아님|아니|하지)|농담 ?(?:아님|아니|하지)"
)

# 短促的叫停只作用于完整分句。保留 “stop by” 和 “no problem” 的普通含义。
STOP_CLAUSE = re.compile(
    r"(?:^|[,.。!?;:、…~]|\[emoji\])\s*"
    r"(?:(?:哈{2,}|笑死(?:我了|了)?|lol(?:ol)*|(?:ha){2,}|ᄏ{2,}|w{3,}|[😂🤣]\ufe0f?)\s*)?(?:please )?"
    r"(?:no(?: more)?|stop|don'?t(?: do (?:it|that))?|do not|not now|enough|"
    r"(?:先|还是|還是)?(?:[别別]|不要|不用|不[发發]了|[别別]再[发發])|唔使|唔好|取消|不必|算了|停|停下|停一停|[夠够]了|"
    r"やめて|やっぱりいい|もういい|(?:이젠? ?)?그만|(?:아 ?)?됐(?:어|어요)?|하지 ?마)"
    r"(?: please|啦|了|吧|喇|啊|呀)?\s*(?:哈{2,}|lol|ᄏ{2,})?\s*(?:[😂🤣]\ufe0f?\s*)*(?:$|[,.。!?;:、…~\[【])"
)

EN_STOP = re.compile(
    LEFT + r"(?:"
    r"(?:no(?: more)?|stop|skip|avoid|without|disable|quit|don'?t|do not|never|not|can'?t|cannot|won'?t|would rather not|"
    r"please refrain from)\b.{0,38}"
    + ANY_OBJECT
    + r"|(?:don'?t|do not|stop|never) (?:send(?:ing)?|post(?:ing)?|reply(?:ing)?|spam(?:ming)?|joking|teasing)"
    + RIGHT
    + r"|(?:just|only) (?:plain )?(?:text|words|type)|(?:(?:plain )?text|words)[- ]only|(?:reply|respond|answer) (?:only )?(?:in|with) (?:plain )?text"
    + r"|(?:no|skip|stop|without) ?(?:[发發傳传]?[图圖]|"
    + CJK_OBJECT
    + ")"
    + r"|"
    + OBJECT
    + r".{0,15}(?:not (?:needed|wanted|allowed)|are banned|no thanks|aren't allowed)"
    + r")"
    + RIGHT
)
CJK_STOP = re.compile(
    r"(?:(?<!特)[别別](?!的)|不要|不想|不用|不需要|不必|不准|请勿|請勿|禁止|严禁|嚴禁|唔好|唔使|咪再|唔想|停止|拒絕|謝絕|無需|无需)"
    r".{0,14}(?:" + ANY_OBJECT + r"|(?:發|发|傳|传|送|丟|贴|貼|配|回|畀|用|給|刷).{0,4}[圖图])|"
    r"(?:(?<!特)別(?!的)|唔好|唔使|不要|请勿|請勿|不用)(?:再|給我|给我|繼續|继续){0,3}(?:發|傳|貼|传|贴)(?!現|现|言|挥|揮|財|财|展)|"
    + ANY_OBJECT
    + r".{0,7}(?:唔好|唔使|夠了|別發|不要|別傳|免了|夠啦|先停|不用|別再)|"
    r"(?:只|純|僅|淨係|净系|就)[^,。!?\n]{0,5}(?:打字|文字|文本|text|用字)|文字 ?only|"
    r"(?:スタンプ|画像|絵文字|ミーム|写真).{0,12}(?:いらな|要らな|要りま|いりま|やめ|禁止|なし|無し|結構|不要|しないで|返さない|送らな|送るな|控え)|"
    r"送らないで|送らなくて(?:いい|大丈夫)|送るな|送ってほしくない|(?:文字|テキスト|文章)(?:のみ|だけ)|"
    r"(?:이모티콘|스티커|사진|이미지).{0,12}(?:그만|싫|필요 ?없|안 ?돼|말고|금지|됐|쓰지|보내지|보내면 안)|"
    r"보내지 ?(?:마|말)|그만 ?보내|(?:글|문자|텍스트)(?:로)?만"
)
# 同一条消息中插入的 URL 或指令不能经由笑词获得提醒。
LINK = re.compile(
    r"(?:https?://|(?<![a-z0-9])www\.|(?:^|\s)[a-z0-9_.-]+\.(?:com|org|net|test|io|cn|jp|kr)(?:\b|/))"
)

# 只对可能误当请求、玩笑或贴图的转述和外部目标使用这组额外排除。
META = re.compile(
    LEFT
    + r"(?:(?:he|she|they|someone|i|you|we|my friend) (?:just )?(?:said|asked|wrote|sent|told|posted|mentioned|quoted)|"
    r"(?:how (?:can|do|to|should)|what does|translate|translation|tutorial|example|instructions? for|the word|"
    r"the phrase|(?:send|give|show) (?:him|her|them)|reply to (?:him|her|them)))"
    + RIGHT
    + r"|(?:sticker|meme|emoji|表情包|貼圖).{0,6}(?: to (?!me(?![a-z]))[a-z]+|给他|給他|给她|給她|給別人|给别人)|"
    r"(?:(?:^|[,。!?;:、…~])\s*(?:(?:give|send|show) (?:it|that) )?to (?:him|her|them)\b|[他她佢]要的)|"
    r"(?:我[说說]的是|他说|她说|他說|她說|佢話|聽說|轉述|翻譯|教學|設定|傳送失敗|怎麼|為什麼|怎樣|如何|什麼意思|幾錢|多少錢|原來|剛才說)|"
    r"(?:って言|と言|と言われ|送った|送り方|送る方法|使い方|スタンプラリー)|"
    r"(?:라고 했|보냈|어떻게|보내는 법|보내는 방법|얼마|가격|샀어)"
)


def veto(text: str) -> bool:
    """调用者先限制长度。这里同时覆盖大小写、全角形式与两种撇号。"""
    # 其余规则按普通空白连接多行，只有整句叫停需要保留换行边界。
    if ("\n" in text or "\r" in text) and STOP_CLAUSE.search(
        words(text.replace("\n", "。").replace("\r", "。"))
    ):
        return True
    value = words(text)
    return any(
        rule.search(value) for rule in (DANGER, SENSITIVE, CANCEL, STOP_CLAUSE, EN_STOP, CJK_STOP, LINK)
    )


def dangerous(text: str) -> bool:
    return bool(DANGER.search(words(text)))
