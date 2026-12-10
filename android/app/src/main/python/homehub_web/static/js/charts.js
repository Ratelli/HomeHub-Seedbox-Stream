
const DASHBOARD_HISTORY_INTERVAL = 5000;

const dashboardCharts = {};


function createLineChart(
    id,
    label,
    color,
    unit,
    min = 0,
    max = undefined
) {

    const canvas = document.getElementById(id);
    if (!canvas) return null;

    return new Chart(canvas, {

        type: "line",

        data: {

            datasets: [{
                label: label,
                data: [],
                borderColor: color,
                backgroundColor: `${color}20`,
                borderWidth: 2,
                fill: true,
                tension: 0.3,
                pointRadius: 1,
                pointHoverRadius: 4,
                spanGaps: false
            }]

        },

        options: {

            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            parsing: false,

            interaction: {
                intersect: false,
                mode: "nearest"
            },

            plugins: {

                legend: {
                    display: false
                },

                tooltip: {

                    callbacks: {

                        title(items) {

                            return new Date(
                                items[0].raw.x * 1000
                            ).toLocaleTimeString("pt-BR");

                        },

                        label(context) {

                            return formatNumber(
                                context.parsed.y,
                                2
                            ) + " " + unit;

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

                            return new Date(
                                value * 1000
                            ).toLocaleTimeString("pt-BR");

                        }

                    },

                    grid: {
                        display: false
                    }

                },

                y: {

                    min: min,
                    max: max,

                    ticks: {

                        color: "#94a3b8",

                        maxTicksLimit: 6,

                        callback(value) {

                            return formatNumber(
                                value,
                                2
                            ) + " " + unit;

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


function initializeCharts() {

    dashboardCharts.memory = createLineChart(
        "memory-chart",
        "Memória RAM",
        "#60a5fa",
        "%",
        0,
        100
    );

    dashboardCharts.temperature = createLineChart(
        "temperature-chart",
        "Temperatura",
        "#f59e0b",
        "°C",
        null
    );

    dashboardCharts.upload = createLineChart(
        "upload-chart",
        "Upload",
        "#22c55e",
        "MB/s"
    );

    dashboardCharts.download = createLineChart(
        "download-chart",
        "Download",
        "#60a5fa",
        "MB/s"
    );

}


function updateHistoryChart(
    chart,
    history,
    pointsByTime,
    field,
    divisor = 1
) {

    if (!chart) {
        return;
    }

    const values = [];

    for (
        let timestamp = history.start;
        timestamp <= history.end;
        timestamp += history.resolution_seconds
    ) {

        const point = pointsByTime.get(timestamp);

        const value = point?.[field];

        values.push({

            x: timestamp,

            y: Number.isFinite(value)
                ? value / divisor
                : null

        });

    }

    chart.data.datasets[0].data = values;

    chart.options.scales.x.min = history.start;

    chart.options.scales.x.max = history.end;

    chart.update("none");

}


function updateDashboardHistory(history) {

    const pointsByTime = new Map(

        history.points.map(point => [
            point.timestamp,
            point
        ])

    );

    updateHistoryChart(
        dashboardCharts.memory,
        history,
        pointsByTime,
        "memory_used_percent"
    );

    updateHistoryChart(
        dashboardCharts.temperature,
        history,
        pointsByTime,
        "battery_temperature"
    );

    updateHistoryChart(
        dashboardCharts.upload,
        history,
        pointsByTime,
        "upload_bytes_per_second",
        1000000
    );

    updateHistoryChart(
        dashboardCharts.download,
        history,
        pointsByTime,
        "download_bytes_per_second",
        1000000
    );

}


async function refreshDashboardHistory() {

    try {

        const history = await fetchJSON(
            "/api/history?period=5m"
        );

        if (!history.available) {

            throw new Error(
                "Histórico indisponível"
            );

        }

        updateDashboardHistory(history);

        setText(

            "dashboard-history-status",

            history.total_samples > 0

                ? "Fonte: SQLite | Últimos 5 minutos | " +
                  `${history.total_samples} registros`

                : "Histórico sem registros nos últimos 5 minutos"

        );

        setColor(
            "dashboard-history-status",
            history.total_samples > 0
                ? null
                : "yellow"
        );

    } catch (error) {

        console.error(
            "Erro ao atualizar histórico do dashboard:",
            error
        );

        setText(
            "dashboard-history-status",
            "Histórico indisponível. Gráficos podem estar desatualizados."
        );

        setColor(
            "dashboard-history-status",
            "yellow"
        );

    } finally {

        scheduleVisibleRefresh(
            refreshDashboardHistory,
            DASHBOARD_HISTORY_INTERVAL
        );

    }

}


document.addEventListener(

    "DOMContentLoaded",

    function() {

        if (typeof Chart !== "undefined") {

            initializeCharts();

            refreshDashboardHistory();

        } else {

            console.error("Chart.js indisponível");

        }

    }

);

