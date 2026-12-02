"""Write a shareable synthetic run receipt only after every cycle case passes."""

import json
from pathlib import Path
import sys
import unittest
from test_cycle import CycleTests
from library_state import PACKAGE_VERSION


class Receipts(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.receipts = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.receipts.append(test.receipt)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CycleTests)
    result = unittest.TextTestRunner(resultclass=Receipts, verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)
    report = dict(
        package_version=PACKAGE_VERSION,
        scope="local synthetic acceptance; fixed translations; real Chromium",
        cases=result.receipts,
    )
    Path(sys.argv[1]).write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
