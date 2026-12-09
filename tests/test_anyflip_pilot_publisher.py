import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location("guard",Path(__file__).resolve().parents[1]/"scripts/anyflip-pilot-publisher.py")
guard=importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class PilotTokenTests(unittest.TestCase):
    def test_exact_radius(self):
        guard.delta(b":root {\n  --radius: 0.875rem;\n}\n",b":root {\n  --radius: 0.9rem;\n}\n")

    def test_other_changes_refused(self):
        old=b":root {\n  --radius: 0.875rem;\n}\n"
        for new in (old,b":root {\n  --radius: 0.1rem;\n}\n",
                    b":root {\n  --radius: 0.9rem;\n  color: red;\n}\n",
                    b":root {\n  --radius: 0.9rem;\n} evil\n"):
            with self.subTest(new=new),self.assertRaises(ValueError):
                guard.delta(old,new)
