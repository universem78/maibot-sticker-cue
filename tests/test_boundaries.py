"""容易误触发的合成输入。每个用例都走实际 Hook，不向外发消息。"""

import unittest
from copy import deepcopy

from test_selection import batch, chat, decision, history
from test_sticker_cue import (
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


class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = plugin.create_plugin()
        self.bot.set_plugin_config(self.bot.get_default_config())
        await self.bot.on_load()
        self.config = self.bot.config

    async def asyncTearDown(self):
        await self.bot.on_unload()

    async def hook(self, *items, **overrides):
        seq = [SYSTEM, *items, user(compat.FINAL)]
        data = {
            "items": seq,
            "session_id": "chat-only",
            "item_schema_version": 1,
            "built_message_count": len(seq),
            "tool_definitions": NATIVE,
            **overrides,
        }
        copy = deepcopy(data)
        result = await self.bot.suggest_sticker(**data)
        self.assertEqual(data, copy)
        return result

    async def test_cancelling_even_an_explicit_request(self):
        for text in (
            "来个表情包，不用了",
            "发个表情包？开玩笑的，别真的发",
            "给我发个表情包，算了不用发了",
            "发个表情包，先等等",
            "来个表情包，我撤回这句话",
            "发个表情包，开玩笑的",
            "哈哈，别发 emoji 啦",
            "哈哈，别配ＥＭＯＪＩ",
            "笑死，先别发",
            "好耶！只回纯文本",
            "哈哈，就发文字",
            "哈哈，谢绝图片",
            "哈哈，别发贴纸",
            "不要给我发那个刚刚收藏的搞笑表情包，哈哈",
        ):
            with self.subTest(text=text):
                self.assertFalse(await self.hook(*replies(3), message(text)))

    async def test_requests_that_still_mean_yes(self):
        for text in (
            "来个表情包吧",
            "可以发个表情包吗",
            "能不能发一张特别开心的表情包",
            "我想要一张不一样的表情包",
            "再来一张别的表情包",
            "快给我发张可爱的表情包！",
            "拜托，发个「开心」表情包",
        ):
            with self.subTest(text=text):
                self.assertTrue(await self.hook(message(text)))
        for text in ("哈哈", "斗图", "好耶", "[捂脸]"):
            with self.subTest(text=text):
                self.assertFalse(await self.hook(message(text)))
                self.assertTrue(await self.hook(*replies(3), message(text)))

    async def test_quoted_or_described_requests_cannot_bypass_the_interval(self):
        for text in (
            "[动画表情：来个表情包！]",
            "【动画表情：哈哈，发个表情包！】",
            "[图片描述：哈哈，发个表情包！]",
            "[表情包：来个表情包！]",
            "你说的那句：发个表情包",
            "上一句：来个表情包",
            "「刚才说，来个表情包！",
            "『刚才说，来个表情包！",
            "‘看到一句，来个表情包！’",
            '"测试，来个表情包！',
        ):
            with self.subTest(text=text):
                self.assertFalse(await self.hook(message(text)))
        self.assertTrue(await self.hook(message("[表情包：开心] 发个表情包")))

    async def test_custom_skip_words_use_the_same_normalization_as_messages(self):
        self.config.incoming.skip_words = [" 会议 ", " HotFix ", " \u200b "]
        for text in ("开会 议，哈哈", "ＨＯＴＦＩＸ，来个表情包", "hot\u200bFix 哈哈"):
            with self.subTest(text=text):
                self.assertFalse(await self.hook(*replies(3), message(text)))
        self.assertTrue(await self.hook(message("来个表情包")))
        self.assertFalse(await self.hook(*after("哈，HOT\u200bFIX")))

    async def test_quoted_refusals_protect_follow_up_and_regular_chat(self):
        prior = message("哈哈，别发 emoji", "11")
        current = message("哈哈", "12")
        current["parts"][0]["text"] = current["parts"][0]["text"].replace(" user=", ' quote="11" user=')
        self.assertFalse(await self.hook(*replies(3), prior, current))
        seq = after()
        seq[-4] = current
        self.assertFalse(await self.hook(prior, *seq))

    async def test_visible_nested_quote_and_repeated_reply_result(self):
        prior = message("不要发图", "1")
        middle = chat(2, quote="1")
        current = chat(3, quote="2")
        current["parts"][0]["text"] += "，哈哈"
        self.assertFalse(await self.hook(*replies(3), prior, middle, current))
        self.assertTrue(await self.hook(*replies(3), middle, current))
        repeated = result(call_id="twice")
        self.assertFalse(await self.hook(result(), repeated, deepcopy(repeated), message()))
        self.assertTrue(await self.hook(*replies(3), message()))

    async def test_foreign_requests_and_ambiguous_tool_definitions_are_unchanged(self):
        target = message("来个表情包")
        for kind in ("emotion", "replyer", "focus", "custom"):
            with self.subTest(kind=kind):
                self.assertFalse(await self.hook(target, request_kind=kind))
        self.assertTrue(await self.hook(target, request_kind="planner"))
        for tools in (
            [*NATIVE, tool("reply", session_id={})],
            [tool("reply", session_id={}), *NATIVE],
            [*NATIVE, tool("send_emoji", some_other_id={})],
            [REPLY, QQ, tool("select_emoji", session_id={}, emotion_hint={})],
            [GRID, QQ, tool("show_emoji_list", session_id={})],
        ):
            with self.subTest(tools=tools):
                self.assertFalse(await self.hook(target, tool_definitions=tools))

    async def test_mismatched_latest_message_prevents_history_trimming(self):
        await self.hook(chat(14))
        await self.bot.observe_choice(
            session_id="chat-only",
            built_message_count=3,
            item_schema_version=1,
            output_items=[decision("12")],
        )
        hist = history()
        hist[-1] = chat(99)
        hist[-1]["meta"]["item_id"] = "source-14"
        self.assertFalse(await self.bot.suggest_sticker(**batch(hist)))

    async def test_unknown_or_incomplete_calls_cannot_enable_trimming(self):
        for key in ("call_id", "args"):
            with self.subTest(key=key):
                await self.hook(chat(14))
                choice = decision()
                del choice["tool_call"][key]
                await self.bot.observe_choice(
                    session_id="chat-only",
                    built_message_count=3,
                    item_schema_version=1,
                    output_items=[choice],
                )
                self.assertFalse(await self.bot.suggest_sticker(**batch(history())))

    async def test_custom_reply_extensions_keep_full_context(self):
        for args in ({"session_id": "elsewhere"}, {"plugin_options": {"other": True}}):
            with self.subTest(args=args):
                await self.hook(chat(14))
                await self.bot.observe_choice(
                    session_id="chat-only",
                    built_message_count=3,
                    item_schema_version=1,
                    output_items=[decision()],
                )
                call = decision("2", "reply")
                call["tool_call"]["args"].update(args)
                self.assertFalse(await self.bot.suggest_sticker(**batch([call, result(), *history()])))


if __name__ == "__main__":
    unittest.main()
