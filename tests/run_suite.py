"""Запуск из корня проекта через python -B -m tests.run_suite."""

import unittest


class SuiteResult(unittest.TestResult):
    passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1


def main():
    suite = unittest.TestLoader().discover("tests", pattern="test_*.py", top_level_dir=".")
    found = suite.countTestCases()
    print(f"Discovered: {found}", flush=True)
    result = SuiteResult()
    suite.run(result)

    # Сообщения исключений и параметры подтестов могут содержать байты файлов.
    for label, problems in (("ERROR", result.errors), ("FAIL", result.failures)):
        for test, _ in problems:
            print(f"{label}: {getattr(test, 'test_case', test).id()}")
    for test in result.unexpectedSuccesses:
        print(f"UNEXPECTED SUCCESS: {test.id()}")

    print(
        f"Ran: {result.testsRun}, passed: {result.passed}, skipped: {len(result.skipped)}, "
        f"errors: {len(result.errors)}, failures: {len(result.failures)}, "
        f"expected failures: {len(result.expectedFailures)}"
    )
    if not result.wasSuccessful():
        return 1
    # testsRun включает пропуски, а skipped может содержать несколько подтестов.
    if not found or not (result.passed or result.expectedFailures):
        print("No tests executed.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
