"""模拟本地三步协议，不加载任何账号、图库或模型。"""

import sys
import unittest
from copy import deepcopy
from unittest.mock import patch

from test_sticker_cue import (
    NATIVE,
    REPLY,
    SEND,
    SYSTEM,
    compat,
    message,
    plugin,
    result,
    tool,
    user,
)

selection = sys.modules[plugin.__name__ + ".selection"]
SYSTEM_TEXT = selection.SYSTEM.format(rows=5, cols=5, n=25)


def chat(n, quote="", photo=False, self_msg=False):
    item = message("测试消息", str(n), self_msg)
    item["meta"]["item_id"] = "source-" + str(n)
    if quote:
        part = item["parts"][0]
        part["text"] = part["text"].replace(" user=", ' quote="' + quote + '" user=')
    if photo:
        item["parts"].append({"type": "image", "image_base64": "AA==", "image_format": "jpeg"})
    return item


def history():
    return [chat(i, photo=i in (2, 6, 13)) for i in range(1, 15)]


def batch(hist, sid="chat-only", prompt=SYSTEM_TEXT):
    grid = user("请从这张 5x5 拼图中选择一个序号。")
    grid["parts"].append({"type": "image", "image_format": "jpeg", "image_base64": "AA=="})
    task = user("[表情包选择任务]\n[选择任务]\n候选总数: 25\n拼图布局: 5x5\n请只输出 JSON。")
    system = dict(user(prompt), item_type="SystemMessageItem")
    it = [system, *hist, task, grid, user("时间：2026-01-01 12:10:00")]
    return {
        "items": it,
        "tool_definitions": [],
        "item_schema_version": 1,
        "built_message_count": len(it),
        "session_id": sid,
    }


def decision(target="14", name="send_emoji"):
    return {
        "item_type": "FunctionCallItem",
        "tool_call": {"func_name": name, "call_id": "a", "args": {"msg_id": target}},
    }


class SelectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = plugin.create_plugin()
        self.bot.set_plugin_config(self.bot.get_default_config())
        self.cfg = self.bot.config
        await self.bot.on_load()

    async def asyncTearDown(self):
        await self.bot.on_unload()
        self.assertFalse(self.bot._selection._plans)

    async def plan(self, sid="chat-only", latest=14, tools=NATIVE, **kw):
        items = [SYSTEM, chat(latest), user(compat.FINAL)]
        return await self.bot.suggest_sticker(
            items=items,
            tool_definitions=tools,
            item_schema_version=1,
            session_id=sid,
            built_message_count=len(items),
            **kw,
        )

    async def confirm(self, calls=None, sid="chat-only", size=3, version=1):
        args = {
            "output_items": calls if calls is not None else [decision()],
            "session_id": sid,
            "built_message_count": size,
            "item_schema_version": version,
        }
        original = deepcopy(args)
        self.assertEqual(await self.bot.observe_choice(**args), {})
        self.assertEqual(args, original)

    async def arm(self, target="14", sid="chat-only", latest=14):
        await self.plan(sid=sid, latest=latest)
        await self.confirm([decision(target)], sid=sid)

    async def pick(self, data):
        original = deepcopy(data)
        response = await self.bot.suggest_sticker(**data)
        self.assertEqual(data, original)
        if not response:
            return None
        updated = response["modified_kwargs"]
        self.assertEqual(
            {k: v for k, v in data.items() if k != "items"},
            {k: v for k, v in updated.items() if k != "items"},
        )
        seq = updated["items"]
        self.assertIs(seq[0], data["items"][0])
        self.assertEqual(seq[-4:], data["items"][-4:])
        positions = {id(x): i for i, x in enumerate(data["items"])}
        indices = [positions[id(x)] for x in seq]
        self.assertEqual(indices, sorted(set(indices)))
        return seq[1:-3]

    async def test_reference_window(self):
        for lang, body in [
            ("English", "that one from earlier"),
            ("日本語", "さっきの"),
            ("한국어", "아까 그거"),
            ("繁體中文", "剛才那張"),
        ]:
            for scope, history_mode, count in [
                ("原有规则", "跟随策略", 6),
                ("多语言", "跟随策略", 12),
                ("自选语言", "跟随策略", 12),
                ("多语言", "最近 6 条", 6),
            ]:
                await self.arm()
                self.cfg.incoming.language_scope = scope
                self.cfg.incoming.languages = [lang]
                self.cfg.compatibility.selection_history = history_mode
                hist = history()
                hist[-1]["parts"][0]["text"] += body
                self.assertEqual(await self.pick(batch(hist)), hist[-count:])

    async def test_exact_window_and_statistics(self):
        for setting, expected in [("最近 6 条", 6), ("最近 12 条", 12), ("完整上下文", 0)]:
            self.cfg.compatibility.selection_history = setting
            await self.arm()
            hist = history()
            picked = await self.pick(batch(hist))
            self.assertEqual(picked, hist[-expected:] if expected else None)
            self.assertIsNone(await self.pick(batch(hist)))
        self.assertEqual(self.bot._selection.count, 2)
        self.assertEqual(self.bot._selection.removed, 10)
        self.assertEqual(self.bot._selection.images, 3)
        await self.bot.on_config_widget_action("preview")
        preview = (await self.bot.get_config_widget_state())["example"].text
        self.assertIn("精简选图 2 次", preview)
        self.assertNotIn("测试消息", preview)
        self.assertNotIn("chat-only", preview)
        self.assertEqual(self.bot._selection.count, 2)

    async def test_quote_chains_older_target_and_unrelated_context(self):
        self.cfg.compatibility.selection_history = "最近 6 条"
        hist = history()
        hist[0] = chat(1, "2,3")
        hist[1] = chat(2, "1", photo=True)
        hist[12] = chat(13, "4", photo=True)
        hist[-1] = chat(14, self_msg=True)
        foreign = user("<system-reminder>保留其他插件提示</system-reminder>")
        hist.insert(4, foreign)
        history_only = [
            decision("8", "reply"),
            result(),
            {"item_type": "ReasoningItem"},
            {"item_type": "ProviderActivityItem"},
        ]
        await self.arm("1")
        self.assertEqual(await self.pick(batch([*hist[:5], *history_only, *hist[5:]])), hist[:5] + hist[-6:])

    async def test_native_nickname_and_multiline_group_card(self):
        hist = history()
        hist[-1]["parts"][0]["text"] = hist[-1]["parts"][0]["text"].replace(">\n", ' group_card="多\n行">\n')
        await self.arm()
        prompt = "你在 qq 平台的昵称是“测试”。你在本群的昵称是“测试群名片”。\n\n" + SYSTEM_TEXT + "\n"
        self.assertEqual(await self.pick(batch(hist, prompt=prompt)), hist[-6:])

    async def test_only_verified_grid_can_be_trimmed(self):
        for mutate in [
            lambda q: q.update(item_schema_version=True),
            lambda q: q.update(request_kind="other"),
            lambda q: q.update(platform="other"),
            lambda q: q.update(tool_definitions=[REPLY]),
            lambda q: q.update(built_message_count=1),
            lambda q: q["items"][0]["parts"][0].update(text="自定义" + SYSTEM_TEXT),
            lambda q: q["items"][-1]["parts"][0].update(text="其他插件的提示"),
            lambda q: q["items"][-2]["parts"][1].update(image_base64=""),
            lambda q: q["items"][-2]["parts"][0].update(text="其他任务"),
            lambda q: q["items"][-3]["parts"][0].update(text="表情包选择任务"),
            lambda q: q["items"][-4]["meta"].update(item_id="other"),
            lambda q: q["items"][1].update(item_type="Unknown"),
            lambda q: q["items"][2].update(parts=chat(1)["parts"]),
            lambda q: q["items"][2].update(parts=user('<message msg_id="2" session_id="abc">\nx')["parts"]),
            lambda q: q["items"][2].update(parts=user("<message broken>\nx")["parts"]),
        ]:
            await self.arm()
            data = batch(history())
            mutate(data)
            self.assertIsNone(await self.pick(data))
        for other in (
            [decision()],
            [result()],
            [decision("1", "other"), result("other")],
            [decision(), result("stop")],
            [chat(1, quote="invalid")],
        ):
            await self.arm()
            self.assertIsNone(await self.pick(batch(other + history())))
        await self.arm("404")
        self.assertIsNone(await self.pick(batch(history())))

    async def test_missing_call_unconfirmed_and_unavailable_tools(self):
        for calls in (
            [],
            [decision(name="reply")],
            [decision(), decision()],
            [decision("")],
            [decision("invalid")],
            [None],
            [{}],
        ):
            await self.plan()
            await self.confirm(calls)
            self.assertIsNone(await self.pick(batch(history())))
        for meta in [{"size": 5}, {"sid": "other"}, {"version": 2}, {"version": True}]:
            await self.plan()
            await self.confirm(**meta)
            self.assertIsNone(await self.pick(batch(history())))
        for options in (
            {"platform": "other"},
            {"tools": [REPLY, SEND]},
            {"tools": [REPLY, tool("select_emoji")]},
            {"tools": [REPLY, tool("react_emoji"), tool("send_emoji")]},
        ):
            await self.plan(**options)
            await self.confirm()
            self.assertIsNone(await self.pick(batch(history())))
        await self.arm(sid="")
        self.assertIsNone(await self.pick(batch(history(), sid="")))

    async def test_disabled_pause_reload_and_all_off(self):
        await self.arm()
        await self.bot.on_config_widget_action("pause")
        await self.arm()
        await self.bot.on_config_widget_action("resume")
        self.assertIsNone(await self.pick(batch(history())))
        await self.arm()
        await self.bot.on_config_update("self", self.bot.get_default_config(), "1.2.0")
        self.assertIsNone(await self.pick(batch(history())))
        self.cfg = self.bot.config
        self.cfg.plugin.enabled = False
        await self.arm()
        self.assertIsNone(await self.pick(batch(history())))
        self.cfg.plugin.enabled = True
        self.cfg.incoming.jokes = self.cfg.incoming.direct = self.cfg.incoming.stickers = False
        self.cfg.policy.follow_up = False
        await self.arm()
        self.assertIsNone(await self.pick(batch(history())))

    async def test_isolation_expiry_and_no_raw_identifiers(self):
        self.cfg.compatibility.selection_history = "最近 6 条"
        with patch.object(plugin, "monotonic", return_value=50):
            await self.arm(target="3", sid="first")
            await self.arm(target="5", sid="second")
            self.assertNotIn("first", repr(self.bot._selection._plans))
            self.assertNotIn("source-", repr(self.bot._selection._plans))
            self.assertIsNone(await self.pick(batch(history(), sid="unknown")))
            self.assertEqual((await self.pick(batch(history(), sid="second")))[0], chat(5))
        with patch.object(plugin, "monotonic", return_value=110):
            self.assertIsNone(await self.pick(batch(history(), sid="first")))
        for number in range(self.bot._selection.MAX_PENDING + 2):
            await self.plan(sid=str(number))
        self.assertEqual(len(self.bot._selection._plans), self.bot._selection.MAX_PENDING)

    async def test_short_history_needs_no_modification(self):
        await self.arm()
        self.assertIsNone(await self.pick(batch(history()[-6:])))
        self.assertEqual(self.bot._selection.count, 0)

    async def test_automatic_scopes_expand_for_references_only(self):
        for mode, standard, extended in [("省 Token", 4, 4), ("均衡", 6, 12), ("准确优先", 12, 20)]:
            self.cfg.policy.mode = mode
            hist = [chat(i) for i in range(1, 26)]
            await self.arm(target="25", latest=25)
            self.assertEqual(await self.pick(batch(hist)), hist[-standard:])
            hist[-1]["parts"][0]["text"] += "之前那个"
            await self.arm(target="25", latest=25)
            self.assertEqual(await self.pick(batch(hist)), hist[-extended:])
            hist[-1] = chat(25, "1")
            await self.arm(target="25", latest=25)
            self.assertEqual(await self.pick(batch(hist)), hist[:1] + hist[-extended:])
            self.cfg.compatibility.selection_history = "最近 6 条"
            await self.arm(target="25", latest=25)
            self.assertEqual(await self.pick(batch(hist)), hist[:1] + hist[-6:])
            self.cfg.compatibility.selection_history = "跟随策略"

    async def test_old_target_keeps_neighbors_without_changing_order(self):
        hist = [chat(i) for i in range(1, 31)]
        for mode, start, end, count in [("省 Token", 2, 3, 4), ("均衡", 1, 4, 12), ("准确优先", 0, 5, 20)]:
            self.cfg.policy.mode = mode
            await self.arm("3", latest=30)
            self.assertEqual(await self.pick(batch(hist)), hist[start:end] + hist[-count:])

    async def test_recognized_qq_reaction_preserves_its_notification(self):
        note = user(
            '<message time="12:10:00" user="示例" group_card="测试">\n[事件-群消息表情回应] 示例 对消息(ID:-12345)表达了 喜欢'
        )
        call = decision(name="react_emoji")
        call["tool_call"]["args"] = {"message_id": "-12345", "emoji_id": 66}
        hist = history()
        await self.arm()
        self.assertEqual(
            await self.pick(batch([call, result("react_emoji"), note, *hist])), [note, *hist[-6:]]
        )
        for value in ("", "来个表情包", "[事件-群消息表情回应] 不完整"):
            malformed = user('<message time="12:10:00" user="默认">\n' + value)
            await self.arm()
            self.assertIsNone(await self.pick(batch([malformed, *hist])))
        for args in (
            {"message_id": "1"},
            {"message_id": "1", "emoji_id": True},
            {"message_id": "1", "emoji_id": 1, "extra": 0},
        ):
            call["tool_call"]["args"] = args
            await self.arm()
            self.assertIsNone(await self.pick(batch([call, result("react_emoji"), *hist])))
