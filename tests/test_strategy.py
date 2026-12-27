"""策略、入站类型和安全回退的独立离线测试。"""

import unittest
from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch

from maibot_sdk.config import rebuild_plugin_config_data
from pydantic import ValidationError
from test_sticker_cue import (
    ATTACH,
    GRID,
    NATIVE,
    NOW,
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


def inbound(mid="42", sid="room-a", *types, **fields):
    return {
        "message_id": mid,
        "session_id": sid,
        "platform": "qq",
        "is_emoji": False,
        "raw_message": [
            {"type": t, "data": "fixture-only", "binary_data_base64": "fixture-image"}
            for t in types or ("emoji",)
        ],
        **fields,
    }


def picture(mid="42", text=""):
    msg = message("", mid)
    msg["parts"].append({"type": "image", "image_format": "jpeg", "image_base64": "AA=="})
    if text:
        msg["parts"].append({"type": "text", "text": text})
    return msg


class StrategyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = plugin.create_plugin()
        self.bot.set_plugin_config(self.bot.get_default_config())
        self.cfg = self.bot.config
        await self.bot.on_load()

    async def asyncTearDown(self):
        await self.bot.on_unload()
        self.assertFalse(self.bot._stickers._recent)

    async def cue(self, latest, *, history=None, sid="room-a", tools=NATIVE):
        seq = [SYSTEM, *(replies(3) if history is None else history), latest, user(compat.FINAL)]
        frozen = deepcopy(seq)
        req = {
            "items": seq,
            "tool_definitions": tools,
            "session_id": sid,
            "item_schema_version": 1,
            "built_message_count": len(seq),
        }
        response = await self.bot.suggest_sticker(**req)
        self.assertEqual(seq, frozen)
        if not response:
            return ""
        new = response["modified_kwargs"]
        self.assertEqual(new["items"][:-1], seq[:-1])
        self.assertEqual(new["tool_definitions"], tools)
        return new["items"][-1]["parts"][0]["text"]

    async def test_confirmed_sticker_is_never_a_free_request(self):
        frame = inbound()
        before = deepcopy(frame)
        self.assertEqual(await self.bot.observe_sticker(message=frame), {})
        self.assertEqual(frame, before)
        self.assertFalse(await self.cue(picture(), history=[]))
        self.assertFalse(await self.cue(picture(), history=[result("send_emoji", age=10), *replies(4)]))
        self.assertIn("斗图", await self.cue(picture()))
        self.assertFalse(await self.cue(picture(), sid="room-b"))
        self.assertFalse(await self.cue(picture("43")))
        self.assertFalse(await self.cue(message("普通消息", "42")))
        self.assertNotIn("room-a", repr(self.bot._stickers._recent))
        self.assertNotIn("fixture", repr(self.bot._stickers._recent))

    async def test_media_ambiguity_and_unknown_payloads(self):
        for data in (
            inbound("42", "room-a", "image", is_emoji=True),
            inbound("42", "room-a", "emoji", "image"),
            inbound("42", "room-a", "forward"),
            inbound("42", "room-a", "emoji", "unknown"),
            inbound(is_picture=True),
            inbound(platform="telegram"),
            inbound(is_notify=True),
            inbound(is_command=True),
            inbound(sid=""),
            inbound(mid=""),
            inbound(raw_message=[None]),
            inbound(raw_message=[{"type": []}]),
            inbound(raw_message={}),
            {},
            None,
        ):
            self.assertEqual(await self.bot.observe_sticker(message=data), {})
            self.assertFalse(await self.cue(picture()))
        await self.bot.observe_sticker(message=inbound())
        await self.bot.observe_sticker(message=inbound("42", "room-a", "image"))
        self.assertFalse(await self.cue(picture()))

    async def test_media_expiration_pause_and_settings(self):
        with patch.object(plugin, "monotonic", return_value=0):
            await self.bot.observe_sticker(message=inbound())
        with patch.object(plugin, "monotonic", return_value=180):
            self.assertFalse(await self.cue(picture()))
        await self.bot.observe_sticker(message=inbound())
        await self.bot.on_config_widget_action("pause")
        await self.bot.observe_sticker(message=inbound())
        await self.bot.on_config_widget_action("resume")
        self.assertFalse(await self.cue(picture()))
        await self.bot.observe_sticker(message=inbound())
        await self.bot.on_config_update("self", self.bot.get_default_config(), "1.3.0")
        self.assertFalse(await self.cue(picture()))
        self.bot.config.incoming.stickers = False
        await self.bot.observe_sticker(message=inbound())
        self.assertFalse(await self.cue(picture()))
        self.assertFalse(self.bot._stickers._recent)

    async def test_media_capacity_and_route_isolation(self):
        m = self.bot._stickers
        for i in range(m.CAPACITY + 1):
            await self.bot.observe_sticker(message=inbound(str(i)))
        self.assertEqual(len(m._recent), m.CAPACITY)
        self.assertFalse(await self.cue(picture("0")))
        self.assertIn("斗图", await self.cue(picture("42")))
        self.assertFalse(await self.cue(picture("42"), tools=[REPLY, QQ]))

    async def test_animated_captions_and_exclusions(self):
        caption = "[动图] GIF 10 帧 " + ("开心猫猫" * 25) + "，来个表情包"
        self.assertFalse(await self.cue(picture(text=caption)))
        await self.bot.observe_sticker(message=inbound("42", "room-a", "emoji", "text"))
        self.assertFalse(await self.cue(picture(text=caption), history=[]))
        self.assertIn("斗图", await self.cue(picture(text=caption)))
        self.assertFalse(await self.cue(picture(text=caption + " 别发图")))
        self.cfg.incoming.skip_words = ["猫猫"]
        self.assertFalse(await self.cue(picture(text=caption)))

    async def test_refusals_and_quoted_or_reported_speech(self):
        for text in (
            "能不能别发表情包",
            "不要再斗图啦哈哈",
            "笑死，怎么把表情包关了",
            "你发的表情包真可爱",
            "为什么给我发表情包",
            "我发现一张表情包",
            "他问我怎么发表情包",
            "他说「来个表情包」",
            "[图片：来点表情包]",
            "【合并转发消息：哈哈】",
            "哈哈，别发图片",
            "[图片] 图上写着笑死",
            "哈哈 只想打字",
            "发过表情包了吗",
            "肚子疼得受伤了哈哈",
            "哈希碰撞",
            "我很着急了",
        ):
            self.assertFalse(await self.cue(message(text)), text)
        for text in ("能不能给我发一张表情包", "可不可以来个表情包", "表情包来一张", "来 个 表 情 包"):
            self.assertIn("索图", await self.cue(message(text), history=[]), text)

    async def test_direct_requests_with_a_purpose_or_a_quoted_adjective(self):
        for text in (
            "我想要一张表情包",
            "我想看看可爱表情包",
            "给我发个特别搞笑的表情包",
            "配张表情包呗",
            "给我发张表情包让我看看你的心情",
            "贴个表情包表达一下你现在的心情吧",
            "请用表情包回复我",
            "能不能用一张表情包表达你的感受？",
            "开一张委屈表情包让我看看",
            "发个「开心」表情包",
            "你放张表情包看看",
            "秀一下你的表情包",
            "给我来一张表情包看看呗",
            "发个表情包给我瞧瞧",
            "愿不愿意发个大猫表情包给我",
            "给我发个表情包就好",
            "整张表情包表示一下",
            "用个表情包回我吧",
        ):
            self.assertIn("索图", await self.cue(message(text), history=[]), text)
        self.cfg.incoming.bypass_interval = False
        self.assertFalse(await self.cue(message("用表情包回我吧"), history=[]))

    async def test_discussing_sending_is_not_a_request(self):
        for text in (
            "我想给你发个表情包",
            "我能给你发个表情包吗",
            "我让他给我发个表情包",
            "发表情包是我的习惯",
            "发张表情包能有多难",
            "你发个表情包就跑了",
            "你上次发的那个大笑表情包",
            "你发个表情包都要这么久吗",
            "不要用表情包回复我",
            "她问：发个表情包吗",
            "按这个按钮发送表情包",
            "点开一个表情包",
            "打开表情包",
            "用表情包回复的设置",
            "我不是让你发表情包",
            "你别再秀你的表情包",
            "为什么要用表情包表达心情",
            "给我关掉表情包",
            "给表情包",
            "你能发语音和表情包吗",
            "发送失败的表情包",
            "分享一下怎么发表情包",
            "用文字，不用表情包，哈哈",
            "你发那张表情包太可爱了",
            "发个表情包给别人看看",
            "发完表情包",
            "你会发表情包吗",
            "我同学说：发张表情包",
            "他叫我，发张表情包",
            "我说过：发张表情包",
            "别发特别搞笑的表情包",
        ):
            self.assertFalse(await self.cue(message(text)), text)

    async def test_jokes_and_stickers_use_different_switches(self):
        for text in ("[笑哭]", "[偷笑][捂脸]", "hhh", "23333", "笑不活了", "🤣🤣"):
            self.assertIn("接梗", await self.cue(message(text)), text)
        for text in (
            "[图片]",
            "[文件]",
            "[生气]",
            "[哭]",
            "这个笑话不合适[捂脸]",
            "http://example.invalid/hhh",
        ):
            self.assertFalse(await self.cue(message(text)), text)
        self.cfg.incoming.jokes = False
        self.assertFalse(await self.cue(message("[笑哭]")))
        self.assertIn("斗图", await self.cue(message("敢不敢斗图")))
        self.assertIn("斗图", await self.cue(message("[消息类型]表情包")))
        self.assertIn("斗图", await self.cue(message("[emoji]")))

    async def test_distress_is_bounded_and_explicit_quotes_take_priority(self):
        prior = message("刚有家人住院", "1")
        old = message("别给我发图", "2")
        current = message("哈哈")
        hist = [*replies(3), prior]
        self.assertFalse(await self.cue(current, history=hist))
        prior["meta"]["timestamp"] = (NOW - timedelta(seconds=121)).isoformat()
        self.assertIn("接梗", await self.cue(current, history=hist))
        current["parts"][0]["text"] = current["parts"][0]["text"].replace(" user=", ' quote="2" user=')
        self.assertFalse(await self.cue(current, history=[*hist, old]))
        self.assertIn("接梗", await self.cue(current, history=hist))

    async def test_negative_humor_intent_does_not_authorize_follow_up(self):
        for tone in ("不要开玩笑", "不宜调侃", "别玩梗", "不适合打趣"):
            seq = after(expression_intent={"tone": tone})
            self.assertFalse(await self.cue(seq[-1], history=seq[:-1]))

    async def test_mode_has_no_extra_tool_or_cooldown_changes(self):
        for tools, token in [
            (NATIVE, "send_emoji"),
            ([ATTACH, QQ], "attach_emoji"),
            ([GRID, QQ, tool("show_emoji_list")], "show_emoji_list"),
            ([REPLY, QQ, tool("select_emoji", emotion_hint={})], "emotion_hint"),
            ([REPLY, QQ, tool("select_emoji_with_text", emotion_hint={})], "emotion_hint"),
        ]:
            values = []
            for mode in ("省 Token", "均衡", "准确优先"):
                self.cfg.policy.mode = mode
                self.assertFalse(await self.cue(message("哈哈"), tools=tools, history=replies(2)))
                text = await self.cue(message("来个表情包"), tools=tools, history=[])
                self.assertIn(token, text)
                self.assertNotIn("来个表情包", text)
                values.append(len(text))
            self.assertEqual(sorted(set(values)), values)
        self.cfg.compatibility.compact_hints = False
        legacy = await self.cue(message("来个表情包"))
        self.cfg.policy.mode = "省 Token"
        self.assertEqual(legacy, await self.cue(message("来个表情包")))

    async def test_migration_and_manual_override(self):
        for fixed in ("最近 6 条", "最近 12 条", "完整上下文"):
            data = rebuild_plugin_config_data(
                self.bot.get_default_config(),
                {
                    "plugin": {"config_version": "1.2.0", "enabled": True},
                    "policy": {"minutes": 33, "replies": 5},
                    "compatibility": {"selection_history": fixed, "compact_hints": False},
                },
            )
            await self.bot.on_config_update("self", data, "1.3.0")
            self.assertEqual(self.bot.config.policy.mode, "均衡")
            self.assertEqual(self.bot.config.policy.minutes, 33)
            self.assertEqual(self.bot.config.compatibility.selection_history, fixed)
            self.assertFalse(self.bot.config.compatibility.compact_hints)
            self.assertIn("原版提醒", (await self.bot.get_config_widget_state())["summary"].text)
        with self.assertRaises(ValidationError):
            self.bot.config.policy.mode = "不支持"
