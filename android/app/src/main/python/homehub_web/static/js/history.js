
const HISTORY_CHARTS = [

    {
        id: "memory",
        field: "memory_used_percent",
        unit: "%",
        color: "#60a5fa",
        min: 0,
        max: 100,
        divisor: 1
    },

    {
        id: "temperature",
        field: "battery_temperature",
        unit: "°C",
        color: "#f59e0b",
        divisor: 1
    },

    {
        id: "upload",
        field: "upload_bytes_per_second",
        unit: "MB/s",
        color: "#22c55e",
        min: 0,
        divisor: 1000000
    },

    {
        id: "download",
        field: "download_bytes_per_second",
        unit: "MB/s",
        color: "#60a5fa",
        min: 0,
        divisor: 1000000
    },

    {
        id: "battery",
        field: "battery_percentage",
        unit: "%",
        color: "#22c55e",
        min: 0,
        max: 100,
        divisor: 1
    },

    {
        id: "storage",
        field: "storage_used_percent",
        unit: "%",
        color: "#a78bfa",
        min: 0,
        max: 100,
        divisor: 1
    }

];


const historyCharts = {};

let historyTimer = null;

let historyRequestVersion = 0;


function historyValue(value, config) {

    if (value == null || !Number.isFinite(value)) {
        return null;
    }

    return value / config.divisor;
}


function formatHistoryValue(value, config) {

    const converted = historyValue(value, config);

    if (converted === null) {
        return "--";
    }

    return `${formatNumber(converted, 2)} ${config.unit}`;
}


function formatHistoryDate(timestamp, includeDate = false) {

    if (timestamp == null) {
        return "--";
    }

    const date = new Date(timestamp * 1000);

    return date.toLocaleString("pt-BR", {

        ...(includeDate ? {
            day: "2-digit",
            month: "2-digit"
        } : {}),

        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit"

    });
}


function createHistoryCharts() {

    for (const config of HISTORY_CHARTS) {

        const canvas = document.getElementById(
            `history-chart-${config.id}`
        );

        if (!canvas) continue;
        historyCharts[config.id] = new Chart(canvas, {

            type: "line",

            data: {
                datasets: [{
                    label: config.unit,
                    data: [],
                    borderColor: config.color,
                    backgroundColor: config.color + "15",
                    borderWidth: 2,
                    pointRadius: 1,
                    pointHoverRadius: 4,
                    fill: true,
                    tension: 0,
                    spanGaps: false
                }]
            },

            options: {

                responsive: true,

                maintainAspectRatio: false,

                animation: false,

                parsing: false,

                interaction: {
                    mode: "nearest",
                    intersect: false
                },

                plugins: {

                    legend: {
                        display: false
                    },

                    tooltip: {

                        callbacks: {

                            title(items) {

                                return formatHistoryDate(
                                    items[0]?.raw?.x,
                                    true
                                );
                            },

                            label(context) {

                                return "Média: " +
                                    formatNumber(
                                        context.raw.y,
                                        2
                                    ) + " " + config.unit;
                            },

                            afterLabel(context) {

                                return [

                                    "Mínimo: " +
                                    formatHistoryValue(
                                        context.raw.minimum,
                                        config
                                    ),

                                    "Máximo: " +
                                    formatHistoryValue(
                                        context.raw.maximum,
                                        config
                                    )

                                ];
                            }

                        }

                    }

                },

                scales: {

                    x: {

                        type: "linear",

                        ticks: {

                            color: "#94a3b8",

                            maxTicksLimit: 6,

                            callback(value) {

                                const date = new Date(
                                    value * 1000
                                );

                                return date.toLocaleTimeString(
                                    "pt-BR",
                                    {
                                        hour: "2-digit",
                                        minute: "2-digit"
                                    }
                                );
                            }

                        },

                        grid: {
                            color: "#334155"
                        }

                    },

                    y: {

                        min: config.min,

                        max: config.max,

                        ticks: {

                            color: "#94a3b8",
			    
			    maxTicksLimit: 6,

                            callback(value) {

                                return formatNumber(value, 2) + " " + config.unit;

                            }

                        },

                        grid: {
                            color: "#334155"
                        }

                    }

                }

            }

        });

    }

}


function updateHistoryStatus(data) {
    const report = data.stability;
    if (report) {
        const tr = report.processes.transmission, dlna = report.processes.dlna;
        setText("session-summary", [
            "Tempo de sessão " + formatDuration(report.session_seconds),
            formatNumber(report.samples, 0) + " coletas",
            "Maior intervalo " + formatNumber(report.max_gap_seconds, 1) + " s",
            "Falhas de coleta " + report.collection_errors,
            "Consultas indisponíveis " + report.transmission_rpc_missing,
            "Trocas de processo (Transmission / DLNA) " + tr.pid_changes + " / " + dlna.pid_changes
        ].join(" · "));
    }
    const coverage = data.first_record != null
        ? "Primeira coleta armazenada em " + formatHistoryDate(data.first_record, true) + "."
        : "Ainda não há registros.";
    setText("history-coverage", coverage + " A limpeza automática segue o prazo de retenção.");
    const status = data.sampling_paused ? "Coleta pausada"
        : data.worker_running === false ? "Coletor parado"
        : data.collection_recent ? "Coleta ativa" : "Sem coleta recente";

    setText(
        "history-total",
        formatNumber(data.total_records, 0)
    );

    setText(
        "history-interval",
        `${data.interval_seconds} s`
    );

    setText(
        "history-retention",
        `${data.retention_hours >= 168
            ? data.retention_hours / 24 + " dias"
            : data.retention_hours + " h"}`
    );

    setText(
        "history-last-record",
        formatHistoryDate(data.last_record)
    );

    setText(
        "history-status",
        status
    );

    setColor(
        "history-status",
        data.collection_recent
            ? "green"
            : "yellow"
    );

}


