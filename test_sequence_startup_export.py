import unittest
from sequencer.ecmc_sequence_export import startup_commands
from sequencer.ecmc_sequence_model import new_step

class SequenceStartupExportTests(unittest.TestCase):
    def test_all_actions_and_disabled_sparse_rows(self):
        for action in range(20):
            row = dict(new_step(action), id=5, Enable=0, Axis=2,
                       Position=-0.123456789123456, Velocity=2.0, Args="wait=0;tol=0.1")
            text = startup_commands([row], 3, 32, "UserSequence-")
            self.assertIn("SEQ_ID=3,MAX_STEPS=32", text)
            self.assertIn("RECORD_PREFIX=UserSequence-", text)
            self.assertIn(f"SetMotionSeqStep(3,5,0,{action},2,-0.123456789123456,2.0", text)
            self.assertIn("wait=0;tol=0.1", text)
            self.assertNotIn("Cfg.StartMotionSeq", text)
    def test_branch_and_empty_args(self):
        steps = [dict(new_step(18), id=0, Enable=1, Args="item=ec0.s1.bi01;op=eq;value=1;true_step=7"),
                 dict(new_step(0), id=7, Enable=1)]
        text = startup_commands(steps, 0, 32)
        self.assertIn("true_step=7", text)
        self.assertIn("SetMotionSeqStepText(0,7,NOP,Done,Abort)", text)
        with self.assertRaises(ValueError):
            startup_commands(steps[:1], 0, 32)
    def test_unsafe_text(self):
        for name in ("bad,name", 'bad"name', "bad\nname", "$(MACRO)", "bad)name"):
            with self.assertRaises(ValueError):
                startup_commands([dict(new_step(0), id=0, Name=name)], 0, 32)
    def test_capacity(self):
        with self.assertRaises(ValueError):
            startup_commands([dict(new_step(0), id=32)], 0, 32)

if __name__ == "__main__":
    unittest.main()
