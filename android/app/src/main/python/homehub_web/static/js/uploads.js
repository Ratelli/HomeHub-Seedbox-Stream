(() => {

    const queue = [];

    const MAX_QUEUE_ITEMS = 100;

    let running = false;
    let active = null;
    let activeRequest = null;
    let selectedTarget = null;
    let pickerTarget = null;

    const element = id =>
        document.getElementById(id);


    const labels = {
        queued: "Na fila",
        uploading: "Enviando",
        finalizing: "Finalizando",
        completed: "Concluído",
        failed: "Falha",
        cancelled: "Cancelado",
        uncertain: "Resultado não confirmado"
    };


    function makeElement(tag, className, text) {

        const node = document.createElement(tag);

        if (className) {
            node.className = className;
        }

        if (text !== undefined) {
            node.textContent = text;
        }

        return node;
    }


    function destinationLabel(target) {

        let name = "Arquivos gerais";

        if (target.root !== "files") {

            const volume = target.root.replace(
                /^files-external-/,
                ""
            );

            name = "Externo (" + volume + ") / " + name;
        }

        return target.path
            ? name + " / " + target.path
            : name;
    }


    function validTarget(target) {

        return Boolean(
            target &&
            typeof target.path === "string" &&
            (
                target.root === "files" ||
                (
                    target.can_upload === true &&
                    typeof target.root === "string" &&
                    /^files-external-[A-Za-z0-9-]{1,64}$/.test(
                        target.root
                    )
                )
            )
        );
    }


    function updateDestination(target) {

        selectedTarget = validTarget(target) ? {
            root: target.root,
            path: target.path,
            can_upload: true,
            max_file_size_bytes:
                target.max_file_size_bytes ?? null
        } : null;

        setText(
            "upload-destination",

            selectedTarget
                ? destinationLabel(selectedTarget)
                : "Selecione uma pasta em Arquivos gerais"
        );

        element("upload-select").disabled =
            !selectedTarget;

        element("upload-drop-zone").classList.toggle(
            "unavailable",
            !selectedTarget
        );
    }


    document.addEventListener(
        "ahs:directory-changed",
        event => updateDestination(event.detail)
    );


    function formatBytes(bytes) {

        const units = [
            "B", "KiB", "MiB", "GiB", "TiB"
        ];

        let index = 0;
        let value = Math.max(0, bytes);

        while (
            value >= 1024 &&
            index < units.length - 1
        ) {

            value /= 1024;
            index++;
        }

        return formatNumber(value, 2)
            + " " + units[index];
    }


    function formatTime(seconds) {

        if (!Number.isFinite(seconds)) {
            return "--";
        }

        seconds = Math.max(
            0,
            Math.floor(seconds)
        );

        const hours = Math.floor(seconds / 3600);

        const minutes = Math.floor(
            seconds % 3600 / 60
        );

        const remaining = seconds % 60;

        return [
            hours,
            minutes,
            remaining
        ].map(value =>
            String(value).padStart(2, "0")
        ).join(":");
    }


    function isFinished(item) {

        return [
            "completed",
            "failed",
            "cancelled",
            "uncertain"
        ].includes(item.status);
    }


    function refreshSummary() {

        const waiting = queue.filter(
            item => item.status === "queued"
        ).length;

        const completed = queue.filter(
            item => item.status === "completed"
        ).length;

        const errors = queue.filter(
            item => [
                "failed",
                "cancelled",
                "uncertain"
            ].includes(item.status)
        ).length;

        element("upload-start").disabled =
            running || waiting === 0;

        element("upload-clear").disabled =
            running || !queue.some(isFinished);

        setText(
            "upload-summary",
            queue.length
                ? `${waiting} na fila | ` +
                  `${completed} concluídos | ` +
                  `${active ? 1 : 0} em execução | ` +
                  `${errors} não concluídos`
                : "Nenhuma transferência na fila."
        );
    }


    function updateItem(item) {

        const elapsed = item.startedAt
            ? (
                (item.finishedAt || performance.now())
                - item.startedAt
            ) / 1000
            : 0;

        const percentage = item.size > 0
            ? Math.min(
                100,
                item.loaded / item.size * 100
            )
            : 0;

        const speed = elapsed > 0
            ? item.loaded / elapsed
            : 0;

        const remaining = speed > 0
            ? (item.size - item.loaded) / speed
            : Infinity;

        const finalPercentage = [
            "completed",
            "finalizing"
        ].includes(item.status)
            ? 100
            : percentage;

        item.nodes.status.textContent =
            labels[item.status];

        item.nodes.status.dataset.status =
            item.status;

        item.nodes.progress.value =
            finalPercentage;

        item.nodes.percent.textContent =
            formatNumber(finalPercentage, 1) + "%";

        item.nodes.bytes.textContent =
            `${formatBytes(item.loaded)} de ` +
            formatBytes(item.size);

        item.nodes.speed.textContent =
            ["uploading", "completed"].includes(
                item.status
            ) && speed > 0
                ? formatBytes(speed) + "/s"
                : "--";

        item.nodes.elapsed.textContent =
            item.startedAt
                ? formatTime(elapsed)
                : "--";

        item.nodes.remaining.textContent =
            item.status === "uploading"
                ? formatTime(remaining)
                : "--";

        item.nodes.message.textContent =
            item.message || "";

        item.nodes.cancel.disabled =
            !["queued", "uploading"].includes(
                item.status
            );

        item.nodes.cancel.textContent =
            item.status === "queued"
                ? "Remover da fila"
                : "Cancelar envio";

        item.nodes.cancel.hidden =
            isFinished(item);
    }


    function createMetric(container, label) {

        const metric = makeElement(
            "div",
            "upload-metric"
        );

        const value = makeElement(
            "strong",
            "",
            "--"
        );

        metric.append(
            makeElement("small", "", label),
            value
        );

        container.append(metric);

        return value;
    }


    function createItem(file, target) {

        const item = {
            file,
            name: file.name,
            size: file.size,
            root: target.root,
            path: target.path,
            loaded: 0,
            startedAt: null,
            finishedAt: null,
            status: "queued",
            message: "",
            nodes: {}
        };

        const row = makeElement(
            "article",
            "upload-item"
        );

        const header = makeElement(
            "div",
            "upload-item-header"
        );

        const info = makeElement(
            "div",
            "upload-item-info"
        );

        const name = makeElement(
            "strong",
            "upload-item-name",
            item.name
        );

        const status = makeElement(
            "small",
            "upload-item-status"
        );

        const percent = makeElement(
            "strong",
            "upload-percent",
            "0%"
        );

        const destination = makeElement(
            "small",
            "upload-item-destination",
            "Destino: " + destinationLabel(item)
        );

        info.append(
            name,
            destination,
            status
        );

        header.append(info, percent);

        const progress = makeElement(
            "progress",
            "upload-progress"
        );

        progress.max = 100;
        progress.value = 0;

        progress.setAttribute(
            "aria-label",
            `Progresso de ${item.name}`
        );

        const metrics = makeElement(
            "div",
            "upload-metrics"
        );

        const bytes = createMetric(
            metrics, "Transferido"
        );

        const speed = createMetric(
            metrics, "Velocidade média"
        );

        const elapsed = createMetric(
            metrics, "Tempo decorrido"
        );

        const remaining = createMetric(
            metrics, "Tempo restante estimado"
        );

        const message = makeElement(
            "p",
            "upload-message"
        );

        const cancel = makeElement(
            "button",
            "upload-cancel-button"
        );

        cancel.type = "button";

        cancel.addEventListener("click", () => {

            if (item.status === "queued") {

                item.status = "cancelled";
                item.message = "Removido da fila.";
                item.file = null;

                updateItem(item);
                refreshSummary();

            } else if (
                active === item &&
                item.status === "uploading" &&
                activeRequest
            ) {

                if (window.confirm(
                    "Cancelar o envio deste arquivo?"
                )) {

                    activeRequest.abort();
                }
            }
        });

        item.nodes = {
            row,
            status,
            percent,
            progress,
            bytes,
            speed,
            elapsed,
            remaining,
            message,
            cancel
        };

        row.append(
            header,
            progress,
            metrics,
            message,
            cancel
        );

        element("upload-queue").append(row);

        updateItem(item);

        return item;
    }


    function addFiles(files, target) {

        if (!validTarget(target)) {

            return;
        }

        for (const file of files) {

            if (queue.length >= MAX_QUEUE_ITEMS) {

                window.alert(
                    "Limite de 100 itens na fila. " +
                    "Limpe as transferências finalizadas."
                );

                break;
            }

            const item = createItem(file, target);

            const limit = target.max_file_size_bytes;

            if (
                Number.isSafeInteger(limit) &&
                limit > 0 &&
                file.size > limit
            ) {

                item.status = "failed";

                item.message =
                    "Arquivo excede o limite do armazenamento: "
                    + limit.toLocaleString("pt-BR")
                    + " bytes por arquivo.";

                item.file = null;

                updateItem(item);
            }

            queue.push(item);
        }

        refreshSummary();
    }


    function sendFile(item) {

        return new Promise(resolve => {

            const request = new XMLHttpRequest();

            activeRequest = request;

            item.startedAt = performance.now();
            item.status = "uploading";

            updateItem(item);

            const params = new URLSearchParams({
                root: item.root,
                path: item.path,
                filename: item.name,
                size: String(item.size)
            });

            let settled = false;

            const finish = (status, message) => {

                if (settled) {
                    return;
                }

                settled = true;

                item.status = status;
                item.message = message;
                item.finishedAt = performance.now();

                activeRequest = null;

                if (status === "completed") {
                    item.loaded = item.size;
                }

                item.file = null;

                updateItem(item);

                resolve(status);
            };


            request.upload.addEventListener(
                "progress",
                event => {

                    if (settled) {
                        return;
                    }

                    item.loaded = Math.min(
                        event.loaded,
                        item.size
                    );

                    updateItem(item);
                }
            );


            request.upload.addEventListener(
                "load",
                () => {

                    if (settled) {
                        return;
                    }

                    item.loaded = item.size;
                    item.status = "finalizing";

                    item.message =
                        "Aguardando confirmação do servidor.";

                    updateItem(item);
                }
            );


            request.addEventListener("load", () => {

                let result = null;

                try {

                    result = JSON.parse(
                        request.responseText
                    );

                } catch {

                    result = null;
                }

                if (
                    request.status === 201 &&
                    result?.success === true &&
                    (
                        (result.root_id ?? "files")
                        === item.root
                    ) &&
                    result.filename === item.name &&
                    result.directory === item.path &&
                    result.path === (
                        item.path
                            ? item.path + "/" + item.name
                            : item.name
                    ) &&
                    result.size_bytes === item.size &&
                    /^[a-f0-9]{64}$/i.test(
                        result.sha256 || ""
                    )
                ) {

                    finish(
                        "completed",
                        `SHA-256: ${result.sha256}`
                    );

                    return;
                }

                if (request.status === 401) {

                    finish(
                        "failed",
                        "Sessão expirada. Entre novamente."
                    );

                    return;
                }

                if (
                    request.status >= 200 &&
                    request.status < 300
                ) {

                    finish(
                        "uncertain",
                        "Resposta inesperada. " +
                        "Confira o explorador antes de reenviar."
                    );

                    return;
                }

                finish(
                    "failed",
                    result?.message ||
                    `Erro HTTP ${request.status}. ` +
                    "Confira o destino antes de reenviar."
                );
            });


            request.addEventListener("error", () => {

                finish(
                    "uncertain",
                    "Conexão interrompida. " +
                    "Confira o destino antes de reenviar."
                );
            });


            request.addEventListener("abort", () => {

                finish(
                    "uncertain",
                    item.root === "files"
                        ? "Envio interrompido pelo navegador. " +
                          "A limpeza ainda depende do servidor."
                        : "Envio interrompido pelo navegador. " +
                          "Consulte Transferências interrompidas."
                );
            });


            try {

                request.open(
                    "POST",
                    `/api/files/upload?${params}`
                );

                request.setRequestHeader(
                    "Content-Type",
                    "application/octet-stream"
                );

                request.setRequestHeader(
                    "X-CSRF-Token",
                    getCsrfToken()
                );

                request.setRequestHeader(
                    "X-Home-Server-Action",
                    "1"
                );

                request.send(item.file);

            } catch (error) {

                finish(
                    "uncertain",
                    "Não foi possível confirmar o envio."
                );

                console.error(error);
            }
        });
    }


    async function startQueue() {

        if (running) {
            return;
        }

        running = true;

        refreshSummary();

        try {

            while (true) {

                const item = queue.find(
                    entry => entry.status === "queued"
                );

                if (!item) {
                    break;
                }

                active = item;

                refreshSummary();

                const result = await sendFile(item);

                active = null;

                refreshSummary();

                if (result !== "completed") {

                    break;
                }
            }

        } finally {

            active = null;
            running = false;

            refreshSummary();

            const refresh = element("files-refresh");

            if (refresh && !refresh.disabled) {

                refresh.click();
            }
        }
    }


    function clearFinished() {

        if (running) {
            return;
        }

        for (
            let index = queue.length - 1;
            index >= 0;
            index--
        ) {

            const item = queue[index];

            if (isFinished(item)) {

                item.nodes.row.remove();

                queue.splice(index, 1);
            }
        }

        refreshSummary();
    }


    document.addEventListener(
        "DOMContentLoaded",
        () => {

            const input = element("upload-input");

            const zone = element("upload-drop-zone");

            element("upload-select").addEventListener(
                "click",
                () => {

                    if (!selectedTarget) {

                        return;
                    }

                    pickerTarget = {
                        ...selectedTarget
                    };

                    input.click();
                }
            );

            input.addEventListener("change", () => {

                const target = pickerTarget;

                pickerTarget = null;

                addFiles(
                    input.files,
                    target
                );

                input.value = "";
            });

            zone.addEventListener(
                "dragover",
                event => {

                    event.preventDefault();

                    if (selectedTarget) {

                        zone.classList.add("dragging");

                        event.dataTransfer.dropEffect = "copy";

                    } else {

                        event.dataTransfer.dropEffect = "none";
                    }
                }
            );

            zone.addEventListener(
                "dragleave",
                () => {

                    zone.classList.remove("dragging");
                }
            );

            zone.addEventListener("drop", event => {

                event.preventDefault();

                zone.classList.remove("dragging");

                addFiles(
                    event.dataTransfer.files,
                    selectedTarget
                );
            });

            element("upload-start").addEventListener(
                "click",
                startQueue
            );

            element("upload-clear").addEventListener(
                "click",
                clearFinished
            );

            window.setInterval(() => {

                if (active) {

                    updateItem(active);
                }

            }, 1000);

            window.addEventListener(
                "beforeunload",
                event => {

                    if (running) {

                        event.preventDefault();

                        event.returnValue = "";
                    }
                }
            );

            refreshSummary();
        }
    );

})();
