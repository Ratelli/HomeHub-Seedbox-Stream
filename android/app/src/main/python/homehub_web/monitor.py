import os
import platform
import time
from datetime import datetime
from pathlib import Path

from flask import Blueprint, current_app, jsonify
from java import jclass
from .storage_access import snapshot

monitor_bp = Blueprint("monitor", __name__, url_prefix="/api")
GIB = 1024 ** 3
CPU_PATH = Path("/sys/devices/system/cpu")


def context():
    return current_app.extensions["homehub_monitor"]["context"]


def install_monitor(app, android_context):
    app.extensions["homehub_monitor"] = {
        "context": android_context,
        "started": time.monotonic(),
    }
    app.register_blueprint(monitor_bp)


def device():
    build = jclass("android.os.Build")
    version = jclass("android.os.Build$VERSION")
    return {
        "available": True,
        "manufacturer": build.MANUFACTURER,
        "brand": build.BRAND,
        "model": build.MODEL,
        "android_version": ("7.1 (API 25)" if version.SDK_INT == 25 and
                            not str(version.RELEASE).startswith("7.1") else version.RELEASE),
        "reported_release": str(version.RELEASE),
        "android_sdk": str(version.SDK_INT),
        "architecture": platform.machine(),
        "kernel_version": platform.release(),
    }


def capacity(total, available):
    if total <= 0 or not 0 <= available <= total:
        raise ValueError("Invalid capacity")
    used = total - available
    return {
        "available": True,
        "total_gib": round(total / GIB, 2),
        "used_gib": round(used / GIB, 2),
        "free_gib": round(available / GIB, 2),
        "used_percent": round(used / total * 100, 2),
    }


def memory():
    manager = context().getSystemService("activity")
    info = jclass("android.app.ActivityManager$MemoryInfo")()
    manager.getMemoryInfo(info)
    # Conservative anomaly filter for implausible 32-bit Android firmware.
    # This is a display policy, not a claim about physical installed RAM.
    if platform.machine().lower().startswith("armv7") and info.totalMem > 64 * GIB:
        return {"available": False, "suspect": True,
                "message": "RAM informada pelo sistema não confiável"}
    return capacity(info.totalMem, info.availMem)


def storage():
    path = context().getFilesDir().getAbsolutePath()
    stats = jclass("android.os.StatFs")(path)
    result = capacity(stats.getTotalBytes(), stats.getAvailableBytes())
    percent = result["used_percent"]
    result["status"] = "critical" if percent >= 90 else "warning" if percent >= 75 else "normal"
    return result


def battery():
    bm = jclass("android.os.BatteryManager")
    intent_class = jclass("android.content.Intent")
    intent_filter = jclass("android.content.IntentFilter")
    intent = context().registerReceiver(None, intent_filter(intent_class.ACTION_BATTERY_CHANGED))
    if intent is None or not intent.getBooleanExtra(bm.EXTRA_PRESENT, False):
        return {"available": False, "thermal_status": "unavailable", "message": "Bateria nao identificada"}

    missing = -2147483648
    def extra(key):
        value = intent.getIntExtra(key, missing)
        return None if value == missing else value

    level = extra(bm.EXTRA_LEVEL)
    scale = extra(bm.EXTRA_SCALE)
    percentage = round(level / scale * 100, 2) if level is not None and scale is not None and scale > 0 and 0 <= level <= scale else None
    raw_temp = extra(bm.EXTRA_TEMPERATURE)
    temperature = raw_temp / 10 if raw_temp is not None else None
    voltage = extra(bm.EXTRA_VOLTAGE)
    manager = context().getSystemService("batterymanager")

    def property_value(key):
        try:
            value = manager.getIntProperty(key)
            return None if value == missing else round(value / 1000, 2)
        except Exception:
            return None

    charging = {2: "CHARGING", 3: "DISCHARGING", 4: "NOT_CHARGING", 5: "FULL"}
    health = {1: "UNKNOWN", 2: "GOOD", 3: "OVERHEAT", 4: "DEAD", 5: "OVER_VOLTAGE", 6: "UNSPECIFIED_FAILURE", 7: "COLD"}
    plugged = {0: "UNPLUGGED", 1: "PLUGGED_AC", 2: "PLUGGED_USB", 4: "PLUGGED_WIRELESS", 8: "PLUGGED_DOCK"}
    thermal = "unavailable" if temperature is None else "critical" if temperature >= 45 else "warning" if temperature >= 40 else "normal"
    return {
        "available": True,
        "percentage": percentage,
        "health": health.get(extra(bm.EXTRA_HEALTH)),
        "technology": intent.getStringExtra(bm.EXTRA_TECHNOLOGY),
        "charging_status": charging.get(extra(bm.EXTRA_STATUS)),
        "plugged": plugged.get(extra(bm.EXTRA_PLUGGED)),
        "temperature_celsius": temperature,
        "voltage_v": round(voltage / 1000, 3) if voltage is not None and voltage > 0 else None,
        "current_ma": property_value(bm.BATTERY_PROPERTY_CURRENT_NOW),
        "charge_mah": property_value(bm.BATTERY_PROPERTY_CHARGE_COUNTER),
        "thermal_status": thermal,
    }


