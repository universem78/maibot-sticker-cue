"""固定人工样例。场景和间隔分别断言，不以合成数据推断线上准确率。"""

import csv
import unittest
from pathlib import Path

from test_sticker_cue import (
    SYSTEM,
    compat,
    cues,
    message,
    plugin,
    replies,
    result,
    user,
)
from test_strategy import picture

SCENES = {"D": compat.Scene.DIRECT, "J": compat.Scene.JOKE, "S": compat.Scene.STICKER, "N": None}


def cases():
    with Path(__file__).with_name("language_examples.tsv").open(encoding="utf8") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.settings = plugin.Settings()
        self.settings.incoming.language_scope = "多语言"

    def test_signed_examples(self):
        rows = list(cases())
        self.assertEqual(len(rows), 180)
        self.assertEqual(len({row["id"] for row in rows}), 180)
        self.assertEqual(sum(row["expected"] == "N" for row in rows), 108)
        for row in rows:
            with self.subTest(case=row["id"]):
                self.assertIs(cues.classify(row["text"], self.settings.incoming), SCENES[row["expected"]])

    def test_never_bypass_on_mixed_or_non_request(self):
        route = compat.Route(compat.SEND, "msg_id")
        for row in cases():
            items = [
                SYSTEM,
                result("send_emoji", age=599),
                *replies(3),
                message(row["text"]),
                user(compat.FINAL),
            ]
            group = row["id"].rsplit("-", 1)[0]
            for master, extra in [(True, False), (True, True), (False, True), (False, False)]:
                self.settings.incoming.bypass_interval = master
                self.settings.incoming.bypass_new_direct = extra
                allowed = (
                    row["expected"] == "D" and master and (group == "zh-Hans" or (extra and group != "mixed"))
                )
                self.assertEqual(
                    bool(cues.adapt(items, route, self.settings)), allowed, (row["id"], master, extra)
                )

    def test_guards_apply_to_media_and_laughter_in_every_mode(self):
        rows = [row for row in cases() if row["category"] in {"拒绝", "撤回", "严肃"}]
        self.assertEqual(len(rows), 54)
        route = compat.Route(compat.SEND, "msg_id")
        for mode in ("省 Token", "均衡", "准确优先"):
            self.settings.policy.mode = mode
            for row in rows:
                text = row["text"]
                for item, typed in (
                    (message(text), False),
                    (message(text + " 哈哈"), False),
                    (picture(text=text), True),
                ):
                    items = [SYSTEM, *replies(3), item, user(compat.FINAL)]
                    self.assertFalse(
                        cues.adapt(
                            items, route, self.settings, sticker_signal=(lambda _: True) if typed else None
                        ),
                        (mode, row["id"], typed),
                    )
