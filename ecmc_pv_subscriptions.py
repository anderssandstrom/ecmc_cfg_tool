"""Reference-counted, read-only monitors shared by diagnostic consumers.

Callbacks run on the CA thread: consumers must queue data, never touch Qt.
No get/put methods are exposed; snapshots never perform network reads.
"""
from threading import RLock, Thread
from queue import SimpleQueue
import time


class Subscription:
    def __init__(self, pool, name, token):
        self.pool, self.name, self.token = pool, name, token
    def snapshot(self):
        return self.pool.snapshot(self.name, self.token)
    def close(self):
        self.pool.release(self.name, self.token)
    disconnect = close
    def clear_callbacks(self):
        pass  # This lease must not clear another consumer's callbacks.


class SubscriptionPool:
    def __init__(self, factory=None):
        self.factory = factory
        self.lock = RLock()
        self.entries = {}
        self.event_count = 0
        self._cleanup_queue = SimpleQueue()
        self._cleanup_worker = None
        self._closed = False
        self._shutdown_hook = False

    def acquire(self, name, callback=None, connection_callback=None):
        name = str(name).strip()
        if not name or any(c.isspace() for c in name):
            raise ValueError('Expected a full PV name')
        token = object()
        with self.lock:
            if self._closed:
                raise RuntimeError('PV subscription pool is shutting down')
            if self.factory is None and not self._shutdown_hook:
                from qt_compat import QtWidgets
                app = QtWidgets.QApplication.instance()
                if app is not None:
                    app.aboutToQuit.connect(self.shutdown)
                    self._shutdown_hook = True
            entry = self.entries.get(name)
            existing = entry is not None
            if entry is None:
                entry = dict(users={}, pv=None, connected=False, value=None,
                             severity=None, timestamp=None, received=None)
                self.entries[name] = entry
            entry['users'][token] = (callback, connection_callback)
            if entry['pv'] is None:
                try:
                    factory = self.factory
                    if factory is None:
                        import epics
                        factory = epics.PV
                    entry['pv'] = factory(name, auto_monitor=True,
                        callback=lambda **kw: self._event(name, entry, **kw),
                        connection_callback=lambda **kw: self._connection(name, entry, **kw))
                except Exception:
                    self.entries.pop(name, None)
                    raise
            cached = dict(entry)
        if existing and callback and cached['connected'] and cached['received'] is not None:
            callback(pvname=name, value=cached['value'], severity=cached['severity'],
                     timestamp=cached['timestamp'])
        return Subscription(self, name, token)

    def _event(self, name, entry, value=None, severity=None, timestamp=None, **kw):
        with self.lock:
            if self.entries.get(name) is not entry or not entry['connected']:
                return
            self.event_count += 1
            entry.update(value=value, severity=severity, timestamp=timestamp,
                         received=time.monotonic())
            callbacks = [pair[0] for pair in entry['users'].values()]
        for callback in callbacks:
            if callback:
                try: callback(pvname=name, value=value, severity=severity, timestamp=timestamp)
                except Exception: pass  # Isolate consumers on the CA thread.

    def _connection(self, name, entry, conn=False, **kw):
        with self.lock:
            if self.entries.get(name) is not entry:
                return
            entry['connected'] = bool(conn)
            if not conn:
                entry.update(value=None, severity=None, timestamp=None, received=None)
            callbacks = [pair[1] for pair in entry['users'].values()]
        for callback in callbacks:
            if callback:
                try: callback(pvname=name, conn=conn)
                except Exception: pass

    def snapshot(self, name, token=None):
        with self.lock:
            e = self.entries.get(name, {})
            if token is not None and token not in e.get('users', {}):
                e = {}
            return {key:e.get(key) for key in ('connected','value','severity','timestamp','received')}

    def diagnostics(self):
        """Metadata only: do not copy waveform values or perform CA reads."""
        with self.lock:
            return self.event_count, [
                (name, len(entry["users"]), bool(entry["connected"]))
                for name,entry in sorted(self.entries.items())
            ]

    def release(self, name, token):
        with self.lock:
            e = self.entries.get(name)
            if e is None or token not in e['users']:
                return
            del e['users'][token]
            if e['users']:
                return
            del self.entries[name]
            pv = e['pv']
            if pv is not None and self.factory is None:
                self._enqueue_cleanup(pv)
                return
        if pv is not None:
            self._dispose(pv)

    def _enqueue_cleanup(self, pv):
        # Caller holds lock; queue insertion and shutdown sentinel are ordered.
        self._cleanup_queue.put(pv)
        if self._cleanup_worker is None:
            self._cleanup_worker = Thread(target=self._cleanup_loop,
                name='ecmc-ca-cleanup', daemon=True)
            self._cleanup_worker.start()

    def shutdown(self):
        """Retire all leases and drain CA cleanup before Qt/Python teardown."""
        with self.lock:
            if self._closed:
                return
            self._closed = True
            pvs = [e['pv'] for e in self.entries.values() if e['pv'] is not None]
            self.entries.clear()
            if self.factory is None:
                for pv in pvs:
                    self._enqueue_cleanup(pv)
                worker = self._cleanup_worker
                if worker is not None:
                    self._cleanup_queue.put(None)
            else:
                worker = None
        if self.factory is not None:
            for pv in pvs:
                try:
                    self._dispose(pv)
                except Exception:
                    pass
        if worker is not None:
            worker.join()

    @staticmethod
    def _dispose(pv):
        try:
            pv.clear_callbacks()
        finally:
            pv.disconnect()

    def _cleanup_loop(self):
        try:
            import epics
            epics.ca.use_initial_context()
        except Exception:
            pass
        while True:
            pv = self._cleanup_queue.get()
            if pv is None:
                return
            try:
                self._dispose(pv)
            except Exception:
                pass


shared_subscriptions = SubscriptionPool()
