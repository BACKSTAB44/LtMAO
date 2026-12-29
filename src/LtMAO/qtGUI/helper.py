from contextlib import contextmanager


class Keeper:
    def __init__(self):
        pass

from threading import Lock, Thread

class SafeThread:
    cached = {}
    _lock = Lock()

    @staticmethod
    def check_safe(thread):
        return thread is None

    @staticmethod
    def start(thread_name, target, on_finished=None):
        # Check and reserve the thread name atomically so two UI actions cannot
        # start duplicate workers between the check and the assignment.
        with SafeThread._lock:
            if not SafeThread.check_safe(SafeThread.cached.get(thread_name)):
                print(
                    f'{thread_name}: Error: Thread is already running, wait for it to end.'
                )
                return False

            def cmd():
                try:
                    target()
                except:
                    import traceback
                    print(traceback.format_exc())
                finally:
                    # Release the slot before notifying the UI that work ended.
                    with SafeThread._lock:
                        if SafeThread.cached.get(thread_name) is worker:
                            SafeThread.cached[thread_name] = None

                    if on_finished is not None:
                        try:
                            on_finished()
                        except:
                            import traceback
                            print(traceback.format_exc())

            worker = Thread(target=cmd, daemon=True)
            SafeThread.cached[thread_name] = worker
            try:
                worker.start()
            except Exception:
                SafeThread.cached[thread_name] = None
                raise
            return True


def link_dnd_cmd(widget, dnd_cmd):
    def dragEvent(e):
        if e.mimeData().hasUrls:
            e.accept()
        else:
            e.ignore()

    def dropEvent(e):
        if e.mimeData().hasUrls:
            dnd_cmd([url.toLocalFile() for url in e.mimeData().urls()])
            e.accept()
        else:
            e.ignore()

    widget.setAcceptDrops(True)
    widget.dragEnterEvent = dragEvent
    widget.dragMoveEvent = dragEvent
    widget.dropEvent = dropEvent


# Pages with unsaved work add a function here. It asks the user what to do and
# returns False to keep LtMAO open.
close_checks = []
_closing = False


@contextmanager
def closing():
    """`with closing() as ok:` around everything that closes LtMAO.

    Asks once: a quit inside the block does not ask again from the window.
    """
    global _closing
    before = _closing
    ok = before or all(check() for check in close_checks)
    _closing = ok
    try:
        yield ok
    finally:
        _closing = before
