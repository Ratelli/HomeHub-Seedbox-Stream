(() => {

    const element = id => document.getElementById(id);

    const activeStates = ["running", "cancelling"];

    let selection = null;
    let operation = "copy";

    const operationLabels = {
        copy: "Copiar",
        move: "Mover",
        rename: "Renomear",
        delete: "Excluir"
    };

    const operationTitles = {
        copy: "Cópia de arquivos no servidor",
        move: "Movimentação de arquivos",
        rename: "Renomeação de arquivo ou pasta",
        delete: "Exclusão de arquivos e pastas"
    };
    let destination = "";
    let destinationRoot = "files";
    let rootCatalog = [];
    let planRequest = null;
    let page = 1;
    let totalPages = 1;

    let folderReady = false;
    let dialogBusy = false;
    let mutationBusy = false;

    let plan = null;
    let job = null;
    let jobKnown = false;

    let polling = false;
    let pollTimer = null;
    let pollVersion = 0;
    let refreshPending = false;


    function formatBytes(bytes) {

        if (!Number.isFinite(bytes)) {
            return "--";
        }

        const units = ["B", "KiB", "MiB", "GiB", "TiB"];

        let value = bytes;
        let index = 0;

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

        return [
            Math.floor(seconds / 3600),
            Math.floor(seconds % 3600 / 60),
            seconds % 60
        ].map(
            value => String(value).padStart(2, "0")
        ).join(":");
    }


    function rootLabel(rootId) {

        if (rootId === "files") {
            return "Interno — Arquivos gerais";
        }

        if (rootId === "torrents") {
            return "Interno — Torrents";
        }

        const root = rootCatalog.find(
            item => item.id === rootId
        );

        if (root?.name) {
            return root.name;
        }

        return rootId || "Armazenamento não identificado";
    }

    function destinationLabel(path, rootId = destinationRoot) {

        return rootLabel(rootId) + (
            path ? " / " + path : ""
        );
    }

    function rootAllows(root, action) {

        if (!root || root.available !== true) {
            return false;
        }

        if (root.id === "files") {
            return root[`can_${action}`] === true;
        }

        if (root.id === "torrents") {
            return false;
        }

        return root.external === true &&
            root.kind === "files" &&
            root[`can_${action}`] === true;
    }

    function validDestination(root) {

        return root?.id !== "torrents" &&
            rootAllows(root, operation);
    }

    async function refreshRootCatalog() {

        rootCatalog = [];

        const data = await requestJSON("/api/files/roots");

        if (!Array.isArray(data.roots)) {
            throw new Error("Armazenamentos não confirmados.");
        }

        rootCatalog = data.roots;
    }

    function requireOperationRoots() {

        if (!selection || !rootAllows(
            rootCatalog.find(
                item => item.id === selection.source_root
            ),
            operation
        )) {

            throw new Error(
                "Origem indisponível ou sem autorização. " +
                "Atualize o explorador."
            );
        }

        if (["copy", "move"].includes(operation) &&
            !validDestination(rootCatalog.find(
                item => item.id === destinationRoot
            ))) {

            throw new Error(
                "Destino indisponível ou sem autorização. " +
                "Selecione outro armazenamento."
            );
        }
    }

    function populateDestinationRoots() {

        const select = element("copy-destination-root");

        select.replaceChildren();

        for (const root of rootCatalog.filter(validDestination)) {

            const option = document.createElement("option");

            option.value = root.id;
            option.textContent = rootLabel(root.id);

            select.append(option);
        }

        const preferred = Array.from(select.options).find(
            option => option.value === selection.source_root
        ) || Array.from(select.options).find(
            option => option.value === "files"
        );

        destinationRoot = preferred?.value || select.value || "";

        select.value = destinationRoot;
    }


    function operationURL(action) {

        return `/api/files/${operation}/${action}`;
    }


    function updateRenamePreview() {

        const name = element("rename-name").value;

        setText(
            "rename-preview",
            "Novo caminho: " +
            destinationLabel(
                destination
                    ? destination + "/" + name
                    : name
            )
        );
    }


    function activeJob() {

        return job &&
            activeStates.includes(job.status);
    }


    async function requestJSON(
        url,
        payload = null,
        expected = 200
    ) {

        const options = {
            cache: "no-store",
            signal: AbortSignal.timeout(20000)
        };

        if (payload !== null) {

            options.method = "POST";

            options.headers = {
                "Content-Type": "application/json",
                "X-CSRF-Token": getCsrfToken(),
                "X-Home-Server-Action": "1"
            };

            options.body = JSON.stringify(payload);
        }

        const response = await fetch(url, options);

        if (response.status === 401) {

            window.location.replace("/login");

            throw new Error("Sessão expirada.");
        }

        const data = await response.json()
            .catch(() => null);

        if (
            response.status !== expected ||
            !data ||
            data.success === false
        ) {

            throw new Error(
                data?.message ||
                `Erro HTTP ${response.status}`
            );
        }

        return data;
    }


    function updateDialog() {

        const locked = dialogBusy || mutationBusy;

        const unavailable =
            !jobKnown || activeJob();

        element("copy-dialog-close").disabled =
            locked;

        element("rename-name").disabled =
            locked;

        element("copy-destination-root").disabled =
            locked ||
            element("copy-destination-root").options.length === 0;

        element("rename-fields").hidden =
            operation !== "rename";

        element("copy-destination-browser").hidden =
            operation === "rename" ||
            operation === "delete";

        element("delete-confirmation").hidden =
            operation !== "delete";

        element("delete-confirm-checkbox").disabled =
            locked || !plan || unavailable;

        element("copy-start").classList.toggle(
            "files-danger-button",
            operation === "delete"
        );

        element("copy-browser-back").disabled =
            locked || !destination;

        element("copy-browser-refresh").disabled =
            locked;

        element("copy-browser-prev").disabled =
            locked || !folderReady || page <= 1;

        element("copy-browser-next").disabled =
            locked ||
            !folderReady ||
            page >= totalPages;

        for (const button of element(
            "copy-browser-entries"
        ).querySelectorAll("button")) {

            button.disabled = locked;
        }

        element("copy-prepare").hidden =
            plan !== null;

        element("copy-prepare").disabled =
            locked ||
            !folderReady ||
            !selection ||
            unavailable;

        element("copy-start").hidden =
            plan === null;

        element("copy-start").disabled =
            locked ||
            !folderReady ||
            !plan ||
            unavailable ||
            (
                operation === "delete" &&
                !element("delete-confirm-checkbox").checked
            );

        element("copy-plan").hidden =
            plan === null;
    }


    function invalidatePlan() {

        plan = null;
        planRequest = null;

        element("delete-confirm-checkbox").checked =
            false;

        updateDialog();
    }


    function refreshExplorer() {

        if (
            !refreshPending ||
            element("copy-dialog").open
        ) {

            return;
        }

        const refresh = element("files-refresh");

        if (refresh && !refresh.disabled) {

            refreshPending = false;

            refresh.click();
        }
    }


    async function browse(path, requestedPage = 1) {

        if (dialogBusy || mutationBusy) {
            return;
        }

        dialogBusy = true;
        folderReady = false;

        destination = path;
        page = requestedPage;

        invalidatePlan();

        const container = element(
            "copy-browser-entries"
        );

        container.replaceChildren();

        setText(
            "copy-destination",
            destinationLabel(destination)
        );

        setText(
            "copy-dialog-message",
            "Carregando diretórios..."
        );

        setText("copy-browser-page", "--");

        try {

            await refreshRootCatalog();

            requireOperationRoots();

            const params = new URLSearchParams({
                root: destinationRoot,
                path: destination,
                page: String(page)
            });

            const data = await requestJSON(
                `/api/files/list?${params}`
            );

            if (
                data.available !== true ||
                data.root !== destinationRoot ||
                data.path !== destination ||
                !Array.isArray(data.entries) ||
                !Number.isInteger(data.total_pages)
            ) {

                throw new Error(
                    "Resposta de listagem inválida."
                );
            }

            totalPages = Math.max(
                1,
                data.total_pages
            );

            page = Number.isInteger(data.page)
                ? data.page
                : page;

            const folders = data.entries.filter(
                entry => entry.type === "directory"
            );

            for (const folder of folders) {

                const button =
                    document.createElement("button");

                button.type = "button";

                button.className =
                    "copy-folder-button";

                button.textContent =
                    folder.name + "  ›";

                button.addEventListener(
                    "click",
                    () => browse(folder.path, 1)
                );

                container.append(button);
            }

            if (!folders.length) {

                const note =
                    document.createElement("p");

                note.className = "section-note";

                note.textContent =
                    "Nenhuma subpasta nesta página.";

                container.append(note);
            }

            setText(
                "copy-browser-page",
                `Página ${page} de ${totalPages}`
            );

            folderReady = true;

            setText(
                "copy-dialog-message",
                activeJob()
                    ? "Existe uma operação em andamento."
                    : ""
            );

        } catch (error) {

            setText(
                "copy-dialog-message",
                error.message
            );

        } finally {

            dialogBusy = false;

            updateDialog();
        }
    }


    function parameters(action = "prepare") {

        if (operation === "delete") {

            const payload = {
                source_paths: [
                    ...selection.source_paths
                ]
            };

            if (selection.source_root !== "files") {
                payload.source_root = selection.source_root;
            }

            if (action === "start") {

                payload.confirmation_token =
                    plan.confirmation_token;

                payload.confirm =
                    element("delete-confirm-checkbox").checked;
            }

            return payload;
        }

        if (operation === "rename") {

            return {
                source_path: selection.source_paths[0],
                new_name: element("rename-name").value,
                ...(selection.source_root !== "files"
                    ? {source_root: selection.source_root}
                    : {})
            };
        }

        if (operation === "move") {

            return {
                source_paths: [
                    ...selection.source_paths
                ],
                destination_path: destination,
                ...(
                    selection.source_root !== "files" ||
                    destinationRoot !== "files"
                    ? {
                        source_root: selection.source_root,
                        destination_root: destinationRoot
                    }
                    : {}
                )
            };
        }

        return {
            source_root: selection.source_root,
            source_paths: [
                ...selection.source_paths
            ],
            destination_root: destinationRoot,
            destination_path: destination
        };
    }


    async function prepare() {

        if (
            dialogBusy ||
            mutationBusy ||
            !selection ||
            !folderReady ||
            !jobKnown ||
            activeJob()
        ) {

            return;
        }

        dialogBusy = true;

        invalidatePlan();

        setText(
            "copy-dialog-message",
            "Verificando arquivos e espaço disponível..."
        );

        try {

            await refreshRootCatalog();

            requireOperationRoots();

            const payload = parameters();

            const data = await requestJSON(
                operationURL("prepare"),
                payload
            );

            if (
                data.success !== true ||
                (
                    operation !== "copy" &&
                    data.operation !== operation
                )
            ) {

                throw new Error(
                    "Planejamento não confirmado."
                );
            }

            if (
                operation === "delete" &&
                (
                    typeof data.confirmation_token !== "string" ||
                    !/^[a-f0-9]{64}$/.test(data.confirmation_token) ||
                    data.permanent !== true
                )
            ) {

                throw new Error(
                    "Planejamento da exclusão inválido."
                );
            }

            if (
                (selection.source_root !== "files" &&
                    selection.source_root !== "torrents" &&
                    data.source_root !== selection.source_root) ||
                (operation !== "delete" &&
                    destinationRoot !== "files" &&
                    data.destination_root !== destinationRoot)
            ) {

                throw new Error(
                    "Armazenamento do planejamento divergente."
                );
            }

            plan = data;
            planRequest = JSON.stringify(payload);

            setText(
                "copy-plan-items",

                `${data.selected_items} itens | ` +
                `${data.files} arquivos | ` +
                `${data.directories} pastas`
            );

            setText(
                "copy-plan-size",

                operation === "delete"
                    ? "Espaço estimado a liberar: " +
                      formatBytes(data.estimated_released_bytes)
                    : "Espaço necessário: " +
                      formatBytes(data.size_bytes)
            );

            element("copy-plan-free").hidden =
                operation === "delete";

            setText(
                "copy-plan-free",

                operation === "delete"
                    ? ""
                    : "Espaço disponível: " +
                      formatBytes(data.free_bytes)
            );

            setText(
                "copy-dialog-message",
                "Verificação concluída. Confirme a operação."
            );

        } catch (error) {

            plan = null;

            setText(
                "copy-dialog-message",
                error.message
            );

        } finally {

            dialogBusy = false;

            updateDialog();
        }
    }


    function renderJob(value) {

        const previous = job;

        job = value;
        jobKnown = true;

        if (
            previous &&
            activeStates.includes(previous.status) &&
            (
                !job ||
                job.id !== previous.id ||
                !activeStates.includes(job.status)
            )
        ) {

            refreshPending = true;
        }

        if (
            job &&
            (!previous || previous.id !== job.id) &&
            !activeStates.includes(job.status)
        ) {

            refreshPending = true;
        }

        element("copy-job").hidden = !job;

        if (!job) {

            setText(
                "copy-status-note",

                previous
                    ? "Operação anterior não disponível. Confira o destino."
                    : "Nenhuma operação registrada."
            );

            updateDialog();

            refreshExplorer();

            return;
        }

        setText(
            "copy-status-note",
            "Última operação de arquivos"
        );

        const jobOperation = job.operation || "copy";

        const deleting = jobOperation === "delete";

        setText(
            "copy-job-bytes-label",

            deleting
                ? "Espaço estimado liberado"
                : "Transferido"
        );

        setText(
            "copy-job-speed-label",

            deleting
                ? "Diretórios excluídos"
                : "Velocidade média"
        );

        setText(
            "copy-job-files-label",

            deleting
                ? "Arquivos excluídos"
                : "Arquivos processados"
        );

        element("copy-job-remaining").parentElement.hidden =
            deleting;

        setText(
            "copy-job-title",
            operationTitles[jobOperation] ||
            "Operação interna no servidor"
        );

        const phases = {
            preparing: "Preparando...",
            deleting: "Excluindo arquivos e pastas...",
            copying: "Copiando...",
            verifying: "Verificando integridade...",
            removing_source: "Finalizando e removendo origem...",
            item_completed: "Item concluído"
        };

        const labels = {
            running: phases[job.phase] || "Em andamento",
            cancelling: "Cancelando...",
            completed: "Concluído",
            cancelled: "Cancelado",
            failed: "Falha"
        };

        const percentage = Math.min(
            100,
            Math.max(
                0,
                Number(job.percent) || 0
            )
        );

        element("copy-job-progress").value =
            percentage;

        setText(
            "copy-job-percent",
            formatNumber(percentage, 1) + "%"
        );

        setText(
            "copy-job-status",
            labels[job.status] || job.status
        );

        element("copy-job-status").dataset.status =
            job.status === "running"
                ? "uploading"
                : job.status;

        const jobDestination = (
            jobOperation === "rename" &&
            job.new_name
        ) ? (
            job.destination_path
                ? job.destination_path + "/" + job.new_name
                : job.new_name
        ) : job.destination_path;

        setText(
            "copy-job-destination",
            deleting
                ? (
                    "Origem: " +
                    rootLabel(job.source_root || "files") + " / " +
                    (
                        job.source_paths.length === 1
                            ? job.source_paths[0]
                            : `${job.source_paths.length} itens selecionados`
                    )
                )
                : "Origem: " +
                  rootLabel(job.source_root || "files") +
                  " → Destino: " +
                  destinationLabel(
                      jobDestination,
                      job.destination_root || "files"
                  )
        );

        setText(
            "copy-job-current",

            activeJob() && job.current_path
                ? job.current_path
                : ""
        );

        setText(
            "copy-job-bytes",

            deleting
                ? formatBytes(job.deleted_bytes)
                : formatBytes(job.copied_bytes) +
                  " de " +
                  formatBytes(job.total_bytes)
        );

        setText(
            "copy-job-speed",

            deleting
                ? `${job.deleted_directories} de ${job.total_directories}`
                : job.speed_bytes_per_second > 0
                    ? formatBytes(
                        job.speed_bytes_per_second
                    ) + "/s"
                    : "--"
        );

        setText(
            "copy-job-elapsed",
            formatTime(job.elapsed_seconds)
        );

        setText(
            "copy-job-remaining",
            job.phase === "copying"
                ? formatTime(job.remaining_seconds)
                : "--"
        );

        setText(
            "copy-job-files",

            deleting
                ? `${job.deleted_files} de ${job.total_files}`
                : `${job.copied_files} de ${job.total_files}`
        );

        setText(
            "copy-job-items",

            `${job.completed_items} de ${job.total_items}`
        );

        setText(
            "copy-job-message",
            job.message
        );

        setText(
            "copy-job-cancel",
            "Cancelar operação"
        );

        element("copy-job-cancel").hidden =
            deleting || !activeJob();

        element("copy-job-cancel").disabled =
            mutationBusy ||
            deleting ||
            job.status !== "running";

        updateDialog();

        refreshExplorer();
    }


    async function poll() {

        if (polling || mutationBusy) {
            return;
        }

        clearTimeout(pollTimer);

        polling = true;

        const version = pollVersion;

        try {

            const data = await requestJSON(
                "/api/files/copy/status"
            );

            if (version !== pollVersion) {
                return;
            }

            if (
                data.success !== true ||
                !Object.hasOwn(data, "job")
            ) {

                throw new Error(
                    "Estado da operação não confirmado."
                );
            }

            renderJob(data.job);

        } catch (error) {

            if (version !== pollVersion) {
                return;
            }

            jobKnown = false;

            setText(
                "copy-status-note",

                "Não foi possível consultar a operação. " +
                "Os dados exibidos podem estar desatualizados."
            );

            element("copy-job-cancel").disabled =
                true;

            updateDialog();

        } finally {

            polling = false;

            pollTimer = setTimeout(
                poll,
                activeJob() ? 500 : 3000
            );
        }
    }


    async function start() {

        if (
            operation === "delete" &&
            !element("delete-confirm-checkbox").checked
        ) {

            return;
        }

        if (
            dialogBusy ||
            mutationBusy ||
            !plan ||
            !folderReady ||
            !jobKnown ||
            activeJob()
        ) {

            return;
        }

        mutationBusy = true;

        pollVersion++;

        updateDialog();

        setText(
            "copy-dialog-message",
            "Solicitando início da operação..."
        );

        let started = false;

        try {

            await refreshRootCatalog();

            requireOperationRoots();

            if (planRequest !== JSON.stringify(parameters())) {

                throw new Error(
                    "Planejamento alterado. Verifique novamente."
                );
            }

            const data = await requestJSON(
                operationURL("start"),
                parameters("start"),
                202
            );

            if (
                data.success !== true ||
                !data.job?.id ||
                data.job.operation !== operation ||
                data.job.source_root !== selection.source_root ||
                data.job.destination_root !== destinationRoot
            ) {

                throw new Error(
                    "Início da operação não confirmado."
                );
            }

            started = true;

            renderJob(data.job);

            element("copy-dialog").close();

            element("copy-section").scrollIntoView({
                behavior: "smooth",
                block: "start"
            });

        } catch (error) {

            jobKnown = false;

            setText(
                "copy-dialog-message",

                error.message +
                " Confira as operações antes de tentar novamente."
            );

        } finally {

            mutationBusy = false;

            plan = null;

            if (started) {

                selection = null;

                setText(
                    "copy-command-message",
                    ""
                );
            }

            updateDialog();

            poll();
        }
    }


    async function cancel() {

        if (
            mutationBusy ||
            !jobKnown ||
            !job ||
            job.operation === "delete" ||
            job.status !== "running"
        ) {

            return;
        }

        if (!window.confirm(
            "Cancelar a operação? " +
            "Os itens já concluídos serão preservados. " +
            "Se a remoção da origem já tiver começado, " +
            "o item atual será finalizado."
        )) {

            return;
        }

        mutationBusy = true;

        pollVersion++;

        element("copy-job-cancel").disabled = true;

        setText(
            "copy-command-message",
            "Solicitando cancelamento..."
        );

        try {

            const data = await requestJSON(
                "/api/files/copy/cancel",
                {id: job.id}
            );

            renderJob(data.job);

            setText(
                "copy-command-message",
                ""
            );

        } catch (error) {

            jobKnown = false;

            setText(
                "copy-command-message",

                "Cancelamento não confirmado. " +
                "Aguarde a atualização do estado."
            );

        } finally {

            mutationBusy = false;

            updateDialog();

            poll();
        }
    }


    async function openDialog(event) {

        if (
            dialogBusy ||
            mutationBusy ||
            element("copy-dialog").open
        ) {

            return;
        }

        const requestedOperation =
            event.detail.operation || "copy";

        if (!Object.hasOwn(
            operationLabels,
            requestedOperation
        )) {

            return;
        }

        if (
            typeof event.detail.source_root !== "string" ||
            !Array.isArray(event.detail.source_paths) ||
            event.detail.source_paths.length === 0 ||
            !event.detail.source_paths.every(
                path => typeof path === "string" && path
            )
        ) {

            return;
        }

        if (
            requestedOperation === "rename" &&
            event.detail.source_paths.length !== 1
        ) {

            return;
        }

        operation = requestedOperation;

        selection = {
            source_root: event.detail.source_root,
            source_paths: [
                ...event.detail.source_paths
            ]
        };

        plan = null;

        setText(
            "copy-source",

            rootLabel(selection.source_root)
        );

        const list = element("copy-source-items");

        list.replaceChildren();

        for (const path of selection.source_paths) {

            const item =
                document.createElement("li");

            item.textContent = path;

            list.append(item);
        }

        setText(
            "copy-dialog-title",

            operation === "rename"
                ? "Renomear item"
                : operation === "delete"
                    ? "Confirmar exclusão"
                    : operationLabels[operation] + " itens"
        );

        setText(
            "copy-prepare",

            operation === "rename"
                ? "Verificar nome"
                : operation === "delete"
                    ? "Calcular exclusão"
                    : "Verificar destino"
        );

        setText(
            "copy-start",
            operation === "delete"
                ? "Excluir definitivamente"
                : "Confirmar " + (
                    operation === "copy"
                        ? "cópia"
                        : operation === "move"
                            ? "movimentação"
                            : "renomeação"
                )
        );

        setText(
            "copy-plan-note",

            operation === "delete"
                ? "Confira os caminhos selecionados antes de confirmar. " +
                  "Não existe lixeira para esta operação."
                : operation === "copy"
                    ? "Os arquivos originais serão preservados. " +
                  "Nenhum arquivo existente será sobrescrito."
                : "A origem será removida somente após " +
                  "a verificação da integridade do destino. " +
                  "Será necessário espaço temporário adicional."
        );

        setText(
            "copy-dialog-message",
            ""
        );

        folderReady = false;
        destination = "";
        destinationRoot = selection.source_root;
        planRequest = null;

        element("copy-destination-root").replaceChildren();

        element("delete-confirm-checkbox").checked =
            false;

        dialogBusy = true;

        updateDialog();

        element("copy-dialog").showModal();

        try {

            setText(
                "copy-dialog-message",
                "Consultando armazenamentos..."
            );

            await refreshRootCatalog();

            if (["copy", "move"].includes(operation)) {
                populateDestinationRoots();
            }

            requireOperationRoots();

            setText(
                "copy-source",
                rootLabel(selection.source_root)
            );

            setText("copy-dialog-message", "");

        } catch (error) {

            setText("copy-dialog-message", error.message);

            return;

        } finally {

            dialogBusy = false;

            updateDialog();
        }

        if (operation === "rename") {

            const parts =
                selection.source_paths[0].split("/");

            element("rename-name").value =
                parts.pop();

            destination = parts.join("/");

            folderReady = true;

            updateRenamePreview();

            updateDialog();

            element("rename-name").focus();
            element("rename-name").select();

        } else if (operation === "delete") {

            folderReady = true;

            setText(
                "copy-dialog-message",
                "Calcule a exclusão para conferir os itens."
            );

            updateDialog();

        } else {

            browse("", 1);
        }
    }


    document.addEventListener(
        "ahs:copy-selection",
        openDialog
    );


    document.addEventListener(
        "DOMContentLoaded",
        () => {

            const dialog = element("copy-dialog");

            element("copy-dialog-close").addEventListener(
                "click",
                () => dialog.close()
            );

            dialog.addEventListener(
                "cancel",
                event => {

                    if (dialogBusy || mutationBusy) {

                        event.preventDefault();
                    }
                }
            );

            dialog.addEventListener(
                "close",
                () => {

                    selection = null;
                    plan = null;

                    refreshExplorer();
                }
            );

            element("copy-destination-root").addEventListener(
                "change",
                () => {

                    if (dialogBusy || mutationBusy || !selection) {
                        return;
                    }

                    destinationRoot =
                        element("copy-destination-root").value;

                    browse("", 1);
                }
            );

            element("copy-browser-back").addEventListener(
                "click",
                () => {

                    const parts = destination.split("/");

                    parts.pop();

                    browse(parts.join("/"), 1);
                }
            );

            element("copy-browser-refresh").addEventListener(
                "click",
                () => browse(destination, page)
            );

            element("copy-browser-prev").addEventListener(
                "click",
                () => browse(destination, page - 1)
            );

            element("copy-browser-next").addEventListener(
                "click",
                () => browse(destination, page + 1)
            );

            element("rename-name").addEventListener(
                "input",
                () => {

                    invalidatePlan();

                    updateRenamePreview();

                    setText(
                        "copy-dialog-message",
                        ""
                    );
                }
            );

            element("delete-confirm-checkbox").addEventListener(
                "change",
                updateDialog
            );

            element("copy-prepare").addEventListener(
                "click",
                prepare
            );

            element("copy-start").addEventListener(
                "click",
                start
            );

            element("copy-job-cancel").addEventListener(
                "click",
                cancel
            );

            document.addEventListener(
                "visibilitychange",
                () => {

                    if (!document.hidden) {

                        poll();
                    }
                }
            );

            window.addEventListener(
                "pageshow",
                poll
            );

            updateDialog();

            poll();
        }
    );

})();
