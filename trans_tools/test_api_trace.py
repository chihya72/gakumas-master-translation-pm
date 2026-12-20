"""Offline tests. No game, DLL, or on-disk dictionary writes."""
import unittest
from unittest.mock import patch

import api_trace as trace


class ImportTests(unittest.TestCase):
    def catalog(self, entries=None, master=None):
        return trace.Catalog(entries or {}, {}, master or {}, {})

    def rows(self, samples, catalog):
        return trace.make_rows({s: ["公告 · 标题"] for s in samples}, catalog)

    def test_matching(self):
        catalog = self.catalog({
            (False,"登録"): set(),
            (False,"記事{0}"): {"消息{0}"},
            (True,"告知{0}"): {"公告{0}"},
            (False,"告知8"): {"公告八"},
            (False,"重複"): {"甲","乙"},
        }, {"商品":{"产品"}})
        cases = {"登録":"已入库待译","記事7":"普通文件模板","告知5":"已有译文",
                 "告知8":"需核对","重複":"需核对","商品":"Master 已有"}
        rows = self.rows(cases, catalog)
        self.assertEqual({r.key:r.state for r in rows}, cases)
        self.assertEqual(next(r.values for r in rows if r.key=="告知5"), ("公告5",))

    def test_exact_and_master_disagree(self):
        cat = self.catalog({(False,"手札"):{"手卡"}},{"手札":{"手牌"}})
        self.assertTrue(self.rows(["手札"],cat)[0].conflict)

    def test_protected(self):
        self.assertTrue(trace.preserved("Q3の回答を歌と予想する！", ["预测「歌」"]))
        self.assertFalse(trace.preserved("Q2の回答を燕と予想する！", ["预测燕"]))
        self.assertTrue(trace.preserved("#夏祭り"))
        self.assertFalse(trace.preserved("HR #11"))

    def test_new_and_repeat(self):
        store = trace.Store()
        cat = self.catalog()
        items = {"仮の通知1":["公告 · 标题"],"仮の通知2":["公告 · 标题"],
                 "お知らせへ":["弹窗 · 跳转按钮"]}
        with patch.object(store,"catalog",return_value=cat), patch.object(trace,"write_batch") as write, \
                patch.object(trace,"read",side_effect=lambda path: {}):
            rows = trace.make_rows(items,cat)
            changes,added,waiting = store.plan(rows+rows)
            self.assertEqual((added,waiting),(0,2))
            self.assertEqual(changes[store.directory/"popup.json"]["お知らせへ"],"")
            self.assertEqual(changes[store.directory/"notice.fmt.json"]["仮の通知{0}"],"")
            cat[False,"お知らせへ"] = set()
            cat[True,"仮の通知{0}"] = set()
            self.assertEqual(store.plan(trace.make_rows(items,cat)),({},0,0))
            with self.assertRaises(ValueError):
                store.plan(rows)
            write.assert_not_called()

    def test_manual_variant_blocks_new_template(self):
        cat = self.catalog({(False,"第1話"):{"第一话"}})
        self.assertFalse(any(r.fmt for r in self.rows(["第2話","第3話"],cat)))

    def test_distinct_categories(self):
        rows = trace.make_rows({"例1":["公告"],"例2":["兑换所 · 商品名称"]},self.catalog())
        self.assertEqual({r.filename for r in rows},{"notice.json","items.json"})

    def test_number_memory(self):
        store = trace.Store()
        cat = self.catalog({(False,"例1"):{"示例1"},(False,"例2"):{"示例2"}})
        self.assertEqual(store.suggestions(self.rows(["例3"],cat),cat),{"例3":"示例3"})


if __name__=="__main__":
    unittest.main()
