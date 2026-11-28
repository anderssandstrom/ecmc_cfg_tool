"""Offline regression tests for shared CA monitor lifetime and freshness."""
import unittest
from ecmc_pv_subscriptions import SubscriptionPool


class FakePV:
    def __init__(self,name,auto_monitor,callback,connection_callback):
        self.name=name
        self.callback=callback
        self.connection_callback=connection_callback
        self.closed=False
        self.cleared=False

    def connect(self,state=True):
        self.connection_callback(pvname=self.name,conn=state)

    def sample(self,value,severity=0):
        self.callback(pvname=self.name,value=value,severity=severity,timestamp=123)

    def clear_callbacks(self):
        self.cleared=True

    def disconnect(self):
        self.closed=True


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        self.created=[]
        def factory(*args,**kwargs):
            pv=FakePV(*args,**kwargs)
            self.created.append(pv)
            return pv
        self.pool=SubscriptionPool(factory)

    def test_shared_and_last_release(self):
        a=self.pool.acquire("IOC:PV")
        b=self.pool.acquire("IOC:PV")
        self.assertEqual(len(self.created),1)
        pv=self.created[0]
        pv.connect()
        pv.sample(42)
        self.assertEqual(a.snapshot()["value"],42)
        a.close()
        self.assertFalse(pv.closed)
        pv.sample(43)
        self.assertEqual(b.snapshot()["value"],43)
        self.assertIsNone(a.snapshot()["value"])
        b.close()
        self.assertTrue(pv.closed)
        self.assertTrue(pv.cleared)
        self.assertEqual(self.pool.diagnostics()[1],[])

    def test_disconnect_requires_fresh_sample(self):
        lease=self.pool.acquire("IOC:PV")
        pv=self.created[0]
        pv.connect()
        pv.sample(10)
        pv.connect(False)
        pv.sample(11)
        self.assertIsNone(lease.snapshot()["value"])
        self.assertIsNone(lease.snapshot()["timestamp"])
        pv.connect()
        self.assertIsNone(lease.snapshot()["received"])
        pv.sample(12)
        self.assertEqual(lease.snapshot()["value"],12)
        lease.close()

    def test_reopen_ignores_old_callbacks(self):
        a=self.pool.acquire("IOC:PV")
        old=self.created[0]
        old.connect()
        old.sample(100)
        a.close()
        b=self.pool.acquire("IOC:PV")
        new=self.created[1]
        new.connect()
        old.sample(999)
        self.assertIsNone(b.snapshot()["value"])
        new.sample(200)
        self.assertEqual(b.snapshot()["value"],200)
        self.assertIsNone(a.snapshot()["value"])
        a.close()
        self.assertFalse(new.closed)
        b.close()

    def test_repeated_switches_release_all(self):
        for _ in range(100):
            a=self.pool.acquire("IOC:Axis1")
            b=self.pool.acquire("IOC:Axis2")
            a.close()
            b.close()
        self.assertEqual(self.pool.diagnostics()[1],[])
        self.assertTrue(all(pv.closed for pv in self.created))

    def test_invalid_alarm_preserved(self):
        a=self.pool.acquire("IOC:PV")
        pv=self.created[0]
        pv.connect()
        pv.sample(5,severity=3)
        self.assertEqual(a.snapshot()["severity"],3)
        pv.sample(6,severity=0)
        self.assertEqual(a.snapshot()["value"],6)
        self.assertEqual(a.snapshot()["severity"],0)
        a.close()

if __name__=="__main__":
    unittest.main()
