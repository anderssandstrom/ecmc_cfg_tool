import unittest
from ecmc_sequence_fields import SCHEMA, edit_field, field_value, change_action, step_summary
from ecmc_sequence_model import ACTIONS, new_step


class FieldTests(unittest.TestCase):
    def test_schema_covers_all_actions(self):
        self.assertEqual(set(SCHEMA), set(range(len(ACTIONS))))

    def test_preserve_unknown_args_and_hidden_fields(self):
        row = dict(new_step(18), id=2, Position=7, Args="item=foo;true=3;custom=keep")
        field = next(f for f in SCHEMA[18] if f[0] == "arg:true_step")
        self.assertEqual(field_value(row, field), "3")
        changed = edit_field(row, field, "4")
        self.assertEqual(changed["Args"], "item=foo;custom=keep;true_step=4")
        self.assertEqual(changed["Position"], 7)
        self.assertEqual(change_action(changed, 9)["Args"], "")

    def test_trigger_labels_preserve_action_ids(self):
        self.assertEqual(ACTIONS[11], "Arm position trigger")
        self.assertEqual(ACTIONS[13], "Arm time trigger")
        self.assertEqual(ACTIONS[12], "Wait trigger done")
        for action in (11, 12, 13):
            row = dict(new_step(action), id=0, Args="id=7")
            self.assertEqual(step_summary(row), ACTIONS[action] + " 7")
            self.assertEqual(row["Action"], action)

    def test_pvt_profile_selector(self):
        row = dict(new_step(20), id=0, Args="wait=0")
        field = SCHEMA[20][0]
        self.assertEqual(field_value(row, field), "")
        changed = edit_field(row, field, "31")
        self.assertEqual(changed["Args"], "wait=0;profile=31")
        self.assertEqual(step_summary(changed), "Move PVT profile 31")
        self.assertEqual(edit_field(changed, field, "")["Args"], "wait=0")
        for invalid in ("-1", "32", "1.5"):
            with self.assertRaises(ValueError):
                edit_field(row, field, invalid)

    def test_invalid_numeric(self):
        row = dict(new_step(9), id=0)
        for value in ("-1", "nan", "abc"):
            with self.assertRaises(ValueError):
                edit_field(row, SCHEMA[9][0], value)


if __name__ == "__main__":
    unittest.main()
