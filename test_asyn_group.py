import unittest
from unittest.mock import Mock
from ecmc_asyn_group import read_asyn_group, group_caption


class AsynGroupTests(unittest.TestCase):
    def test_axis_and_slave(self):
        client = Mock()
        for base in ("TEST:M1-", "TEST:m0s003-", "TEST:m2s003-"):
            for value in (-1, 0, 1000, 2147483647):
                with self.subTest(base=base, value=value):
                    client.get_optional.return_value = str(value)
                    self.assertEqual(read_asyn_group(base, client=client), value)
                    client.get_optional.assert_called_with(base + "AsynGrpId", as_string=True)
        client.query.assert_not_called()
        client.put.assert_not_called()

    def test_older_ioc_and_invalid_response(self):
        client = Mock()
        for response in ("ERROR", "", None, "-2", "2147483648", "1.5", "OK"):
            client.get_optional.return_value = response
            self.assertIsNone(read_asyn_group("TEST:M1-", client=client))
        client.get_optional.side_effect = RuntimeError("disconnected")
        self.assertIsNone(read_asyn_group("TEST:M1-", client=client))
        client.query.assert_not_called()

    def test_caption(self):
        self.assertEqual(group_caption(-1), "Asyn group: automatic")
        self.assertEqual(group_caption(None), "Asyn group: unavailable")
        self.assertEqual(group_caption(1000), "Asyn group: 1000")


if __name__ == "__main__":
    unittest.main()
