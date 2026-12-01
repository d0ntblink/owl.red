import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('guest', Path(__file__).resolve().parents[1]/'ansible/files/guest-portal-acceptance.py')
guest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guest)


class Readiness(unittest.TestCase):
    def test_requires_post_start_root_marker_from_actual_service(self):
        marker = {'_UID':'0', 'SYSLOG_IDENTIFIER':'authmon','SYSLOG_PID':'45',
                  '__MONOTONIC_TIMESTAMP':'101','MESSAGE':'authmon - nat_traversal_poll_interval is 5 second(s)'}
        self.assertTrue(guest.current_authmon_marker(marker,100,lambda p:p=='45'))
        for field,value in (('_UID','1000'),('SYSLOG_IDENTIFIER','other'),('SYSLOG_PID','../../tmp'),
                            ('__MONOTONIC_TIMESTAMP','99'),('MESSAGE','query for nat_traversal_poll_interval')):
            self.assertFalse(guest.current_authmon_marker({**marker,field:value},100,lambda p: True))
        self.assertFalse(guest.current_authmon_marker(marker,100,lambda p:False))


if __name__ == '__main__':
    unittest.main()
