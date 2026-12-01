import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("events", Path(__file__).with_name("suricata-events.py"))
events = importlib.util.module_from_spec(spec)
spec.loader.exec_module(events)


def record(message):
    return {**events.FIELDS, "__REALTIME_TIMESTAMP":"123456789", "MESSAGE":message}


class EventTests(unittest.TestCase):
    def test_metadata_and_event_type_not_claimed_coverage(self):
        alert = {"event_type":"alert", "src_ip":"192.0.2.1",
                 "alert":{"signature_id":1234,"signature":"private fixture"}}
        records = [record(json.dumps(alert)), record(json.dumps({"event_type":"anomaly","anomaly":{}})),
                   record("{}"),record("{"),record("startup"),record(None)]
        result = events.summarize(records,123,124,999)
        self.assertEqual((result["alerts"],result["matched_alerts"],result["anomalies"]), (1,0,1))
        self.assertEqual([result[k] for k in ("other","not_json","malformed","unreadable")],[1,1,1,1])
        result = events.summarize(records,123,124,1234)
        self.assertEqual(result["top_sids"],[(1234,1)])
        self.assertNotIn("192.0.2.1",str(result))
        self.assertNotIn("private fixture",str(result))
        for field in events.FIELDS:
            with self.assertRaises(ValueError):
                events.summarize([{**records[0],field:"other"}],123,124)
        with self.assertRaises(ValueError):
            events.summarize(records,125,126)

    def test_cap_and_bad_id_are_explicit(self):
        invalid = record('{"event_type":"alert","alert":{"signature_id":true}}')
        result = events.summarize([invalid]*(events.CAP+1),123,124)
        self.assertTrue(result["truncated"])
        self.assertEqual((result["malformed"],result["alerts"]), (events.CAP,0))


if __name__=="__main__":
    unittest.main()
