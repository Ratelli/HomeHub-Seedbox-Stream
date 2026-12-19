
const HARDWARE_REFRESH_INTERVAL = 5000;


function updateHardwareDevice(device, uptime) {

    setText("hw-manufacturer", device?.manufacturer);
    setText("hw-brand", device?.brand);
    setText("hw-model", device?.model);
    setText("hw-android", device?.android_version);
    setText("hw-sdk", device?.android_sdk);
    setText("hw-architecture", device?.architecture);
    setText("hw-kernel", device?.kernel_version);
    setText("hw-uptime", uptime?.formatted);

}


function updateHardwareCPU(cpu) {

    setText("hw-cpu-total", cpu?.total_cores);
    setText("hw-cpu-online", cpu?.online_cores);
    setText("hw-cpu-available", cpu?.available_cores);

    setText(
        "hw-cpu-usage",
        cpu?.usage_percent == null
            ? "Indisponível"
            : formatUnit(cpu.usage_percent, "%")
    );

    const container = document.getElementById(
        "hw-cpu-cores"
    );

    container.replaceChildren();

    if (!cpu?.available) {
        return;
    }

    for (const core of cpu.cores ?? []) {

        const card = document.createElement("div");
        card.className = "cpu-core";

        const title = document.createElement("h3");
        title.textContent = `CPU ${core.id}`;

        const frequency = document.createElement("div");
        frequency.className = "cpu-frequency";

        frequency.textContent = core.online === false
            ? "Offline"
            : core.current_mhz == null ? "Indisponível" : formatUnit(core.current_mhz, "MHz", 1);

        const progress = document.createElement("div");
        progress.className = "progress";

        const fill = document.createElement("div");
        fill.className = "progress-fill";

        const percent = (
            core.online !== false &&
            core.current_mhz != null &&
            core.max_mhz > 0
        )
            ? core.current_mhz / core.max_mhz * 100
            : 0;

        fill.style.width = `${
            Math.min(100, Math.max(0, percent))
        }%`;

        const maximum = document.createElement("p");

        maximum.textContent = `Máx. ${
            formatUnit(core.max_mhz, "MHz", 1)
        }`;

        const status = document.createElement("p");

        status.textContent = core.online === null
            ? "Indisponível" : core.online ? "Online" : "Offline";

        status.className = core.online === null
            ? "" : core.online ? "text-green" : "text-red";

        if (core.current_mhz == null || !core.max_mhz) progress.style.display = "none";
        if (!core.max_mhz) maximum.textContent = "Máx. indisponível";
        progress.appendChild(fill);

        card.append(
            title,
            frequency,
            progress,
            maximum,
            status
        );

        container.appendChild(card);
    }

}


function updateHardwareMemory(memory) {

    setText(
        "hw-memory-percent",
        formatUnit(memory?.used_percent, "%")
    );

    setProgress(
        "hw-memory-bar",
        memory?.used_percent
    );

    setText(
        "hw-memory-total",
        memory?.suspect ? "Não confiável" : formatUnit(memory?.total_gib, "GiB")
    );

    setText(
        "hw-memory-used",
        formatUnit(memory?.used_gib, "GiB")
    );

    setText(
        "hw-memory-free",
        formatUnit(memory?.free_gib, "GiB")
    );

}


function updateHardwareStorage(storage) {

    setText(
        "hw-storage-percent",
        formatUnit(storage?.used_percent, "%")
    );

    setProgress(
        "hw-storage-bar",
        storage?.used_percent
    );

    setText(
        "hw-storage-total",
        formatUnit(storage?.total_gib, "GiB")
    );

    setText(
        "hw-storage-used",
        formatUnit(storage?.used_gib, "GiB")
    );

    setText(
        "hw-storage-free",
        formatUnit(storage?.free_gib, "GiB")
    );

    const colors = {
        normal: "green",
        warning: "yellow",
        critical: "red"
    };

    setColor(
        "hw-storage-percent",
        colors[storage?.status]
    );

}


function updateHardwareBattery(battery) {

    setText(
        "hw-battery-percent",
        formatUnit(battery?.percentage, "%", 0)
    );

    setColor("hw-battery-percent", batteryColor(battery?.percentage));

    setText(
        "hw-temperature",
        formatUnit(
            battery?.temperature_celsius, "°C", 1
        )
    );

    setText(
        "hw-voltage",
        formatUnit(battery?.voltage_v, "V", 3)
    );

    setText(
        "hw-current",
        formatUnit(battery?.current_ma, "mA")
    );

    setText(
        "hw-charge",
        formatUnit(battery?.charge_mah, "mAh")
    );

    setText(
        "hw-technology",
        battery?.technology
    );

    const health = {
        GOOD: "Boa",
        OVERHEAT: "Superaquecimento",
        DEAD: "Falha",
        OVER_VOLTAGE: "Sobretensão",
        COLD: "Temperatura baixa",
        UNKNOWN: "Desconhecida"
    };

    setText(
        "hw-health",
        health[battery?.health]
            ?? battery?.health
            ?? "Indisponível"
    );

    setColor(
        "hw-health",
        battery?.health === "GOOD"
            ? "green"
            : null
    );

    const charging = {
        CHARGING: "Carregando",
        DISCHARGING: "Descarregando",
        FULL: "Carga completa",
        NOT_CHARGING: "Não carregando"
    };

    setText(
        "hw-charging",
        charging[battery?.charging_status]
            ?? "Indisponível"
    );

    const plugged = {
        UNPLUGGED: "Desconectado",
        PLUGGED_AC: "Carregador",
        PLUGGED_USB: "USB",
        PLUGGED_WIRELESS: "Sem fio"
    };

    setText(
        "hw-plugged",
        plugged[battery?.plugged]
            ?? battery?.plugged
            ?? "Indisponível"
    );

    const thermal = {
        normal: "Normal",
        warning: "Atenção",
        critical: "Crítico",
        unavailable: "Indisponível"
    };

    const colors = {
        normal: "green",
        warning: "yellow",
        critical: "red"
    };

    setText(
        "hw-thermal",
        thermal[battery?.thermal_status]
            ?? "Indisponível"
    );

    setColor(
        "hw-temperature",
        colors[battery?.thermal_status]
    );

    setColor(
        "hw-thermal",
        colors[battery?.thermal_status]
    );

}


async function refreshHardware() {

    try {

        let data;

        try {
            data = await fetchJSON("/api/overview");

        } catch (error) {

            setText("hardware-status", "Sem conexão");
            setColor("hardware-status", "red");

            console.error("Erro na requisição:", error);

            return;
        }

        try {

            updateHardwareDevice(
                data.device,
                data.system_uptime
            );

            updateHardwareCPU(data.cpu);
            updateHardwareMemory(data.memory);
            updateHardwareStorage(data.storage);
            renderExternalStorage(
                "hardware-external-storage",
                data.storage_volumes,
                true
            );
            updateHardwareBattery(data.battery);

            setText(
                "hw-last-update",
                new Date(data.timestamp)
                    .toLocaleString("pt-BR")
            );

            setText(
                "hardware-status",
                "Servidor online"
            );

            setColor("hardware-status", "green");

        } catch (error) {

            setText(
                "hardware-status",
                "Erro de renderização"
            );

            setColor("hardware-status", "yellow");

            console.error(
                "Erro ao atualizar hardware:", error
            );
        }

    } finally {

        scheduleVisibleRefresh(
            refreshHardware,
            HARDWARE_REFRESH_INTERVAL
        );

    }

}


document.addEventListener(
    "DOMContentLoaded",
    refreshHardware
);

