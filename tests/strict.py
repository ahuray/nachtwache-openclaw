"""Run the offline regression gate. Partial runs cannot pass."""
import unittest


class StrictResult(unittest.TextTestResult):
    def wasSuccessful(self):
        return self.testsRun > 0 and not self.skipped and super().wasSuccessful()


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover("tests")
    result = unittest.TextTestRunner(verbosity=2, resultclass=StrictResult).run(suite)
    if result.skipped:
        raise SystemExit("BLOCKED · skipped tests. Check the prepared tools and test prerequisites.")
    if not result.testsRun:
        raise SystemExit("BLOCKED · no tests ran.")
    raise SystemExit(0 if result.wasSuccessful() else 1)
