import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from LtMAO.qtGUI.helper import SafeThread  # noqa: E402


class SafeThreadTests(unittest.TestCase):
    def test_thread_name_is_reserved_until_worker_finishes(self):
        thread_name = f"safe-thread-test-{id(self)}"
        worker_started = threading.Event()
        release_worker = threading.Event()
        finished_callback_called = threading.Event()
        callback_saw_released_slot = []
        worker_wait_result = []

        def worker():
            worker_started.set()
            worker_wait_result.append(release_worker.wait(3))

        def on_finished():
            callback_saw_released_slot.append(
                SafeThread.cached.get(thread_name) is None
            )
            finished_callback_called.set()

        try:
            self.assertTrue(
                SafeThread.start(
                    thread_name,
                    worker,
                    on_finished=on_finished,
                )
            )
            self.assertTrue(worker_started.wait(2))

            # A second task with the same name must be rejected while active.
            self.assertFalse(
                SafeThread.start(thread_name, lambda: None)
            )

            release_worker.set()
            self.assertTrue(finished_callback_called.wait(2))
            self.assertEqual(callback_saw_released_slot, [True])
            self.assertEqual(worker_wait_result, [True])
            self.assertIsNone(SafeThread.cached.get(thread_name))
        finally:
            release_worker.set()


if __name__ == "__main__":
    unittest.main()
