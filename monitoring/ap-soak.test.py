import importlib.util
from pathlib import Path
import sqlite3
import unittest

spec = importlib.util.spec_from_file_location("soak",Path(__file__).with_name("ap-soak.py"))
soak = importlib.util.module_from_spec(spec)
spec.loader.exec_module(soak)


class SoakTests(unittest.TestCase):
    def test_missing_slots_not_healthy_and_campaign_stops(self):
        with sqlite3.connect(":memory:") as db:
            yes = lambda: (True,True,True)
            self.assertEqual(soak.record(db,300,300,yes),"recorded")
            self.assertEqual(soak.record(db,300,555,lambda:self.fail("duplicate probe")),"already-sampled")
            self.assertEqual(soak.record(db,300,900,lambda:(True,False,True)),"recorded")
            end = 300+soak.SLOTS*soak.PERIOD
            self.assertEqual(soak.record(db,300,end,lambda:self.fail("expired probe")),"outside-window")
            s=soak.summary(db,300,900)
            self.assertEqual((s["samples"],s["unobserved_slots"],s["switch_up_ap_no_reply"]),(2,1,1))
            self.assertFalse(s["window_elapsed"])
            self.assertEqual(soak.summary(db,300,end)["unobserved_slots"],2014)
            with self.assertRaises(ValueError):
                soak.finalize(db,300,end-1)
            final = soak.finalize(db,300,end+8)
            self.assertEqual((final["coverage"], final["samples"], final["unobserved_slots"]), ("incomplete",2,2014))
            self.assertEqual(final["failed_checks"], {"switch_replies":0,"ap_replies":1,"controller_ready":0})
            self.assertEqual(soak.finalize(db,300,end+86400), final)
            self.assertEqual(db.execute("select count(*) from sample").fetchone()[0], 2)

    def test_complete_coverage_is_distinct_from_check_success(self):
        start = 86400
        end = start+soak.SLOTS*soak.PERIOD
        with sqlite3.connect(":memory:") as db:
            for i in range(soak.SLOTS):
                soak.record(db,start,start+i*soak.PERIOD,lambda: (True,True,i != 42))
            db.execute("update sample set at=? where slot=0",(end,))
            db.commit()
            with self.assertRaises(ValueError):
                soak.finalize(db,start,end)
            db.execute("update sample set at=? where slot=0",(start,))
            db.commit()
            final=soak.finalize(db,start,end)
            self.assertEqual(final["coverage"],"complete")
            self.assertEqual(final["failed_checks"]["controller_ready"],1)
            self.assertEqual(final["expected_so_far"],2016)
            with self.assertRaises(ValueError):
                soak.finalize(db,start-300,end)


if __name__=="__main__":
    unittest.main()
