import datetime as dt
import importlib.util
import io
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("volume", Path(__file__).with_name("app-log-volume.py"))
volume = importlib.util.module_from_spec(spec)
spec.loader.exec_module(volume)


class AppVolumeTests(unittest.TestCase):
    def test_same_payload_definition_and_bounds(self):
        stamps = ["2026-11-23T23:59:59Z","2026-11-24T00:00:00.123456789Z","2026-12-01T00:00:00Z"]
        end = dt.date(2026,12,1)
        for source in ("postgresql","gatus"):
            def line(ts):
                return (ts+" raw sensitive é\n").encode() if source=="gatus" else (
                    json.dumps({"time":ts,"stream":"stderr","log":"raw sensitive é\n"})+"\n").encode()
            body = b"".join(map(line,stamps))
            report = volume.tally(io.BytesIO(body),source,end,len(body))
            self.assertEqual(report["days"]["2026-11-24"],{"events":1,"bytes":17})
            self.assertTrue(report["retained_records_before"] and report["retained_records_after"])
            self.assertNotIn("sensitive",json.dumps(report))
            self.assertEqual(sum(r["events"] for r in report["days"].values()),1)

    def test_unknown_partial_and_invalid_not_counted_as_healthy(self):
        end=dt.date(2026,12,1)
        self.assertTrue(volume.tally(io.BytesIO(b"incomplete"),"gatus",end)["partial_final_record"])
        for data,source,size in [(b"bad-timestamp text\n","gatus",None),(b"{}\n","postgresql",None),
                                (b"","gatus",50),(b"","all-pods",None),(b"","gatus",volume.MAX_BYTES+1)]:
            with self.subTest(source=source,size=size), self.assertRaises((ValueError, KeyError)):
                volume.tally(io.BytesIO(data),source,end,size)


if __name__=="__main__":
    unittest.main()
