import unittest
from ecmc_sequence_help import ACTION_HELP, action_help
from ecmc_sequence_model import ACTIONS, new_step

class HelpTests(unittest.TestCase):
    def test_all_actions(self):
        self.assertEqual(set(ACTION_HELP),set(range(len(ACTIONS))))
    def test_velocity_mode(self):
        self.assertIn("continue immediately",action_help(new_step(14)))
        self.assertIn("Current mode: wait",action_help(dict(new_step(14),Args="wait=1")))
