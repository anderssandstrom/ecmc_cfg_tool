import unittest
from ecmc_sequence_model import new_step
from ecmc_sequence_graph import flow_edges


def row(slot, action, args="", enabled=1):
    return dict(new_step(action), id=slot, Enable=enabled, Args=args)


class FlowTests(unittest.TestCase):
    def test_branch_fallthrough_and_loop(self):
        rows = [row(1,9), row(2,9,enabled=0),
                row(4,18,"true_step=1"), row(7,19,"target=4")]
        self.assertEqual(flow_edges(rows), [(1,4,"",True),(4,1,"True",True),
                         (4,7,"False",True),(7,4,"Goto",True)])

    def test_invalid_and_exit(self):
        rows = [row(1,18,"true=2;false=-1"), row(2,9,enabled=0), row(3,16)]
        self.assertEqual(flow_edges(rows), [(1,2,"True",False),(1,3,"False",True),
                         (3,None,"True / exit",True),(3,None,"False",True)])

    def test_missing_target(self):
        self.assertEqual(flow_edges([row(0,19)]), [(0,"?","Goto",False)])
