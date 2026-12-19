"""运行方式见 description_audit.md，所有测试均在内存中完成。"""
import unittest
from unittest.mock import Mock

from scripts import description_audit as audit


def segment(kind, jp, target=""):
    return {"type": kind, "jp": jp, "target": target}


class DescriptionTests(unittest.TestCase):
    def test_key_matches_exported_header(self):
        row = {"id": "item", "level": 3, "produceDescriptions": [{"targetId": "A"}, {"targetId": "B"}]}
        keys = ["id", "level", "produceDescriptions.targetId", "examMissionProduceDescriptions.targetId"]
        self.assertEqual(audit.base_key(row, keys), "item|3|A")

    def test_restore_only_literal_line_breaks(self):
        src = Mock()
        src.read_text.return_value = (
            "- id: x\n  level: 2\n  produceDescriptions:\n"
            "  - produceDescriptionType: Plain\n    text: |\n  \n    targetId: \"\"\n"
            "  - produceDescriptionType: Plain\n    text: \"\"\n    targetId: \"\"\n")
        self.assertEqual(audit.newline_hints(src, ["id", "level"]),
                         {(("x", "2"), "produceDescriptions"): (["Plain", "Plain"], [0])})

    def test_hand_wraps_first_occurrence_only(self):
        hand = segment(audit.LABEL, "手札", audit.HAND)
        parts = [hand, segment(audit.PLAIN, "が<nobr>3枚</nobr>になるように、山札にあるスキルカードを、ランダムに"),
                 hand, segment(audit.PLAIN, "に移動")]
        self.assertEqual(list(audit.recipes(parts)), [("补足手牌", {0: "为了使手牌的数量"})])
        parts[2] = segment(audit.LABEL, "捨札", "grave")
        self.assertFalse(list(audit.recipes(parts)))

    def test_card_generation_keeps_quantity(self):
        parts = [segment("ProduceCard", "眠気"), segment(audit.PLAIN, "を"),
                 segment(audit.LABEL, "手札", audit.HAND), segment(audit.PLAIN, "に<nobr>10枚</nobr>"),
                 segment(audit.EFFECT, "生成")]
        self.assertEqual(list(audit.recipes(parts)), [("指定张数生成", {1: "会有<nobr>10张</nobr>在", 3: "中"})])
        parts[3]["jp"] = "に"
        self.assertEqual(list(audit.recipes(parts)), [("生成", {1: "会在"})])
        parts[-1]["jp"] = "移動"
        self.assertFalse(list(audit.recipes(parts)))

    def test_text_checks(self):
        self.assertEqual(audit.check_text("スキルカードを<nobr>2枚</nobr>引く", "技能卡抽取<nobr>2张</nobr>"), [])
        self.assertEqual(audit.check_text("（SR）1枚", "1张（SR）"), [])
        for jp, cn, expected in [
            ("（SR）1枚", "（SR）", "数字"), ("110000", "11000", "数字"),
            ("80%</nobr>", "80%</nobr>", "原文标签"), ("<nobr>1</nobr>", "1</nobr>", "标签"),
            ("生成", "生成生成", "语序"), ("生成", "会在", "动作"),
            ("2枚引く", "抽取2张抽取", "动作"),
        ]:
            with self.subTest(cn=cn):
                self.assertIn(expected, [k for k, _ in audit.check_text(jp, cn)])

    def test_display_by_label_and_swap(self):
        display = audit.Display.__new__(audit.Display)
        display.labels = {audit.HAND: "手牌"}
        display.swaps = {"swap": "试镜名称"}
        display.label_swap = {audit.HAND: "swap"}
        data = {"targetId": audit.HAND}
        self.assertEqual(display.resolve(data, audit.LABEL, "为了使手牌的数量"), ("手牌", "试镜名称", "标签名称"))
        self.assertEqual(display.resolve(data, audit.PLAIN, "手牌向"), ("手牌向", "手牌向", "text"))


if __name__ == "__main__":
    unittest.main()
