from concurrent.futures import ThreadPoolExecutor

from gi.repository import GLib


class Worker:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ideapad-hardware")
        self.closed = False

    def submit(self, work, done, failed=None):
        if self.closed:
            return
        future = self.pool.submit(work)

        def deliver(f):
            try:
                value = f.result()
            except Exception as error:
                if failed:
                    GLib.idle_add(self._dispatch, failed, error)
            else:
                GLib.idle_add(self._dispatch, done, value)
        future.add_done_callback(deliver)

    def _dispatch(self, fn, value):
        if not self.closed:
            fn(value)
        return GLib.SOURCE_REMOVE

    def close(self, finalizer=None):
        self.closed = True
        if finalizer:
            self.pool.submit(finalizer)
        self.pool.shutdown(wait=False, cancel_futures=finalizer is None)