def cpu_list(path):
    try:
        result = set()
        for part in path.read_text().strip().split(","):
            bounds = part.split("-")
            first = int(bounds[0])
            last = int(bounds[-1])
            if not 0 <= first <= last <= 4095:
                return None
            result.update(range(first, last + 1))
        return sorted(result)
    except (OSError, ValueError):
        return None


def frequency(path):
    try:
        value = int(path.read_text().strip())
        return round(value / 1000, 2) if value > 0 else None
    except (OSError, ValueError):
        return None



def _cpu_count(read):
    try:
        n=read()
        return n if type(n) is int and 0<n<=4096 else None
    except (AttributeError, OSError, NotImplementedError, ValueError, TypeError, KeyError):
        return None


def cpu():
    possible=cpu_list(CPU_PATH/'possible') or cpu_list(CPU_PATH/'present')
    online=cpu_list(CPU_PATH/'online')
    total=len(possible) if possible else _cpu_count(lambda:os.sysconf('SC_NPROCESSORS_CONF'))
    total=total or _cpu_count(lambda:os.cpu_count())
    count=len(online) if online else _cpu_count(lambda:os.sysconf('SC_NPROCESSORS_ONLN'))
    allowed=_cpu_count(lambda:len(os.sched_getaffinity(0)))
    if total and count and count>total:
        count=None
    # Only explicit IDs determine which cores are online when counts differ.
    ids=possible or list(range(total or 0)) or online or []
    cores=[]
    for core in ids:
        base=CPU_PATH/f'cpu{core}'
        state=core in online if online else None
        if state is None:
            try:
                state={'0':False,'1':True}.get((base/'online').read_text().strip())
            except (OSError,ValueError):
                pass
            if state is None and count and count==total:
                state=True
        directory=base/'cpufreq'
        policy=CPU_PATH/'cpufreq'/f'policy{core}'
        current=None
        if state is not False:
            current=(frequency(directory/'scaling_cur_freq') or frequency(directory/'cpuinfo_cur_freq')
                     or frequency(policy/'scaling_cur_freq'))
        maximum=frequency(directory/'cpuinfo_max_freq') or frequency(policy/'cpuinfo_max_freq')
        cores.append(dict(id=core,online=state,current_mhz=current,max_mhz=maximum))
    if count is None and possible and all(c['online'] is not None for c in cores):
        count=sum(c['online'] for c in cores)
    return dict(available=bool(cores or count),architecture=platform.machine(),total_cores=total,
                online_cores=count,available_cores=allowed,usage_percent=None,cores=cores)


def uptime(seconds):
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, sec = divmod(rest, 60)
    return {"available": True, "seconds": seconds, "minutes": round(seconds / 60, 2), "hours": round(seconds / 3600, 2), "days": round(seconds / 86400, 2), "formatted": f"{days}d {hours}h {minutes}m {sec}s"}


def system_uptime():
    return uptime(jclass("android.os.SystemClock").elapsedRealtime() / 1000)


def api_uptime():
    return uptime(time.monotonic() - current_app.extensions["homehub_monitor"]["started"])


def storage_volumes():
    return snapshot(context(), collect("storage"))


def transmission():
    from .native_transmission_service import snapshot
    return snapshot()


COLLECTORS = {"device": device, "cpu": cpu, "memory": memory, "storage": storage, "battery": battery, "system_uptime": system_uptime, "api_uptime": api_uptime, "storage_volumes": storage_volumes, "transmission": transmission}


def collect(name):
    try:
        return COLLECTORS[name]()
    except Exception:
        current_app.logger.exception("Monitoring unavailable: %s", name)
        return {"available": False, "message": "Informacao indisponivel"}


def timestamp():
    return datetime.now().astimezone().isoformat()


@monitor_bp.get("/status")
def status():
    return jsonify(status="online", timestamp=timestamp())


@monitor_bp.get("/overview")
def overview():
    return jsonify(status="online", timestamp=timestamp(), **{name: collect(name) for name in COLLECTORS})


for path, name in {"/device": "device", "/cpu": "cpu", "/memory": "memory", "/storage": "storage", "/storage/volumes": "storage_volumes", "/battery": "battery", "/uptime": "api_uptime", "/system/uptime": "system_uptime"}.items():
    monitor_bp.add_url_rule(path, endpoint=name, view_func=lambda name=name: jsonify(collect(name)), methods=["GET"])
