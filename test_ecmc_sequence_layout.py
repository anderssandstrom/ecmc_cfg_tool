import unittest
from ecmc_sequence_model import insert_if_else, new_step
from ecmc_sequence_layout import structured_layout

class LayoutTests(unittest.TestCase):
    def test_side_by_side_and_merge(self):
        rows = insert_if_else([],0)
        rows.append(dict(new_step(9),id=5,Enable=1))
        layout = structured_layout(rows,{})
        nodes = {n["slot"]:n for n in layout["nodes"]}
        self.assertEqual(set(nodes),{0,1,3,5})
        self.assertLess(nodes[1]["x"],nodes[3]["x"])
        self.assertEqual(nodes[1]["y"],nodes[3]["y"])
        self.assertGreater(nodes[5]["y"],nodes[3]["y"])
        self.assertEqual(layout["aliases"],{2:0,4:0})

    def test_raw_fallback_for_arbitrary_jump(self):
        rows = insert_if_else([],0)
        rows.append(dict(new_step(19),id=5,Enable=1,Args="target=0"))
        self.assertIsNone(structured_layout(rows,{}))

    def test_nested(self):
        rows = insert_if_else(insert_if_else([],0),2)
        layout = structured_layout(rows,{})
        self.assertIsNotNone(layout)
        self.assertEqual(len(layout["aliases"]),4)
