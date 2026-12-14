import json
import threading
import time

from . import history_store as store
from .monitor import collect
from .native_transmission_service import history_snapshot
from .filecore.runtime import maintenance as file_maintenance

CLEANUP_INTERVAL = 3600


def collect_metrics():
    def available(name):
        data = collect(name)
        return data if data.get("available") is True else {}

    cpu = available("cpu")
    memory = available("memory")
    battery = available("battery")
    storage = available("storage")
    cores = cpu.get("cores")
    result = {
        "recorded_at": int(time.time()),
        "memory_total_gib": memory.get("total_gib"),
        "memory_used_gib": memory.get("used_gib"),
        "memory_free_gib": memory.get("free_gib"),
        "memory_used_percent": memory.get("used_percent"),
        "cpu_cores_json": json.dumps(cores) if cores else None,
        "battery_percentage": battery.get("percentage"),
        "battery_temperature": battery.get("temperature_celsius"),
        "battery_voltage": battery.get("voltage_v"),
        "battery_current": battery.get("current_ma"),
        "battery_charge_mah": battery.get("charge_mah"),
        "battery_charging_status": battery.get("charging_status"),
        "storage_total_gib": storage.get("total_gib"),
        "storage_used_gib": storage.get("used_gib"),
        "storage_free_gib": storage.get("free_gib"),
        "storage_used_percent": storage.get("used_percent"),
        "transmission_available": 0,
    }
    # Never manufacture samples when all sensors failed.
    if not any(result[key] is not None for key in (
        "memory_used_percent", "battery_percentage", "battery_temperature",
        "storage_used_percent", "cpu_cores_json"
    )):
        raise RuntimeError("No monitoring data available")
    # A busy RPC or failed query is missing data, never fabricated zero traffic.
    transmission = history_snapshot()
    if transmission.get("available") is True:
        result.update({
            "transmission_available": 1,
            "upload_bytes_per_second": transmission["upload_speed"]["bytes_per_second"],
            "download_bytes_per_second": transmission["download_speed"]["bytes_per_second"],
            "uploaded_bytes": transmission["display_accumulated"]["uploaded"]["bytes"],
            "downloaded_bytes": transmission["display_accumulated"]["downloaded"]["bytes"],
            "ratio": transmission["display_accumulated"]["ratio"],
            "torrent_count": transmission["torrent_count"],
            "active_torrents": transmission["active_torrents"],
            "paused_torrents": transmission["paused_torrents"],
        })
    return result


class HistoryCollector:
    def __init__(self, app, db_path=store.HISTORY_DB_PATH, interval=store.HISTORY_INTERVAL_SECONDS):
        if interval <= 0:
            raise ValueError("Invalid collection interval")
        self.app = app
        self.db_path = db_path
        self.interval = interval
        self.next_sample = 0.0
        self.stop_event = threading.Event()
        self.thread = None
        self.last_error = False
        self.sampling_paused = False
        self.sampling_lock = threading.Lock()
        self.next_cleanup = 0.0
        self.next_file_cleanup = 0.0

    def prepare(self):
        mode = store.initialize_database(self.db_path)
        if mode.lower() != "wal":
            raise RuntimeError("History WAL mode not available")
        store.cleanup_old_metrics(db_path=self.db_path)
        self.next_cleanup = time.monotonic() + CLEANUP_INTERVAL

    def start(self):
        if self.thread is not None or self.stop_event.is_set():
            raise RuntimeError("Collector already used")
        self.thread = threading.Thread(target=self.run, name="HomeHub-History", daemon=True)
        self.thread.start()

    def is_alive(self):
        return self.thread is not None and self.thread.is_alive()

    def set_sampling(self, enabled):
        # Do not stop this worker: it also protects external torrents and runs maintenance.
        if not self.sampling_lock.acquire(blocking=False):
            return False
        try:
            if self.stop_event.is_set() or not self.is_alive():
                raise RuntimeError("History worker unavailable")
            self.sampling_paused = not enabled
            return True
        finally:
            self.sampling_lock.release()

    def request_stop(self):
        self.stop_event.set()

    def join(self, timeout=15):
        if self.thread is not None and self.thread.ident is not None:
            self.thread.join(timeout)
            if self.thread.is_alive():
                raise RuntimeError("History collector shutdown not confirmed")

    def run(self):
        # Each worker owns its Flask context and SQLite connections.
        with self.app.app_context():
            while not self.stop_event.is_set():
                started = time.monotonic()
                # Run storage protection even with sampling paused or hardware sensors unavailable.
                from .torrent_manager_beta import check_external_activity, resume_startup_pending
                try:
                    check_external_activity()
                    resume_startup_pending()
                except Exception:
                    self.app.logger.warning("External torrent guard blocked activity")
                with self.sampling_lock:
                    if not self.sampling_paused and not self.stop_event.is_set() and time.monotonic() >= self.next_sample:
                        try:
                            interval = store.load_settings(self.db_path)["history_interval_seconds"]
                            now = time.monotonic()
                            if (self.next_sample <= 0 or interval != self.interval
                                    or now >= self.next_sample + interval):
                                self.next_sample = now + interval
                            else:
                                self.next_sample += interval
                            self.interval = interval
                            metrics = collect_metrics()
                            if self.stop_event.is_set():
                                break
                            collected = time.monotonic()
                            store.save_metrics(metrics, self.db_path)
                            finished = time.monotonic()
                            if (finished >= self.next_sample
                                    or self.next_sample < collected + self.interval * 0.8):
                                self.next_sample = max(finished, collected + self.interval)
                            self.last_error = False
                        except Exception:
                            self.next_sample = time.monotonic() + 5
                            if not self.last_error:
                                self.app.logger.exception("History collection failed")
                            self.last_error = True

                if not self.stop_event.is_set() and time.monotonic() >= self.next_cleanup:
                    try:
                        store.cleanup_old_metrics(db_path=self.db_path)
                        self.next_cleanup = time.monotonic() + CLEANUP_INTERVAL
                    except Exception:
                        self.app.logger.exception("History cleanup failed")
                        self.next_cleanup = time.monotonic() + 60

                if not self.stop_event.is_set() and time.monotonic() >= self.next_file_cleanup:
                    # Reuse existing worker; no additional permanent service.
                    if file_maintenance(self.app):
                        self.next_file_cleanup = time.monotonic() + 3600
                    else:
                        self.next_file_cleanup = time.monotonic() + 60

                elapsed = time.monotonic() - started
                # Avoid catch-up bursts after sleep or slow storage.
                delay = max(0.1, 5 - elapsed)
                if not self.sampling_paused:
                    delay = min(delay, max(0.1, self.next_sample - time.monotonic()))
                self.stop_event.wait(delay)
