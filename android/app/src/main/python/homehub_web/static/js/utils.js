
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


function formatUnit(value, unit, decimals = 2) {
    if (value === null || value === undefined) {
        return "--";
    }

    return `${formatNumber(value, decimals)} ${unit}`;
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


function formatSpeed(speed) {
    if (!speed || speed.bytes_per_second == null) {
        return "--";
    }

    if (speed.bytes_per_second >= 1000000) {
        return formatUnit(
            speed.mb_per_second, "MB/s"
        );
    }

    return formatUnit(
        speed.kb_per_second, "kB/s"
    );
}


async function fetchJSON(url) {
    const response = await fetch(url, {
        cache: "no-store",
        signal: AbortSignal.timeout(20000)
    });

    if (response.status === 401) {

        window.location.replace("/login");

        throw new Error("Sessão expirada");
    }

    if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
    }

    return response.json();
}


function formatDuration(value) {

    if (value == null || !Number.isFinite(Number(value))) {
        return "--";
    }

    let seconds = Math.max(
        0, Math.floor(Number(value))
    );

    const days = Math.floor(seconds / 86400);
    seconds %= 86400;

    const hours = Math.floor(seconds / 3600);
    seconds %= 3600;

    const minutes = Math.floor(seconds / 60);
    seconds %= 60;

    return `${days}d ${hours}h ${minutes}m ${seconds}s`;
}



function getCsrfToken() {

    return document.querySelector(
        'meta[name="csrf-token"]'
    )?.content ?? "";
}


// Persistencia das preferencias de visualizacao.

function persistSelectPreferences(page, ids) {
    for (const id of ids) {
        const select = document.getElementById(id);

        if (!select) {
            continue;
        }

        const key = `ahs:preferences:v1:${page}:${id}`;

        try {
            const saved = localStorage.getItem(key);

            const valid = Array.from(select.options).some(
                option => option.value === saved
            );

            if (valid) {
                select.value = saved;
            }
        } catch {
            // Mantem o funcionamento caso o storage esteja indisponivel.
        }

        select.addEventListener("change", () => {
            try {
                localStorage.setItem(key, select.value);
            } catch {
                // A indisponibilidade do storage nao impede a ordenacao.
            }
        });
    }
}


// Agendamento de consultas periodicas em abas visiveis.

function scheduleVisibleRefresh(callback, delay) {

    let timer = null;
    let active = true;

    function clearTimer() {

        if (timer !== null) {

            clearTimeout(timer);
            timer = null;
        }
    }

    function cancel() {

        active = false;

        clearTimer();

        document.removeEventListener(
            "visibilitychange",
            onVisibilityChange
        );
    }

    function run() {

        if (!active) {
            return;
        }

        clearTimer();

        if (document.hidden) {
            return;
        }

        cancel();

        callback();
    }

    function onVisibilityChange() {

        if (document.hidden) {

            clearTimer();

        } else {

            run();
        }
    }

    document.addEventListener(
        "visibilitychange",
        onVisibilityChange
    );

    if (!document.hidden) {

        timer = setTimeout(run, delay);
    }

    return cancel;
}


function cancelVisibleRefresh(cancel) {

    if (typeof cancel === "function") {

        cancel();
    }
}


// Renderizacao compartilhada dos armazenamentos externos.

const externalStorageViews = new WeakMap();


