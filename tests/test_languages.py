"""跨语言、模板与安全边界。只构造合成消息，不连接宿主。"""

import unittest
from copy import deepcopy
from hashlib import sha256
from unittest.mock import patch

from maibot_sdk.config import rebuild_plugin_config_data
from pydantic import ValidationError
from test_sticker_cue import (
    ATTACH,
    GRID,
    NATIVE,
    QQ,
    REPLY,
    SYSTEM,
    after,
    compat,
    message,
    plugin,
    replies,
    result,
    tool,
    user,
)
from test_strategy import inbound, picture


class LocalLanguageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = plugin.create_plugin()
        self.bot.set_plugin_config(self.bot.get_default_config())
        await self.bot.on_load()
        self.incoming = self.bot.config.incoming

    async def asyncTearDown(self):
        await self.bot.on_unload()

    async def run_history(self, history, template=compat.FINAL, tools=NATIVE):
        seq = [SYSTEM, *history, user(template, from_host=True)]
        payload = {
            "items": seq,
            "tool_definitions": tools,
            "session_id": "room-a",
            "item_schema_version": 1,
            "built_message_count": len(seq),
        }
        before = deepcopy(payload)
        output = await self.bot.suggest_sticker(**payload)
        self.assertEqual(payload, before)
        if not output:
            return ""
        new = output["modified_kwargs"]
        self.assertEqual(new["items"][:-1], seq[:-1])
        self.assertEqual(new["tool_definitions"], tools)
        self.assertTrue(new["items"][-1]["parts"][0]["from_host"])
        self.assertFalse(await self.bot.suggest_sticker(**new))
        return new["items"][-1]["parts"][0]["text"]

    async def cue(self, text, *, ready=True, **kw):
        old = [result("send_emoji", age=600), *replies(3)] if ready else [result("send_emoji", age=2)]
        return await self.run_history([*old, message(text)], **kw)

    async def test_legacy_by_default_no_unexpected_positives(self):
        self.assertEqual(self.incoming.language_scope, "原有规则")
        for text in ("Send me a sticker.", "來張貼圖吧", "スタンプ送って", "ㅋㅋㅋ", "lol", "www", "hahaha"):
            self.assertFalse(await self.cue(text), text)
        for text in ("哈哈", "hhh", "[emoji]", "斗图", "😂"):
            self.assertTrue(await self.cue(text), text)
            self.assertFalse(await self.cue(text, ready=False), text)
        self.assertTrue(await self.cue("来个表情包", ready=False))

    async def test_requested_languages_and_permissions(self):
        self.incoming.language_scope = "多语言"
        texts = ("來張貼圖吧", "Ｓｅｎｄ　ｍｅ　ａ　ｓｔｉｃｋｅｒ！", "スタンプ送って", "이모티콘 보내줘")
        for text in texts:
            self.assertIn("索图", await self.cue(text), text)
            self.assertFalse(await self.cue(text, ready=False), text)
        self.incoming.bypass_new_direct = True
        for text in texts:
            self.assertTrue(await self.cue(text, ready=False), text)
        for text in ("来个 sticker 吧", "貼圖 please", "Send me a 表情包"):
            self.assertIn("索图", await self.cue(text), text)
            self.assertFalse(await self.cue(text, ready=False), text)
        self.incoming.bypass_interval = False
        self.assertFalse(await self.cue(texts[1], ready=False))
        self.incoming.direct = False
        self.assertFalse(await self.cue("来个 sticker 吧，哈哈"))
        self.assertFalse(await self.cue("Send me a sticker 😂😂"))

    async def test_language_filter(self):
        self.incoming.language_scope = "自选语言"
        self.incoming.languages = ["English"]
        self.assertIn("索图", await self.cue("Can you send me a sticker?"))
        for text in ("哈哈", "來張貼圖吧", "来个表情包", "来个 sticker 吧", "ｗｗｗ", "ㅎㅎㅎ", "好耶"):
            self.assertFalse(await self.cue(text), text)
        self.assertIn("接梗", await self.cue("😂"))
        self.assertIn("斗图", await self.cue("[emoji]"))
        self.incoming.languages = ["繁體中文"]
        self.assertIn("索图", await self.cue("唔該畀張貼圖我"))
        self.assertTrue(await self.cue("哈哈"))
        self.assertFalse(await self.cue("来个表情包"))
        self.assertFalse(await self.cue("绷不住了"))
        self.assertTrue(await self.cue("繃不住了"))
        self.incoming.languages = ["简体中文", "English"]
        self.assertTrue(await self.cue("来个 sticker 吧"))
        self.assertFalse(await self.cue("來張貼圖吧"))

    async def test_veto_precedes_typed_media_and_direct(self):
        await self.bot.observe_sticker(message=inbound())
        for scope in ("原有规则", "多语言", "自选语言"):
            self.incoming.language_scope = scope
            for text in (
                "別發圖",
                "no stickers",
                "Don’t send any stickers",
                "ｔｅｘｔ　ｏｎｌｙ",
                "スタンプ送らないで",
                "이모티콘 보내지 마",
                "来个表情包，never mind",
                "来个表情包，やっぱりやめて",
                "来个表情包，취소할게",
                "来个表情包，算喇",
                "I'm at the hospital",
                "有人過世了",
                "家族が亡くなった",
                "입원했어요",
            ):
                with self.subTest(scope=scope, text=text):
                    self.assertFalse(await self.cue(text + "😂😂"))
                    self.assertFalse(await self.cue(text, ready=False))
                    self.assertFalse(await self.run_history([*replies(3), picture(text=text)]))
                    seq = after()
                    seq[-4] = message(text)
                    self.assertFalse(await self.run_history(seq))
        self.assertTrue(await self.run_history([*replies(3), picture()]))

    async def test_extended_negatives(self):
        self.incoming.language_scope = "多语言"
        self.incoming.bypass_new_direct = True
        for text in (
            "w",
            "草",
            "www.example.test",
            "www.test 哈哈",
            "/lol",
            "fooLOL",
            "play LoL",
            "Can you tell me how to send a sticker?",
            "I sent you a sticker",
            "send a sticker to him",
            "‘send me a sticker’",
            "She said 'send me a sticker' 😂😂",
            "image_sticker.png",
            "スタンプラリー",
            "スタンプ送ったよ",
            "이모티콘 어떻게 보내?",
            "스티커 샀어",
            "don’t stop sending stickers",
            "he asked, 来个表情包",
            "これは真剣な話です😂😂",
            "Je suis malade 😂😂",
            "[图片：send me a sticker]",
            "[动图描述] hahaha",
            "`send me a sticker`",
            "```py\nprint('lol')",
            "[sticker]",
            "👩‍💻",
            "哈哈，不要 sticker",
        ):
            self.assertFalse(await self.cue(text), text)

    async def test_custom_literal_and_skip(self):
        self.incoming.extra_jokes = ["猫猫点头", "oh WOW", "[a-z]+", "(≧▽≦)"]
        for text in ("猫猫点头", "ＯＨ　wow", "[a-z]+", "(≧▽≦)"):
            self.assertIn("接梗", await self.cue(text), text)
            self.assertFalse(await self.cue(text, ready=False))
        for text in ("ohwow", "x", "猫猫点头了", "“猫猫点头”", "[图片：猫猫点头]"):
            self.assertFalse(await self.cue(text), text)
        self.incoming.skip_words = ["Ｏｈ"]
        self.assertFalse(await self.cue("oh wow"))
        self.incoming.extra_jokes = ["no stickers"]
        self.assertFalse(await self.cue("no stickers"))
        self.incoming.jokes = False
        self.assertFalse(await self.cue("猫猫点头"))

    async def test_follow_up_requires_positive_mood_and_unchanged_window(self):
        for tone in ("joking", "playful", "冗談", "調侃", "장난"):
            seq = after("ok", age=8, expression_intent={"tone": tone})
            self.incoming.language_scope = "原有规则"
            self.assertFalse(await self.run_history(seq))
            self.incoming.language_scope = "多语言"
            self.assertTrue(await self.run_history(seq), tone)
            self.assertFalse(await self.run_history(seq, tools=[ATTACH, QQ]))
            self.assertFalse(await self.run_history(after("ok", age=9, expression_intent={"tone": tone})))
        for tone in ("not joking", "不想调侃", "不是调侃", "冗談じゃない", "장난 아님", "no jokes", "真面目"):
            self.assertFalse(await self.run_history(after(expression_intent={"tone": tone})), tone)

    async def test_reaction_boundaries(self):
        self.incoming.language_scope = "多语言"
        for text in ("ｗｗｗ", "LOL!", "hahaha", "ㅋㅋㅋ", "ᄏᄏᄏ", "ㅎㅎㅎ", "🤣️🤣️", "笑噴了", "(≧▽≦)"):
            self.assertIn("接梗", await self.cue(text), text)
            self.assertFalse(await self.cue(text, ready=False))
        for text in ("ㅎㅎ", "ㅋ", "orz", ":)", "ww", "dog😂😂", "lollipop", "my_lol.xyz"):
            self.assertFalse(await self.cue(text), text)

    def test_new_config_validation_and_upgrade(self):
        old = {
            "plugin": {"enabled": False, "config_version": "1.3.0"},
            "incoming": {"skip_words": ["in class"], "direct": False},
            "policy": {"minutes": 0, "follow_up_seconds": 16, "replies": 6},
        }
        data = rebuild_plugin_config_data(self.bot.get_default_config(), old)
        cfg = plugin.Settings.model_validate(data)
        self.assertFalse(cfg.plugin.enabled)
        self.assertEqual(cfg.plugin.config_version, "1.4.0")
        self.assertEqual((cfg.policy.replies, cfg.policy.minutes, cfg.policy.follow_up_seconds), (6, 0, 16))
        self.assertEqual(cfg.incoming.skip_words, ["in class"])
        self.assertFalse(cfg.incoming.direct)
        self.assertFalse(cfg.incoming.bypass_new_direct)
        self.assertEqual(cfg.incoming.language_scope, "原有规则")
        for bad in (["a"], [""], ["a\nb"], ["猫\u200b猫"], ["x" * 33], ["LOL", "ｌｏｌ"], ["hi"] * 31):
            with self.assertRaises(ValidationError):
                plugin.Settings.model_validate({"incoming": {"extra_jokes": bad}})
        for bad in (
            {"language_scope": "自动猜"},
            {"language_scope": "自选语言", "languages": []},
            {"languages": ["bad"]},
        ):
            with self.assertRaises(ValidationError):
                plugin.Settings.model_validate({"incoming": bad})
        with self.assertRaises(ValidationError) as raised:
            plugin.Settings.model_validate({"incoming": {"extra_jokes": ["隐藏短语", "隐藏短语"]}})
        self.assertNotIn("隐藏短语", str(raised.exception))
        self.assertIn("第 2 项重复", str(raised.exception))
        self.incoming.languages = ["English", "简体中文", "English"]
        self.assertEqual(self.incoming.languages, ["简体中文", "English"])
        schema = self.bot.get_webui_config_schema()["sections"]["incoming"]["fields"]
        self.assertTrue(schema["languages"]["multiple"])
        self.assertEqual(schema["extra_jokes"]["max_items"], 30)
        self.assertEqual(len(schema["languages"]["choices"]), 5)

    async def test_parts_quotes_and_mixed_refusals(self):
        self.incoming.language_scope = "多语言"
        self.incoming.bypass_new_direct = True
        for left, right in [
            ("no", "stickers"),
            ("never", "mind"),
            ("do not", "send"),
            ("スタンプ", "いらない"),
            ("이모티콘", "보내지 마"),
            ("別", "發圖"),
        ]:
            msg = message("来个表情包，" + left)
            msg["parts"].append({"type": "text", "text": right})
            with self.subTest(left=left):
                self.assertFalse(await self.run_history([*replies(3), msg]))
                target = message("哈哈", "19")
                target["parts"][0]["text"] = target["parts"][0]["text"].replace(" user=", ' quote="12" user=')
                self.assertFalse(await self.run_history([*replies(3), msg, target]))
                own = after()
                own[-4] = msg
                self.assertFalse(await self.run_history(own))

        def quote(body, mid, ref):
            item = message(body, mid)
            item["parts"][0]["text"] = item["parts"][0]["text"].replace(" user=", f' quote="{ref}" user=')
            return item

        for ref in ["12", "12,12", "invalid", "13,14,14"]:
            self.assertFalse(await self.run_history([*replies(3), quote("哈哈", "12", ref)]))
        self.assertFalse(
            await self.run_history([*replies(3), quote("嘿", "11", "12"), quote("哈哈", "12", "11")])
        )
        self.assertFalse(
            await self.run_history(
                [*replies(3), message("no stickers", "1"), message("ok", "1"), quote("哈哈", "12", "1")]
            )
        )
        self.assertFalse(await self.run_history([quote("send me a sticker", "12", "11")]))
        self.assertTrue(await self.run_history([*replies(3), quote("send me a sticker", "12", "11")]))
        self.assertFalse(
            await self.run_history([*replies(3), message("X" * 4096 + "住院", "7"), message("哈哈")])
        )

    async def test_cancel_and_ambiguous_target(self):
        self.incoming.language_scope = "多语言"
        self.incoming.bypass_new_direct = True
        for suffix in (
            "stop",
            "Don't",
            "no",
            "just words",
            "stop please",
            "not now",
            "never mind",
            "やっぱりいいです",
            "やめて",
            "됐어",
            "그만",
            "취소",
            "算了",
            "不要了",
            "不用啦",
            "别",
            "不要",
            "不用",
            "发给小明",
            "give it to her",
            "to him",
            "他要的",
            "只發文字",
            "no more",
            "no more stickers",
            "please don't",
            "don't do it",
        ):
            with self.subTest(suffix=suffix):
                self.assertFalse(await self.cue("来个表情包，" + suffix))
        for msg in (
            "哈哈，no stickers",
            "别发贴图哈哈",
            "別發圖 [emoji]",
            "ㅋㅋㅋ 진지해",
            "text only 😂",
            "No more memes! [emoji]",
            "don't stop sending stickers 哈哈",
            "来个表情包，just kidding",
            "来个表情包，I'm serious",
            "哈哈，今天要去急诊",
            "哈哈，don't send it",
            "哈哈，別開玩笑",
        ):
            self.assertFalse(await self.cue(msg), msg)

    async def test_matching_respects_user_boundaries(self):
        self.incoming.language_scope = "多语言"
        self.incoming.bypass_new_direct = True
        for msg in [
            "来张特别的表情包",
            "来张别的表情包",
            "我特别喜欢，来个表情包",
            "来个表情包，给我看看",
            "能不能发个表情包",
            "给我发张表情包",
            "send a sticker to me",
            "Send me a sticker, please",
        ]:
            with self.subTest(msg=msg):
                self.assertTrue(await self.cue(msg), msg)
        self.assertFalse(await self.cue("来个表情包，给别人"))
        for text in (
            "'send me a sticker'",
            "‘来个表情包’",
            "「来个表情包」",
            "[动图描述]来个表情包",
            "『哈哈』",
            "https://example.test/哈哈",
            "www.example.org 哈哈",
            "[图片：send a sticker]",
        ):
            self.assertFalse(await self.cue(text), text)
        self.incoming.extra_jokes = ["/lol", "/word", "!echo", ">quote", "猫猫"]
        for text in ("/lol", "/word", "!echo", ">quote"):
            self.assertFalse(await self.cue(text), text)

    async def test_preview_language_switch_and_pause(self):
        self.incoming.language_scope = "自选语言"
        self.incoming.languages = ["한국어"]
        self.incoming.extra_jokes = ["不显示我"]
        await self.bot.on_config_widget_action("preview")
        states = await self.bot.get_config_widget_state()
        self.assertIn("自选语言 1 种", states["summary"].text)
        self.assertIn("自定义短句 1 条", states["summary"].text)
        self.assertNotIn("不显示我", states["summary"].text + states["example"].text)
        self.assertIn("이모티콘 보내줘」→ 提醒", states["example"].text)
        self.assertIn("이모티콘 보내줘」→ 跳过", states["example"].text)
        self.assertIn("已撤回请求", states["example"].text)
        await self.bot.on_config_widget_action("pause")
        await self.bot.on_config_widget_action("preview")
        states = await self.bot.get_config_widget_state()
        self.assertTrue(states["preview"].disabled)
        self.assertFalse(states["example"].visible)
        await self.bot.on_config_widget_action("resume")
        await self.bot.on_config_update("self", self.bot.get_default_config(), "1.4.0")
        states = await self.bot.get_config_widget_state()
        self.assertFalse(states["example"].visible)
        self.assertFalse(states["preview"].disabled)
        self.assertIn("识别范围 · 原有规则", states["summary"].text)

    async def test_template_is_distinct_from_language_and_requires_exact_identity(self):
        supported = compat.ACTION_DIGESTS
        self.assertEqual(len(supported), 4)
        self.assertCountEqual(supported.values(), ["ja-JP", "en-US"] * 2)
        for locale in ("en-US", "ja-JP"):
            template = "ordinary action fixture\n" + locale
            signature = sha256(template.encode()).hexdigest()
            # Actual release texts are tested separately against the host wheels.
            with patch.dict(supported, {signature: locale}):
                self.incoming.language_scope = "原有规则"
                self.assertFalse(await self.cue("来个表情包", template=template))
                self.incoming.language_scope = "自选语言"
                self.incoming.languages = ["简体中文"]
                self.assertFalse(await self.cue("Send me a sticker.", template=template))
                self.assertFalse(await self.cue("来个表情包", template=template + " custom"))
                for compact in [True, False]:
                    self.bot.config.compatibility.compact_hints = compact
                    for mode in ("省 Token", "均衡", "准确优先"):
                        self.bot.config.policy.mode = mode
                        for tools, marker in (
                            (NATIVE, "send_emoji"),
                            ([ATTACH, QQ], "reply.attach_emoji"),
                            ([GRID, QQ, tool("show_emoji_list")], "show_emoji_list"),
                            ([REPLY, QQ, tool("select_emoji", emotion_hint={})], "emotion_hint"),
                            ([REPLY, QQ, tool("select_emoji_with_text", emotion_hint={})], "emotion_hint"),
                        ):
                            original = template.replace("\n", "\r\n") + " "
                            text = await self.cue("来张「独特标签」表情包", tools=tools, template=original)
                            self.assertTrue(text.startswith(original + "\n"))
                            self.assertNotIn("独特标签", text)
                            self.assertIn(marker, text)
                            self.assertIn("sticker" if locale == "en-US" else "スタンプ", text)
                        follow = await self.run_history(after(), template=template)
                        self.assertIn("msg_id", follow)
                        self.assertFalse(
                            await self.run_history(after(), tools=[ATTACH, QQ], template=template)
                        )
        self.assertEqual(len(supported), 4)

    async def test_refusals_with_marker_or_caption(self):
        replies_off = (
            "唔使啦",
            "請只用文字",
            "words only",
            "not funny",
            "please stop",
            "そういうのやめて",
            "送らなくていいよ",
            "이젠 그만",
            "아 됐어",
            "别配图",
            "取消",
            "不用啦",
            "stop 发图",
        )
        self.incoming.language_scope = "多语言"
        await self.bot.observe_sticker(message=inbound())
        for refusal in replies_off:
            for text in [refusal + " 哈哈", "来个表情包，" + refusal, "[emoji] " + refusal]:
                self.assertFalse(await self.cue(text), text)
            self.assertFalse(await self.run_history([*replies(3), picture(text=refusal)]))
        for text in ["来个表情包，给小张", "哈哈，我说的是“来张表情包”这句"]:
            self.assertFalse(await self.cue(text), text)
