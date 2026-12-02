"""Connection-scoped temporary Fn Lock, composed with modifier shortcuts."""
from gi.repository import GLib


class MediaFnLock:
    def __init__(self, writer):
        self.writer = writer
        writer.media_override = self
        self.owners = set()
        self.changed = False
        self.closed = False
        self.pending = set()
        self.timer = 0

    def commit(self):
        # An explicit Fn Lock choice takes precedence over automatic restoration.
        self.changed = False

    def logical(self):
        path = self.writer.target("fn-lock", "0")
        value = self.writer.current(path, "fn-lock")
        if self.writer.fn_override:
            value = self.writer.fn_override.logical(value)
        if value not in ("0", "1"):
            raise ValueError("Fn Lock state is unreadable")
        return value

    def set_active(self, owner, active):
        with self.writer.lock:
            if active:
                if self.closed:
                    raise ValueError("The helper is stopping; reopen the application to retry")
                if not self.owners and self.logical() == "0":
                    self.writer.set(owner, "fn-lock", "1", temporary=True)
                    self.changed = True
                self.owners.add(owner)
            else:
                if not (self.owners - {owner}) and self.changed:
                    if self.logical() == "1":
                        self.writer.set(owner, "fn-lock", "0", temporary=True)
                    self.changed = False
                self.owners.discard(owner)
            return owner in self.owners and self.changed

    def forget(self, owner):
        with self.writer.lock:
            try:
                self.set_active(owner, False)
                self.pending.discard(owner)
            except (OSError, ValueError):
                self.pending.add(owner)
                if not self.timer:
                    self.timer = GLib.timeout_add_seconds(2, self.retry)

    def retry(self):
        with self.writer.lock:
            for owner in list(self.pending):
                self.forget(owner)
            if self.pending:
                return GLib.SOURCE_CONTINUE
            self.timer = 0
            return GLib.SOURCE_REMOVE

    def close(self):
        with self.writer.lock:
            self.closed = True
            if self.timer:
                GLib.source_remove(self.timer)
                self.timer = 0
            for owner in list(self.owners):
                self.set_active(owner, False)
