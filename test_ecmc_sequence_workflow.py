import unittest
from ecmc_sequence_model import insert_if_else, new_step
from ecmc_sequence_workflow import workflow_blocks

class WorkflowTests(unittest.TestCase):
    def test_recognize_nested_blocks(self):
        rows = insert_if_else([],0)
        rows = insert_if_else(rows,2)
        block = workflow_blocks(rows)[0]
        self.assertEqual(block["kind"],"if")
        self.assertEqual([b["kind"] for b in block["then"]],["action","if"])
        self.assertEqual(len(block["otherwise"]),1)

    def test_never_hide_broken_control_flow(self):
        rows = insert_if_else([],0)
        rows[2]["Args"] = "target=3"
        self.assertTrue(all(b["kind"]=="action" for b in workflow_blocks(rows)))
