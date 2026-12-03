import unittest
from ecmc_plc_metadata import registered_index_at, fast_sampler_source

class TestSourceWatch(unittest.TestCase):
    def test_exact(self):
        variables=[('Local','counter'),('Global','ax1.posact')]
        self.assertEqual(registered_index_at('if ax1.posact > 0',8,variables),1)
        self.assertEqual(registered_index_at('counter := 1',2,variables),0)
        self.assertIsNone(registered_index_at('counter2 := 1',2,variables))
        self.assertIsNone(registered_index_at('// counter',5,variables))
    def test_ambiguous(self):
        self.assertIsNone(registered_index_at('x := 1',0,[('Local','x'),('Global','x')]))


class TestFastSamplerSource(unittest.TestCase):
    def test_local_static(self):
        self.assertEqual(fast_sampler_source("03", "Local", "static.counter"),
                         "plcs.plc3.static.counter")
    def test_global(self):
        self.assertEqual(fast_sampler_source(0, "Global", "global.position"),
                         "plcs.global.position")
    def test_registered_axis_and_ec(self):
        self.assertEqual(fast_sampler_source(0, "Global", "ax1.enc.actpos"),
                         "plcs.ax1.enc.actpos")
        self.assertEqual(fast_sampler_source(0, "Global", "ec0.s2.status.3"),
                         "plcs.ec0.s2.status.3")
    def test_unsupported(self):
        for scope, name in [("Local", "counter"), ("Local", "static.x[0]"),
                            ("Global", "unknown"), ("Local", "static." + "a"*100)]:
            self.assertIsNone(fast_sampler_source(0, scope, name))
        self.assertIsNone(fast_sampler_source("invalid", "Local", "static.x"))
