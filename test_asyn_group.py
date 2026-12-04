import unittest
from unittest.mock import Mock
from ecmc_asyn_group import read_asyn_group, group_caption


class AsynGroupTests(unittest.TestCase):
    def test_axis_and_slave(self):
        client = Mock()
        for obj in ("ax1", "ec0.s3", "ec2.s3"):
            for value in (-1, 0, 1000, 2147483647):
                with self.subTest(obj=obj, value=value):
                    client.query.return_value = str(value)
                    self.assertEqual(read_asyn_group("TEST:", obj, client=client), value)
                    client.query.assert_called_with(f"GetAsynGroup({obj})")

    def test_older_ioc_and_invalid_response(self):
        client = Mock()
        for response in ("ERROR", "", None, "-2", "2147483648", "1.5", "OK"):
            client.query.return_value = response
            self.assertIsNone(read_asyn_group("TEST:", "ax1", client=client))
        client.query.side_effect = RuntimeError("disconnected")
        self.assertIsNone(read_asyn_group("TEST:", "ax1", client=client))

    def test_malformed_object_not_sent(self):
        client = Mock()
        for obj in ("ax-1", "ax1.pos.act", "ec0.s", "ax1);Cfg.SetAppMode(0"):
            with self.assertRaises(ValueError):
                read_asyn_group("TEST:", obj, client=client)
        client.query.assert_not_called()

    def test_caption(self):
        self.assertEqual(group_caption(-1), "Asyn group: automatic")
        self.assertEqual(group_caption(None), "Asyn group: unavailable")
        self.assertEqual(group_caption(1000), "Asyn group: 1000")


if __name__ == "__main__":
    unittest.main()
