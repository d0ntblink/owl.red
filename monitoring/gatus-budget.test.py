import importlib.util
from pathlib import Path
import sqlite3
import unittest

spec = importlib.util.spec_from_file_location("budget",Path(__file__).with_name("gatus-budget.py"))
budget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(budget)


class BudgetTests(unittest.TestCase):
    def test_receipts_do_not_backfill_missing_slots_or_overwrite_scrape_failures(self):
        start = 1800000000
        with sqlite3.connect(":memory:") as db:
            db.execute("create table observations(bucket integer primary key, body text not null)")
            def put(i, ok, run):
                budget.store(db,i,{"valid_scrape":ok,"run":run,"series":10+i,"allocated_bytes":100+i,
                                   "cpu":{"usage_usec":1000000*i}, "native":{"prometheus_tsdb_compactions_total":i}})
            put(0,False,"a")
            put(0,True,"a")
            put(2,True,"b")
            report=budget.summary(db,start,start+601)
            self.assertEqual((report["expected_slots"],report["observed_slots"],report["missing_slots"]), (3,2,1))
            self.assertEqual((report["valid_scrape_observations"],report["observed_process_runs"]),(1,2))
            self.assertEqual(report["peaks"]["allocated_bytes"],102)
            self.assertFalse(report["elapsed"])
            self.assertIsNone(report["observed_compactions"])
            end=start+7*86400
            self.assertEqual(budget.slot(start,end),2016)
            self.assertEqual(budget.summary(db,start,end)["missing_slots"],2014)
            put(4,True,"b")
            later = budget.summary(db,start,end)
            self.assertEqual((later["observed_compactions"], later["observed_cpu_seconds"]), (2,2))
            for outside in (-1,2016):
                with self.assertRaises(ValueError):
                    put(outside,True,"a")


if __name__=="__main__":
    unittest.main()
