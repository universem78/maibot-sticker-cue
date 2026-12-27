"""从宿主 Hook 与配置页验证边界，不依赖在线账号。"""

import unittest
from copy import deepcopy

from test_selection import batch, chat, decision, history
from test_sticker_cue import (
    NATIVE,
    SYSTEM,
    after,
    call,
    compat,
    message,
    plugin,
    replies,
    result,
    user,
)
from test_strategy import inbound, picture


class DecisionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = plugin.create_plugin()
        self.bot.set_plugin_config(self.bot.get_default_config())
        self.cfg = self.bot.config
        await self.bot.on_load()

    async def asyncTearDown(self):
        await self.bot.on_unload()

    async def hook(self, *hist, sid="room-a", tools=NATIVE, **kw):
        items = [SYSTEM, *hist, user(compat.FINAL)]
        data = {
            "items": items,
            "item_schema_version": 1,
            "session_id": sid,
            "tool_definitions": tools,
            "built_message_count": len(items),
            **kw,
        }
        before = deepcopy(data)
        out = await self.bot.suggest_sticker(**data)
        self.assertEqual(data, before)
        if not out:
            return ""
        return out["modified_kwargs"]["items"][-1]["parts"][0]["text"]

    async def status(self):
        return (await self.bot.get_config_widget_state())["summary"].text.splitlines()[1]

    async def test_caption_never_upgrades_an_intro_to_a_request(self):
        for marker in ("[动图]", "[动图描述]", "[图片描述]", "[图片]", "[视频描述]"):
            for text in ("来个表情包", "哈哈哈", "斗图", "[emoji]", "Send me a sticker."):
                with self.subTest(marker=marker, text=text):
                    body = f"看看这个 {marker} 5 帧；画面：{text}"
                    self.assertFalse(await self.hook(message(body)))
                    self.assertFalse(await self.hook(*replies(3), message(body)))
        self.assertTrue(await self.hook(message("来个表情包 [动图] 画面：小猫")))
        self.assertFalse(await self.hook(message("来个表情包 [动图] 画面：别发图")))
        self.assertIn("接梗", await self.hook(*replies(3), message("哈哈 [图片描述] 画面：来个表情包")))
        self.assertTrue(await self.hook(message("[表情包：熊猫]来张表情包")))

    async def test_split_captions_respect_media_and_cooldown(self):
        self.cfg.incoming.language_scope = "多语言"
        self.cfg.incoming.bypass_new_direct = True
        await self.bot.observe_sticker(message=inbound())
        real = picture(text="[动图] GIF；画面：来个表情包")
        real["parts"][0]["text"] += "看这个"
        self.assertFalse(await self.hook(real))
        self.assertIn("斗图", await self.hook(*replies(3), real))
        self.assertFalse(await self.hook(*replies(3), real, sid="other"))
        self.cfg.incoming.stickers = False
        self.assertFalse(await self.hook(*replies(3), real))
        self.cfg.incoming.stickers = True
        real["parts"][-1]["text"] += "，no stickers"
        self.assertFalse(await self.hook(*replies(3), real))

    async def test_own_stop_does_not_get_a_follow_up_even_if_tone_was_playful(self):
        for line in ["不要", "stop", "됐어", "唔使啦", "不用", "やっぱりいい", "no", "别"]:
            with self.subTest(line=line):
                self.assertFalse(await self.hook(*after(line)))
                self.assertFalse(await self.hook(*after(line), message("嘿", "14", True)))
                self.assertFalse(await self.hook(*after("嘿"), message(line, "14", True)))
        self.assertFalse(await self.hook(*after("never"), message("mind", "14", True)))
        self.assertTrue(await self.hook(*after("好家伙")))
        self.assertTrue(await self.hook(*after("no problem")))
        self.assertFalse(await self.hook(*after("嘿", session_id="other")))

    async def test_own_quote_in_follow_up_also_must_be_safe(self):
        hist = after()
        hist[-1]["parts"][0]["text"] = hist[-1]["parts"][0]["text"].replace(" user=", ' quote="8" user=')
        self.assertFalse(await self.hook(message("no stickers", "8"), *hist))
        self.assertTrue(await self.hook(message("好哦", "8"), *hist))

    async def test_one_previous_attempt_not_reused_after_other_dialogue(self):
        self.cfg.policy.minutes = 0
        self.cfg.policy.replies = 1
        for kind in ("send_emoji", "select_emoji", "select_emoji_with_text", "reply"):
            invocation = call(attach_emoji=1)
            invocation["tool_call"].update(func_name=kind, call_id="prior")
            attempt = [invocation, result(kind, call_id="prior", ok=False), result(call_id="newer")]
            for phrase in ("哈哈", "斗图", "来个表情包"):
                with self.subTest(kind=kind, phrase=phrase):
                    original = message(phrase, "12")
                    self.assertFalse(await self.hook(original, *attempt, message(phrase, "12")))
                    self.assertTrue(await self.hook(original, *attempt, message(phrase, "99")))
                    if phrase != "来个表情包":
                        self.assertTrue(await self.hook(*attempt, message(phrase, "12")))
            self.assertFalse(await self.hook(message(), *attempt, *after("嘿")))
            self.assertTrue(await self.hook(*attempt, *after("嘿")))
            self.assertTrue(await self.hook(*after("嘿"), sid="unrelated"))

    async def test_foreign_selection_and_unknown_parameters_do_not_trim(self):
        for extras in ({"session_id": "other"}, {"plugin_options": {"example": True}}, {"new_key": 0}):
            await self.hook(chat(14), sid="chat-only")
            chosen = decision()
            chosen["tool_call"]["args"].update(extras)
            await self.bot.observe_choice(
                session_id="chat-only", item_schema_version=1, built_message_count=3, output_items=[chosen]
            )
            with self.subTest(extra=extras):
                self.assertFalse(await self.bot.suggest_sticker(**batch(history())))
                self.assertFalse(self.bot._selection._plans)

    async def test_latest_status_explains_only_a_bounded_result(self):
        self.assertFalse(await self.hook(*replies(2), message("哈哈")))
        self.assertIn("还差 1 次回复", await self.status())
        self.assertFalse(await self.hook(result("send_emoji", age=599), *replies(3), message("哈哈")))
        self.assertIn("间隔未满", await self.status())
        self.assertFalse(await self.hook(result("send_emoji", age=599), *replies(1), message("哈哈")))
        self.assertIn("还差 2 次回复", await self.status())
        self.assertIn("间隔未满", await self.status())
        self.assertTrue(await self.hook(result("send_emoji", age=600), *replies(3), message("哈哈")))
        self.assertIn("已建议配图", await self.status())
        self.assertIn("接梗", await self.status())
        self.cfg.incoming.stickers = False
        self.assertFalse(await self.hook(*replies(3), message("斗图")))
        self.assertIn("斗图已关闭", await self.status())
        self.assertFalse(
            await self.hook(*replies(3), message("hidden phrase 住院了 哈哈", "778899"), sid="hidden-room")
        )
        text = await self.status()
        for private in ("hidden", "phrase", "住院", "778899", "严肃", "测试"):
            self.assertNotIn(private, text)
        await self.bot.on_config_widget_action("preview")
        self.assertEqual(await self.status(), text)
        await self.bot.on_config_widget_action("dismiss")
        self.assertEqual(await self.status(), text)

    async def test_status_does_not_overwrite_recent_round_for_a_subtask(self):
        await self.hook(*replies(1), message("哈哈"))
        status = await self.status()
        self.assertFalse(await self.hook(message("来个表情包"), request_kind="foreign"))
        self.assertEqual(await self.status(), status)

    async def test_preview_matches_selected_language_and_eligibility(self):
        self.cfg.incoming.language_scope = "自选语言"
        for value, word in [
            ("English", "LOL"),
            ("日本語", "笑った"),
            ("한국어", "ㅋㅋㅋ"),
            ("繁體中文", "鬥圖"),
        ]:
            self.cfg.incoming.languages = [value]
            await self.bot.on_config_widget_action("preview")
            raw = (await self.bot.get_config_widget_state())["example"].text
            self.assertEqual(raw.count("→"), 9)
            self.assertIn(word, raw)
            self.assertIn("提醒 · 接梗", raw)
            self.assertIn("提醒 · 斗图", raw)
            self.assertIn("还差 3 次回复", raw)
            await self.bot.on_config_widget_action("dismiss")

    async def test_preview_checks_time_with_enough_replies(self):
        self.cfg.policy.replies = 20
        for minutes, expected in [(10, "跳过 · 间隔未满"), (0, "提醒 · 接梗")]:
            self.cfg.policy.minutes = minutes
            await self.bot.on_config_widget_action("preview")
            raw = (await self.bot.get_config_widget_state())["example"].text
            self.assertIn("刚发过图「哈哈哈」→ " + expected, raw)
            self.assertEqual(raw.count("未开启此语言"), 1)
            await self.bot.on_config_widget_action("dismiss")

    async def test_short_stop_boundaries_are_preserved_with_media(self):
        self.cfg.incoming.language_scope = "多语言"
        for text in (
            "no",
            "stop",
            "No.",
            "stop.",
            "不要．",
            "不用.",
            "됐어",
            "ㅋㅋㅋ 그만",
            "先别",
            "先別了",
            "还是不发了",
            "哈哈 不用",
            "LOL stop",
            "哈哈，stop",
            "哈哈\nstop",
            "haha don't.",
        ):
            with self.subTest(text=text):
                self.assertFalse(await self.hook(message("来个表情包，" + text)))
                self.assertFalse(await self.hook(*after(text)))
                self.assertFalse(
                    await self.hook(*replies(3), message("哈哈，" + text + " [动图] GIF；画面：猫"))
                )
                self.assertFalse(await self.hook(*replies(3), message("[emoji] " + text)))
        for text in (
            "no problem",
            "stop by",
            "nonstop",
            "nobody",
            "no worries",
            "不用谢",
            "别的",
            "不要紧",
            "그래도 괜찮아",
            "这是另一个笑话",
        ):
            with self.subTest(control=text):
                self.assertTrue(await self.hook(*after(text)))
                self.assertTrue(await self.hook(*replies(3), message("哈哈，" + text + " [动图] 画面：猫")))
                self.assertTrue(await self.hook(*replies(3), message("哈哈，" + text + " [图片] 画面：猫")))
        for text in (
            "哈哈，不要紧跟着发图",
            "哈哈，不用谢 [动图] 画面：别发图",
            "哈哈，no problem [图片] no stickers",
        ):
            self.assertFalse(await self.hook(*replies(3), message(text)))
        self.cfg.incoming.skip_words = ["不用谢", "no problem"]
        for text in self.cfg.incoming.skip_words:
            self.assertFalse(await self.hook(*replies(3), message("哈哈，" + text + " [图片] 画面：猫")))

    async def test_only_user_text_can_trigger_with_other_open_captions(self):
        self.cfg.incoming.language_scope = "多语言"
        for marker in (
            "[视频]",
            "【动图】",
            "［图片］",
            "[动画描述]",
            "【圖片描述】",
            "[動画説明]",
            "[動畫說明]",
            "[照片]",
        ):
            with self.subTest(marker=marker):
                self.assertFalse(
                    await self.hook(*replies(3), message("看看这个" + marker + "画面：来个表情包"))
                )
                self.assertTrue(await self.hook(message("来个表情包" + marker + "画面：猫")))
                self.assertFalse(await self.hook(message("来个表情包" + marker + "画面：别发图")))
        for text in ["[表情包：猫] 来个表情包", "[图片：猫] 来个表情包", "【图片：猫】来个表情包"]:
            self.assertTrue(await self.hook(message(text)))
