"""Deterministic tests for the readiness wait used by actual integration recovery."""
import unittest
from run import wait_for_gateway_ready
NOT_READY={"status":503,"body":{"code":"NOT_READY"}}
READY={"status":200,"body":{"code":"READY"}}
class FakeClock:
    def __init__(self):self.time=0
    def now(self):return self.time
    def pause(self,seconds):self.time+=seconds
class ReadinessTests(unittest.TestCase):
    def test_immediate_ready(self):
        c=FakeClock()
        ready,observations=wait_for_gateway_ready(lambda:READY,now=c.now,pause=c.pause)
        self.assertTrue(ready);self.assertEqual(observations,[READY]);self.assertEqual(c.time,0)
    def test_endpoint_propagation_delay(self):
        c=FakeClock();seq=iter([NOT_READY,NOT_READY,READY])
        ready,observations=wait_for_gateway_ready(lambda:next(seq),now=c.now,pause=c.pause)
        self.assertTrue(ready);self.assertEqual(observations,[NOT_READY,NOT_READY,READY]);self.assertEqual(c.time,1)
    def test_expired_budget_stays_failed(self):
        c=FakeClock()
        ready,observations=wait_for_gateway_ready(lambda:NOT_READY,timeout=2,interval=.5,now=c.now,pause=c.pause)
        self.assertFalse(ready);self.assertEqual(len(observations),5);self.assertEqual(c.time,2)
    def test_wrong_success_body_is_not_ready(self):
        c=FakeClock()
        ready,_=wait_for_gateway_ready(lambda:{"status":200,"body":{"code":"HEALTHY"}},timeout=1,now=c.now,pause=c.pause)
        self.assertFalse(ready)
if __name__=="__main__":unittest.main()
