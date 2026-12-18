import importlib
import unittest

class SequencePackageCompatibility(unittest.TestCase):
    def test_legacy_imports_are_same_modules(self):
        for suffix in ("model","io","fields","graph","layout","help","workflow","editor","graph_view","workflow_view"):
            name = "ecmc_sequence_" + suffix
            self.assertIs(importlib.import_module(name), importlib.import_module("sequencer."+name))