function renderExternalStorage(
    anchorId,
    storageData,
    detailed = false
) {

    const anchor = document.getElementById(anchorId);

    if (!anchor) {
        return;
    }

    const volumes = Array.isArray(storageData?.volumes)
        ? storageData.volumes.filter(
            volume => volume?.type === "external"
        )
        : [];

    const pending = storageData?.integration === "pending";
    const discoveryFailed =
        storageData?.discovery_available === false;

    const signature = JSON.stringify([
        volumes,
        discoveryFailed,
        pending,
        detailed
    ]);

    const previous = externalStorageViews.get(anchor);

    if (previous?.signature === signature) {
        return;
    }

    for (const node of previous?.nodes ?? []) {
        node.remove();
    }

    const nodes = [];

    function create(tag, classes = "", value = null) {

        const element = document.createElement(tag);

        if (classes) {
            element.className = classes;
        }

        if (value !== null) {
            element.textContent = value;
        }

        return element;
    }

    function addDetail(grid, label, value) {

        const item = create("div", "detail-item");

        item.append(
            create("span", "", label),
            create("strong", "", value)
        );

        grid.append(item);
    }

    function insert(card) {

        anchor.before(card);
        nodes.push(card);
    }

    const colors = {
        normal: "green",
        warning: "yellow",
        critical: "red"
    };

    for (const [index, volume] of volumes.entries()) {

        const card = create("article", "card");

        const name = volumes.length > 1
            ? `Armazenamento externo ${index + 1}`
            : "Armazenamento externo";

        card.append(
            create(detailed ? "h2" : "h3", "", anchorId === "dashboard-external-storage" ? name.replace("Armazenamento", "Armaz.") : name)
        );

        const available = volume.available === true;

        const color = available
            ? colors[volume.status] ?? ""
            : "yellow";

        const metric = create(
            "div",
            "metric-value",
            available
                ? formatUnit(volume.used_percent, "%")
                : "--"
        );

        if (color) {
            metric.classList.add(`text-${color}`);
        }

        card.append(metric);

        const progress = create("div", "progress");

        const fill = create(
            "div",
            "progress-fill green"
        );

        const percent = available
            ? Math.min(
                100,
                Math.max(
                    0,
                    Number(volume.used_percent) || 0
                )
            )
            : 0;

        fill.style.width = `${percent}%`;

        progress.append(fill);
        card.append(progress);

        const access = !available
            ? "Indisponivel"
            : volume.readable && volume.writable
                ? "Leitura e escrita"
                : volume.readable
                    ? "Somente leitura"
                    : "Acesso restrito";

        if (detailed) {

            const grid = create("div", "details-grid");

            addDetail(
                grid,
                "Total",
                formatUnit(volume.total_gib, "GiB")
            );

            addDetail(
                grid,
                "Utilizado",
                formatUnit(volume.used_gib, "GiB")
            );

            addDetail(
                grid,
                "Disponivel",
                formatUnit(volume.free_gib, "GiB")
            );

            addDetail(
                grid,
                "Sistema de arquivos",
                volume.filesystem ?? "--"
            );

            addDetail(
                grid,
                "Acesso",
                access
            );

            addDetail(
                grid,
                "Volume",
                volume.volume_id ?? "--"
            );

            card.append(grid);

        } else {

            card.append(
                create(
                    "p",
                    "",
                    available
                        ? `${formatUnit(volume.free_gib, "GiB")} disponíveis`
                        : "Armazenamento indisponível"
                )
            );

            if (available && !volume.writable) {

                card.append(
                    create("p", "text-yellow", access)
                );
            }
        }

        insert(card);
    }

    if (!discoveryFailed && volumes.length === 0) {
        const card = create("article", "card");
        card.append(create(detailed ? "h2" : "h3", "", "Armazenamentos externos"),
            create("p", "section-note", "Nenhum volume externo identificado."));
        insert(card);
    }

    if (discoveryFailed) {

        const card = create("article", "card");

        card.append(
            create(
                detailed ? "h2" : "h3",
                "",
                "Armazenamentos externos"
            ),
            create(
                "p",
                "text-yellow",
                pending ? "Armazenamento externo: integração pendente." : "Não foi possível consultar os volumes externos."
            )
        );

        insert(card);
    }

    externalStorageViews.set(anchor, {
        signature,
        nodes
    });
}

function batteryColor(value) {
    if (value == null || !Number.isFinite(Number(value))) return null;
    return value >= 51 ? "green" : value >= 21 ? "yellow" : "red";
}
