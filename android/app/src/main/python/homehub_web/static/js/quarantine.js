(() => {
    "use strict";

    const FILES = "/api/files";
    const SETTINGS = "/api/settings/quarantine";

    const el = id => document.getElementById(id);

    const text = (id, value) => {
        el(id).textContent = value;
    };

    function formatBytes(value) {

        if (
            typeof value !== "number"
            || !Number.isFinite(value)
            || value < 0
        ) {
            return "Não verificado";
        }

        const units = [
            "B", "KiB", "MiB", "GiB", "TiB"
        ];

        let index = 0;

        while (
            value >= 1024
            && index < units.length - 1
        ) {
            value /= 1024;
            index++;
        }

        return value.toLocaleString("pt-BR", {
            maximumFractionDigits: 2
        }) + " " + units[index];
    }

    function formatDate(timestamp) {

        if (
            typeof timestamp !== "number"
            || !Number.isFinite(timestamp)
        ) {
            return "Não definido";
        }

        return new Date(
            timestamp * 1000
        ).toLocaleString("pt-BR");
    }

    async function api(url, payload) {

        const options = {
            method: "GET",
            credentials: "same-origin",
            cache: "no-store"
        };

        if (payload !== undefined) {

            options.method = "POST";

            options.headers = {
                "Content-Type": "application/json",
                "X-CSRF-Token": getCsrfToken(),
                "X-Home-Server-Action": "1"
            };

            options.body = JSON.stringify(payload);
        }

        const response = await fetch(url, options);

        const data = await response.json().catch(
            () => null
        );

        if (
            !response.ok
            || !data
            || data.success !== true
        ) {

            throw new Error(
                data?.message
                || `Solicitação indisponível (${response.status})`
            );
        }

        return data;
    }

    function add(parent, tag, value, className) {

        const node = document.createElement(tag);

        node.textContent = value;

        if (className) {
            node.className = className;
        }

        parent.appendChild(node);

        return node;
    }

    function rootId(item) {

        return item.root_id === undefined
            ? "files"
            : item.root_id;
    }

    function storageLabel(item) {

        const root = rootId(item);

        if (root === "files") {
            return "Armazenamento interno";
        }

        const match = typeof root === "string"
            ? root.match(/^files-external-([A-Za-z0-9-]{1,64})$/)
            : null;

        return match
            ? "Armazenamento externo · " + match[1]
            : "Armazenamento não identificado";
    }

    function renderStorage(parent, item) {

        add(
            parent,
            "p",
            storageLabel(item),
            "section-note"
        );

        if (item.storage_available === false) {

            add(
                parent,
                "p",
                "Armazenamento indisponível ou sem autorização.",
                "settings-warning"
            );
        }
    }

    function actionButton(parent, label, handler, blocked) {

        const button = add(
            parent,
            "button",
            label,
            "settings-button"
        );

        button.type = "button";

        button.dataset.blocked = blocked ? "1" : "0";

        button.disabled = Boolean(blocked);

        button.addEventListener("click", handler);

        return button;
    }

    if (el("recovery-section")) {

        let busy = false;

        const statusLabels = {
            missing: "Arquivo ausente",
            incomplete: "Transferência incompleta",
            unverified_complete: "Conclusão não verificada",
            unexpected_size: "Tamanho inesperado",
            pending_directory: "Diretório pendente",
            invalid_path: "Caminho inválido",
            unsafe_type: "Tipo de arquivo não permitido",
            unverified_identity: "Identidade não verificada",
            identity_changed: "Identidade alterada",
            unavailable: "Armazenamento indisponível"
        };

        const recoverable = new Set([
            "missing",
            "incomplete",
            "unverified_complete",
            "unexpected_size",
            "pending_directory"
        ]);

        function updateControls() {

            for (const button of document.querySelectorAll(
                "#recovery-section button, "
                + "#quarantine-section button"
            )) {

                button.disabled = busy
                    || button.dataset.blocked === "1";
            }
        }

        async function refreshRecovery() {

            const container = el("recovery-items");

            container.replaceChildren();

            text(
                "recovery-feedback",
                "Consultando transferências..."
            );

            try {

                const data = await api(
                    FILES + "/recovery/pending"
                );

                text(
                    "recovery-feedback",
                    `${data.total} transferência(s) pendente(s).`
                );

                for (const item of data.items) {

                    const row = add(
                        container,
                        "div",
                        "",
                        "upload-item"
                    );

                    add(row, "strong", item.path);

                    renderStorage(row, item);

                    add(
                        row,
                        "p",
                        statusLabels[item.status]
                        || "Revisão necessária",
                        "section-note"
                    );

                    add(
                        row,
                        "p",
                        "Tamanho atual: "
                        + formatBytes(item.actual_size)
                        + " | Esperado: "
                        + formatBytes(item.expected_size),
                        "section-note"
                    );

                    actionButton(
                        row,
                        "Analisar recuperação",
                        () => recover(item),
                        !recoverable.has(item.status)
                        || item.storage_available === false
                        || item.can_recover === false
                        || (
                            rootId(item) !== "files"
                            && item.can_recover !== true
                        )
                    );
                }

            } catch (error) {

                text(
                    "recovery-feedback",
                    error.message
                );
            }

            updateControls();
        }

        async function refreshQuarantine() {

            const container = el("quarantine-items");

            container.replaceChildren();

            for (const id of [
                "quarantine-total",
                "quarantine-size",
                "quarantine-expired",
                "quarantine-retention"
            ]) {
                text(id, "--");
            }

            text(
                "quarantine-feedback",
                "Consultando quarentena..."
            );

            try {

                const data = await api(
                    FILES + "/quarantine"
                );

                text("quarantine-total", data.total);

                text(
                    "quarantine-size",
                    formatBytes(data.recorded_size_bytes)
                );

                text(
                    "quarantine-expired",
                    data.expired
                );

                text(
                    "quarantine-retention",
                    `${data.retention_days} dia(s)`
                );

                const reviewCount = data.items.filter(
                    item => item.requires_review
                ).length;

                text(
                    "quarantine-feedback",
                    `${reviewCount} item(ns) para revisão. `
                    + `${data.unknown_size_items} `
                    + "com tamanho não verificado."
                );

                for (const item of data.items) {

                    const row = add(
                        container,
                        "div",
                        "",
                        "upload-item"
                    );

                    add(
                        row,
                        "strong",
                        item.original_path
                    );

                    renderStorage(row, item);

                    add(
                        row,
                        "p",
                        "Tamanho registrado: "
                        + formatBytes(
                            item.recorded_size_bytes
                        ),
                        "section-note"
                    );

                    add(
                        row,
                        "p",
                        "Expiração: "
                        + formatDate(item.expires_at),
                        "section-note"
                    );

                    const reasons = [];

                    if (item.state !== "moved") {
                        reasons.push(
                            "Quarentena ainda não confirmada"
                        );
                    }

                    if (item.deletion_interrupted) {
                        reasons.push("Exclusão interrompida");
                    }

                    if (item.residual_pending) {
                        reasons.push("Transferência residual");
                    }

                    if (item.manifest_state !== "sealed") {
                        reasons.push(
                            "Manifesto não confirmado"
                        );
                    }

                    if (item.requires_review) {

                        add(
                            row,
                            "p",
                            reasons.join(" | ")
                            || "Revisão manual necessária",
                            "settings-warning"
                        );

                    } else {

                        add(
                            row,
                            "p",
                            item.expired
                                ? "Prazo expirado"
                                : "Preservado",
                            "section-note"
                        );
                    }

                    if (item.can_review_deletion === true) {
                        actionButton(
                            row,
                            "Revisar exclusão interrompida",
                            () => remove(item),
                            false
                        );
                    } else {
                    actionButton(
                        row,
                        "Planejar exclusão",
                        () => remove(item),
                        item.requires_review
                        || item.storage_available === false
                        || item.can_delete === false
                        || (
                            rootId(item) !== "files"
                            && item.can_delete !== true
                        )
                    );
                    }
                }

            } catch (error) {

                text(
                    "quarantine-feedback",
                    error.message
                );
            }

            updateControls();
        }

        async function exclusive(operation) {

            if (busy) {
                return;
            }

            busy = true;
            updateControls();

            try {

                await operation();

            } finally {

                busy = false;
                updateControls();
            }
        }

        async function recover(item) {

            await exclusive(async () => {

                let message = "";

                try {

                    const plan = await api(
                        FILES + "/recovery/prepare",
                        {id: item.id}
                    );

                    if (
                        plan.id !== item.id
                        || rootId(plan) !== rootId(item)
                        || ![
                            "quarantine",
                            "clear_missing"
                        ].includes(plan.action)
                    ) {
                        throw new Error(
                            "Plano de recuperação inválido."
                        );
                    }

                    const description =
                        plan.action === "quarantine"
                        ? "Mover o conteúdo para a quarentena?"
                        : "Liberar o registro do arquivo ausente?";

                    if (!window.confirm(
                        description
                        + "\n\n"
                        + plan.path
                        + "\n" + storageLabel(plan)
                        + "\n\nA operação será revalidada."
                    )) {
                        return;
                    }

                    await api(
                        FILES + "/recovery/confirm",
                        {
                            id: item.id,
                            action: plan.action,
                            token: plan.token,
                            confirm: true
                        }
                    );

                    message = "Recuperação concluída.";

                } catch (error) {

                    message = error.message
                        + " Consulte o inventário antes de repetir.";
                }

                await refreshRecovery();
                await refreshQuarantine();

                text("recovery-feedback", message);
            });
        }

        async function remove(item) {

            await exclusive(async () => {

                let message = "";

                try {

                    const plan = await api(
                        FILES + "/quarantine/delete/prepare",
                        {id: item.id}
                    );

                    if (
                        plan.id !== item.id
                        || rootId(plan) !== rootId(item)
                    ) {

                        throw new Error(
                            "Plano de exclusão inválido."
                        );
                    }

                    const reviewText = {
                        intact: "Arquivo confirmado pelo manifesto. A exclusão permanente será tentada novamente.",
                        empty: "Arquivo ausente; a pasta de quarentena identificada está vazia. Apenas a pasta vazia e o registro serão removidos.",
                        missing: "Pasta de quarentena não encontrada no local registrado. Apenas o registro residual será conciliado; não é possível confirmar o destino anterior do arquivo."
                    };
                    if (item.can_review_deletion === true &&
                        !Object.prototype.hasOwnProperty.call(reviewText, plan.review_mode)) {
                        throw new Error("Plano de revisão inválido.");
                    }
                    if (!window.confirm(
                        (plan.review_mode ? "REVISÃO DE EXCLUSÃO INTERROMPIDA\n\n"
                            + reviewText[plan.review_mode] + "\n\n"
                            : "EXCLUSÃO PERMANENTE\n\n")
                        + plan.original_path
                        + "\n" + storageLabel(plan)
                        + "\nArquivos: " + plan.files
                        + "\nDiretórios: " + plan.directories
                        + "\nTamanho: "
                        + formatBytes(plan.size_bytes)
                        + "\n\nEsta operação não poderá "
                        + "ser desfeita. Confirmar?"
                    )) {
                        return;
                    }

                    const result = await api(
                        FILES + "/quarantine/delete/confirm",
                        {
                            id: item.id,
                            token: plan.token,
                            confirm: true
                        }
                    );

                    message = result.status === "reconciled" && result.review_mode !== "intact"
                        ? "Registro residual conciliado. Nenhum conteúdo de arquivo foi excluído nesta operação."
                        : "Exclusão concluída. Tamanho lógico removido: "
                            + formatBytes(result.deleted_bytes);

                } catch (error) {

                    message = error.message
                        + " Consulte o inventário antes de repetir.";
                }

                await refreshQuarantine();

                text("quarantine-feedback", message);
            });
        }

        el("recovery-refresh").addEventListener(
            "click",
            () => exclusive(refreshRecovery)
        );

        el("quarantine-refresh").addEventListener(
            "click",
            () => exclusive(refreshQuarantine)
        );

        exclusive(async () => {

            await refreshRecovery();
            await refreshQuarantine();
        });
    }

    if (el("quarantine-policy-form")) {

        let policy = null;
        let busy = false;

        const select = el("quarantine-policy-days");

        function updatePolicyControls() {

            const selected = Number(select.value);

            select.disabled = busy || !policy;

            el("quarantine-policy-default").disabled =
                busy || !policy;

            el("quarantine-policy-save").disabled =
                busy
                || !policy
                || selected === policy.retention_days;

            el("quarantine-policy-reload").disabled = busy;

            el("quarantine-policy-warning").hidden =
                !policy
                || selected >= policy.retention_days;
        }

        async function loadPolicy() {

            policy = null;
            select.replaceChildren();

            updatePolicyControls();

            policy = await api(SETTINGS);

            for (const days of policy.allowed_retention_days) {

                select.add(new Option(
                    `${days} dia(s)`
                    + (
                        days === policy.default_retention_days
                        ? " (padrão)"
                        : ""
                    ),
                    days
                ));
            }

            select.value = policy.retention_days;

            text(
                "quarantine-policy-interval",
                `${policy.cleanup_interval_seconds / 60} minutos`
            );
        }

        async function refreshPolicy() {

            if (busy) {
                return;
            }

            busy = true;
            updatePolicyControls();

            try {

                await loadPolicy();

                text(
                    "quarantine-policy-feedback",
                    "Configuração atual carregada."
                );

            } catch (error) {

                text(
                    "quarantine-policy-feedback",
                    error.message
                );

            } finally {

                busy = false;
                updatePolicyControls();
            }
        }

        select.addEventListener(
            "change",
            updatePolicyControls
        );

        el("quarantine-policy-default").addEventListener(
            "click",
            () => {

                if (!policy || busy) {
                    return;
                }

                select.value =
                    policy.default_retention_days;

                updatePolicyControls();
            }
        );

        el("quarantine-policy-reload").addEventListener(
            "click",
            refreshPolicy
        );

        el("quarantine-policy-form").addEventListener(
            "submit",
            async event => {

                event.preventDefault();

                if (!policy || busy) {
                    return;
                }

                const days = Number(select.value);
                const expected = policy.retention_days;

                if (days === expected) {
                    return;
                }

                const reduction = days < expected;

                if (
                    reduction
                    && !window.confirm(
                        "Reduzir a retenção para "
                        + days
                        + " dia(s)?\n\n"
                        + "Arquivos podem expirar imediatamente "
                        + "e ser excluídos no próximo ciclo."
                    )
                ) {
                    return;
                }

                busy = true;
                updatePolicyControls();

                let message;

                try {

                    await api(SETTINGS, {
                        retention_days: days,
                        expected: expected,
                        confirm_reduction: reduction
                    });

                    message = "Preferência salva.";

                } catch (error) {

                    message = error.message;
                }

                try {

                    await loadPolicy();

                } catch (error) {

                    message += " | " + error.message;
                }

                text(
                    "quarantine-policy-feedback",
                    message
                );

                busy = false;
                updatePolicyControls();
            }
        );

        refreshPolicy();
    }
})();
