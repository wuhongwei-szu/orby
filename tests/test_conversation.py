"""Regression cases for conversation recall, speaker-scoped feedback and old curator inputs."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import companion_memory as memory
import memory_search


class WeixinConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "config").mkdir()
        subjects = {r: {"account": r, "user_id": r, "session_key": "dm:"+r} for r in ("master", "xi")}
        (self.root/"config/shared_memory.json").write_text(json.dumps({"version": 1,"project":"demo","subjects": subjects}))

    def inbound(self, who, text, day=1):
        return {"project":"demo","account":who,"user_id":who,"session_key":"dm:"+who,
                "message_id":str(day)+text,"at":f"2026-10-{day:02d}T08:00:00+08:00","text":text}

    def add(self, db, who, text, day):
        db.commit()
        sid = memory.ingest(db, self.inbound(who,text,day),who)
        return db.execute("SELECT * FROM sources WHERE id=?",(sid,)).fetchone()

    def history(self, path, text):
        dest=self.root / "memory" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")

    def test_questions_and_indirect_negation_preserve_preference(self):
        with memory.database(self.root) as db, db:
            s = self.add(db,"xi","我喜欢红茶",1)
            memory.put_fact(db,s,"xi","饮料","红茶",s["text"])
            self.add(db,"xi","你是不是记得我喜欢红茶？",2)
            self.add(db,"xi","我不是不喜欢红茶，是这次点错了",3)
            self.assertEqual([r[0] for r in db.execute("select value from facts where active=1")],["红茶"])

    def test_curator_cannot_overwrite_new_correction_or_withdrawal(self):
        with memory.database(self.root) as db, db:
            old = self.add(db,"xi","我喜欢红茶",1)
            new = self.add(db,"xi","我改喝桂花茶",3)
            memory.put_fact(db,new,"xi","饮料","桂花茶",new["text"])
            memory.put_fact(db,old,"xi","饮料","红茶",old["text"])
            self.assertEqual(db.execute("select value from facts where active=1").fetchone()[0],"桂花茶")
            self.add(db,"xi","记错了，我现在不喜欢桂花茶",4)
            stale = self.add(db,"xi","我喝绿茶",2)
            memory.put_fact(db,stale,"xi","饮料","绿茶",stale["text"])
            self.assertEqual(db.execute("select count(*) from facts where active=1").fetchone()[0],0)
            newest = self.add(db,"xi","以后喝花茶",5)
            memory.put_fact(db,newest,"xi","饮料","花茶",newest["text"])
            self.assertEqual(db.execute("select value from facts where active=1").fetchone()[0],"花茶")

    def test_master_private_source_not_in_other_packet_even_when_named(self):
        with memory.database(self.root) as db, db:
            s=self.add(db,"master","我把紫藤笔记放在柜顶",1)
            memory.put_fact(db,s,"master","私人物件","紫藤笔记",s["text"])
        for q in ("主人说过紫藤笔记吗","我们一起找紫藤笔记"):
            self.assertNotIn("紫藤笔记",json.dumps(memory.search(q,self.root,"xi"),ensure_ascii=False))
        self.assertIn("紫藤笔记",json.dumps(memory.search("笔记",self.root,"master"),ensure_ascii=False))

    def test_scoped_historical_search_and_recent_text(self):
        self.history("archive/2026-10/raw/s2/2026-10-03.md","## 2026-10-03 09:00 [user]\n好看的是银杏叶\n")
        self.history("raw/s1/2026-11-03.md","## 2026-11-03 12:00 [assistant]\n我们去买紫藤花\n")
        self.history("raw/s2/2026-11-03.md","## 2026-11-03 12:00 [assistant]\n这句话指橘猫\n"
                     "## 2026-11-03 12:01 [assistant]\n[会话生成记录，送达未核实]\n生成的回复\n"
                     "## 2026-11-03 12:02 [user]\n刚才那句是什么意思\n")
        self.history("DEV_TASKS.md","主人的私有开发项目紫藤花\n")
        with memory.database(self.root):
            pass
        self.assertTrue(memory_search.legacy("银杏叶","xi",self.root))
        self.assertFalse(memory_search.legacy("主人 紫藤花","xi",self.root))
        self.assertTrue(memory_search.legacy("小主人 银杏叶","master",self.root))
        recent=memory_search.recent("xi",self.root,limit=4)
        self.assertEqual(recent[-1]["role"],"user")
        self.assertIn("橘猫",str(recent))
        self.assertNotIn("紫藤花",str(recent))
        self.assertNotIn("生成的回复",str(recent))

    def test_ongoing_feedback_survives_unrelated_turn_and_stays_personal(self):
        with memory.database(self.root) as db, db:
            s = self.add(db,"xi","以后先回答我问的那句",1)
            memory.put_fact(db,s,"xi","feedback.回答习惯","先回答我问的那句",s["text"])
            for index in range(2,9):
                s=self.add(db,"xi","海边计划"+str(index),index)
                memory.put_fact(db,s,"xi","计划"+str(index),s["text"],s["text"])
        self.assertIn("先回答我问的那句",memory.bridge(self.inbound("xi","海边计划",10),self.root))
        self.assertNotIn("先回答我问的那句",memory.bridge(self.inbound("master","海边计划",10),self.root))

    def test_view_session_rejects_an_unrelated_session_before_querying_bridge(self):
        import os
        from unittest.mock import patch
        import view_session
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(sys, "argv", ["view_session.py", "xi", "--id", "s8"]), \
             patch.object(view_session, "resolve_ids", return_value=(["s7"], {})), \
             patch.object(view_session.c, "run_cc") as bridge:
            self.assertEqual(view_session.main(), 2)
            bridge.assert_not_called()
        identity = {"CC_PLATFORM_ACCOUNT":"xi","CC_SESSION_KEY":"dm:xi","CC_PROJECT":"demo"}
        with patch.dict(os.environ, identity, clear=True), \
             patch.object(sys, "argv", ["view_session.py", "master"]), \
             patch.object(memory, "config", return_value={"project":"demo","subjects":{
                 r:{"account":r,"user_id":r,"session_key":"dm:"+r} for r in ("xi","master")}}), \
             patch.object(view_session, "resolve_ids") as resolve:
            self.assertEqual(view_session.main(), 2)
            resolve.assert_not_called()

    def test_partial_word_at_chinese_token_boundary_needs_a_real_character(self):
        self.assertGreater(memory.score("喜欢气囊壳", "手机壳 颜色"), 0)
        self.assertEqual(memory.score("喜欢气囊壳", "abc    def"), 0)