function updateHistoryCharts(data) {

    for (const config of HISTORY_CHARTS) {

        const chart = historyCharts[config.id];
        if (!chart) continue;

        const values = historySeries(data, config.field, config.divisor);
        let minimum = null;
        let maximum = null;
        for (const point of values) {
            if (Number.isFinite(point.minimum)) {
                minimum = minimum === null ? point.minimum : Math.min(minimum, point.minimum);
            }
            if (Number.isFinite(point.maximum)) {
                maximum = maximum === null ? point.maximum : Math.max(maximum, point.maximum);
            }
        }

        chart.data.datasets[0].data = values;

        chart.options.scales.x.min = data.start;

        chart.options.scales.x.max = data.end;

        chart.options.scales.x.ticks.callback = value => {

            const date = new Date(value * 1000);

            const options = {

                hour: "2-digit",
                minute: "2-digit"

            };

            if (data.duration_seconds >= 86400) {

                options.day = "2-digit";

                options.month = "2-digit";

            }

            return date.toLocaleString("pt-BR", options);

        };

        chart.update("none");

        setText(
            `history-${config.id}-min`,
            formatHistoryValue(minimum, config)
        );

        setText(
            `history-${config.id}-max`,
            formatHistoryValue(maximum, config)
        );

    }

    setText(

        "history-summary",

        `${formatNumber(data.total_samples, 0)} registros | ` +
        `${formatNumber(data.point_count, 0)} pontos | ` +
        (data.mode === "raw" ? `Coleta: ${data.interval_seconds} s` :
            `Resolução: ${data.resolution_seconds} s`)

    );

}


const HISTORY_PERIOD_LABELS = {
    "5m": "Últimos 5 minutos",
    "15m": "Últimos 15 minutos",
    "30m": "Últimos 30 minutos",
    "1h": "Última hora",
    "6h": "Últimas 6 horas",
    "12h": "Últimas 12 horas",
    "24h": "Últimas 24 horas",
    "48h": "Últimas 48 horas",
    "7d": "Últimos 7 dias",
    "15d": "Últimos 15 dias",
    "30d": "Últimos 30 dias"
};


function updateHistoryPeriods(allowedPeriods) {

    const select = document.getElementById(
        "history-period"
    );

    if (!Array.isArray(allowedPeriods)) {

        throw new Error("Períodos indisponíveis");
    }

    const periods = Object.keys(
        HISTORY_PERIOD_LABELS
    ).filter(period => allowedPeriods.includes(period));

    if (periods.length === 0) {

        throw new Error("Nenhum período disponível");
    }

    const previous = select.value;

    const currentOptions = Array.from(
        select.options,
        option => option.value
    );

    if (
        currentOptions.join(",")
        !== periods.join(",")
    ) {

        select.replaceChildren();

        for (const period of periods) {

            const option = new Option(
                HISTORY_PERIOD_LABELS[period],
                period
            );

            select.add(option);
        }
    }

    select.value = periods.includes(previous)
        ? previous
        : periods.includes("1h")
            ? "1h"
            : periods[0];

    select.disabled = false;

    return select.value;
}


async function refreshHistory() {

    cancelVisibleRefresh(historyTimer);

    const requestVersion = ++historyRequestVersion;

    let period = document.getElementById(
        "history-period"
    ).value;

    let failed = false;

    try {

        const status = await fetchJSON(
            "/api/history/status"
        );

        if (requestVersion !== historyRequestVersion) {
            return;
        }

        if (!status.available) {

            throw new Error("Histórico indisponível");
        }

        period = updateHistoryPeriods(
            status.allowed_periods
        );

        updateHistoryStatus(status);

        const history = await fetchJSON(
            `/api/history?period=${encodeURIComponent(period)}`
        );

        if (requestVersion !== historyRequestVersion) {
            return;
        }

        if (!history.available) {

            throw new Error("Histórico indisponível");
        }

        updateHistoryCharts(history);

        setText(
            "history-last-update",
            "Última atualização: " +
            new Date().toLocaleString("pt-BR")
        );

    } catch (error) {

        if (requestVersion !== historyRequestVersion) {
            return;
        }

        failed = true;

        setText(
            "history-status",
            "Erro de atualização"
        );

        setColor(
            "history-status",
            "red"
        );

        setText(
            "history-summary",
            "Falha na atualização. Os gráficos podem estar desatualizados."
        );

        console.error(
            "Erro ao carregar histórico:",
            error
        );

    } finally {

        if (requestVersion === historyRequestVersion) {

            const interval = 5000;

            historyTimer = scheduleVisibleRefresh(
                refreshHistory,
                interval
            );
        }
    }
}


document.addEventListener(

    "DOMContentLoaded",

    function() {

        createHistoryCharts();

        document.getElementById("history-period")
            .addEventListener("change", refreshHistory);

        refreshHistory();

    }

);

