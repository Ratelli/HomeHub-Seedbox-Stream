
const REFRESH_INTERVAL = 5000;

function setText(id, value) {
    const element = document.getElementById(id);

    if (element) {
        element.textContent = value ?? "--";
    }
}


function formatNumber(value, decimals = 2) {
    if (value === null || value === undefined) {
        return "--";
    }

    return Number(value).toLocaleString("pt-BR", {
        maximumFractionDigits: decimals
    });
}


function setProgress(id, value) {
    const element = document.getElementById(id);

    if (element) {
        const percent = Math.min(
            100, Math.max(0, Number(value) || 0)
        );

        element.style.width = `${percent}%`;
    }
}


function setColor(id, color) {
    const element = document.getElementById(id);

    if (element) {
        element.classList.remove(
            "text-green",
            "text-blue",
            "text-yellow",
            "text-red"
        );

        if (color) {
            element.classList.add(`text-${color}`);
        }
    }
}


function updateDevice(device) {
    if (!device?.available) {
        setText("device-model", "Dispositivo indisponível");
        return;
    }

    setText(
        "device-model",
        `${device.manufacturer} ${device.model} | Android ${device.android_version}`
    );
}


function updateMemory(memory) {
    if (memory?.suspect) {
        setText("memory-percent", "--");
        setText("memory-details", "RAM não confirmada pelo sistema");
        setProgress("memory-bar", 0);
        return;
    }
    setText(
        "memory-percent",
        `${formatNumber(memory?.used_percent)}%`
    );

    setProgress("memory-bar", memory?.used_percent);

    setText(
        "memory-details",
        `${formatNumber(memory?.used_gib)} / ${formatNumber(memory?.total_gib)} GiB utilizados`
    );
}


function updateStorage(storage) {
    setText(
        "storage-percent",
        `${formatNumber(storage?.used_percent)}%`
    );

    setProgress("storage-bar", storage?.used_percent);

    setText(
        "storage-details",
        `${formatNumber(storage?.free_gib)} GiB disponíveis`
    );

    const colors = {
        normal: "green",
        warning: "yellow",
        critical: "red"
    };

    setColor(
        "storage-percent",
        colors[storage?.status]
    );
}


function updateBattery(battery) {
    setText(
        "battery-percent",
        `${formatNumber(battery?.percentage)}%`
    );

    setProgress("battery-bar", battery?.percentage);
    const color = batteryColor(battery?.percentage);
    setColor("battery-percent", color);
    const bar = document.getElementById("battery-bar");
    if (bar) bar.style.backgroundColor = ({green:"#22c55e", yellow:"#eab308", red:"#ef4444"})[color] ?? "";

    const chargingStatus = {
        CHARGING: "Carregando",
        DISCHARGING: "Descarregando",
        FULL: "Carga completa",
        NOT_CHARGING: "Não carregando"
    };

    setText(
        "battery-status",
        chargingStatus[battery?.charging_status]
            || "Indisponível"
    );

    setText(
        "temperature",
        `${formatNumber(battery?.temperature_celsius, 1)} °C`
    );

    const thermalStatus = {
        normal: "Normal",
        warning: "Atenção",
        critical: "Crítico",
        unavailable: "Indisponível"
    };

    const thermalColors = {
        normal: "green",
        warning: "yellow",
        critical: "red"
    };

    setText(
        "thermal-status",
        thermalStatus[battery?.thermal_status]
            || "Indisponível"
    );

    setColor(
        "temperature",
        thermalColors[battery?.thermal_status]
    );

    setColor(
        "thermal-status",
        thermalColors[battery?.thermal_status]
    );
}


function updateCPU(cpu) {
    const container = document.getElementById("cpu-cores");

    container.replaceChildren();

    if (!cpu?.available) {
        setText("cpu-details", "CPU indisponível");
        return;
    }

    setText(
        "cpu-details",
        `${cpu.online_cores ?? "--"} de ${cpu.total_cores ?? "--"} núcleos online | ${cpu.architecture}`
    );

    for (const core of cpu.cores) {
        const percent = (
            core.current_mhz !== null && core.max_mhz > 0
        )
            ? Math.min(
                100,
                core.current_mhz / core.max_mhz * 100
            )
            : 0;

        const card = document.createElement("div");
        card.className = "cpu-core";

        const title = document.createElement("h3");
        title.textContent = `CPU ${core.id}`;

        const frequency = document.createElement("div");
        frequency.className = "cpu-frequency";
        frequency.textContent =
            core.online === false ? "Offline" : core.current_mhz == null ? "Indisponível" : `${formatNumber(core.current_mhz, 1)} MHz`;

        const progress = document.createElement("div");
        progress.className = "progress";

        const fill = document.createElement("div");
        fill.className = "progress-fill";
        fill.style.width = `${percent}%`;

        const maximum = document.createElement("p");
        maximum.textContent =
            `Máx. ${formatNumber(core.max_mhz, 1)} MHz`;

        if (core.current_mhz == null || !core.max_mhz) progress.style.display = "none";
        if (!core.max_mhz) maximum.textContent = "Máx. indisponível";
        progress.appendChild(fill);

        card.append(
            title,
            frequency,
            progress,
            maximum
        );

        container.appendChild(card);
    }
}


function formatSpeed(speed) {
    if (!speed || speed.bytes_per_second == null) {
        return "--";
    }

    if (speed.bytes_per_second >= 1000000) {
        return `${formatNumber(speed.mb_per_second)} MB/s`;
    }

    return `${formatNumber(speed.kb_per_second)} kB/s`;
}


function updateTransmission(transmission) {
    if (transmission?.integration === "pending") {
        setText("transmission-status", "Integração pendente");
        setColor("transmission-status", null);
        return;
    }
    const online = transmission?.available === true;

    setText(
        "transmission-status",
        online ? "Online" : "Indisponível"
    );

    setColor(
        "transmission-status",
        online ? "green" : "red"
    );

    setText(
        "upload-speed",
        formatSpeed(transmission?.upload_speed)
    );

    setText(
        "download-speed",
        formatSpeed(transmission?.download_speed)
    );

    const session = transmission?.display_accumulated;

    setText(
        "uploaded",
        formatUnit(session?.uploaded?.gb, "GB")
    );

    setText(
        "downloaded",
        formatUnit(session?.downloaded?.gb, "GB")
    );

    setText(
        "ratio",
        formatNumber(session?.ratio, 3)
    );

    setText(
        "active-torrents",
        transmission?.active_torrents
    );
}


function updateUptime(data) {
    setText(
        "system-uptime",
        data.system_uptime?.formatted
    );

    setText(
        "api-uptime",
        data.api_uptime?.formatted
    );
}


async function refreshDashboard() {
    try {
        const data = await fetchJSON("/api/overview");

        updateDevice(data.device);
        updateMemory(data.memory);
        updateStorage(data.storage);
        renderExternalStorage(
            "dashboard-external-storage",
            data.storage_volumes,
            false
        );
        updateBattery(data.battery);
        updateCPU(data.cpu);
        updateTransmission(data.transmission);
        updateUptime(data);

        setText("server-status", "Servidor online");
        setColor("server-status", "green");

        const timestamp = new Date(data.timestamp);

        setText(
            "last-update",
            timestamp.toLocaleString("pt-BR")
        );

    } catch (error) {
        console.error("Erro ao atualizar dashboard:", error);

        setText("server-status", "Sem conexão");
        setColor("server-status", "red");

    } finally {
        scheduleVisibleRefresh(refreshDashboard, REFRESH_INTERVAL);
    }
}


document.addEventListener(
    "DOMContentLoaded",
    refreshDashboard
);

