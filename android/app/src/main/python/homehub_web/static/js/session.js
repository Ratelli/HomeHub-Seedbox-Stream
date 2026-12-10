const SESSION_URL = "/api/auth/session";

const SESSION_SYNC_INTERVAL = 30000;

let sessionInfo = null;
let sessionReference = 0;
let sessionSyncBusy = false;
let sessionLastCheck = -Infinity;
let sessionRedirecting = false;


function redirectExpiredSession() {

    if (sessionRedirecting) {
        return;
    }

    sessionRedirecting = true;

    window.location.replace("/login");
}


function formatSessionTime(seconds) {

    const hours = Math.floor(seconds / 3600);

    const minutes = Math.floor(
        (seconds % 3600) / 60
    );

    const remaining = seconds % 60;

    const pad = value =>
        String(value).padStart(2, "0");

    return `${pad(hours)}h ${pad(minutes)}m ${pad(remaining)}s`;
}


function updateSessionCountdown() {

    if (!sessionInfo || sessionRedirecting) {
        return;
    }

    const elapsed = Math.floor(
        (performance.now() - sessionReference) / 1000
    );

    const remaining = Math.max(
        0,
        sessionInfo.remaining_seconds - elapsed
    );

    const percentage = Math.max(
        0,
        Math.min(
            100,
            remaining / sessionInfo.duration_seconds * 100
        )
    );

    let color = "#22c55e";
    let warning = "";

    if (remaining === 0) {

        color = "#ef4444";

        warning = "Verificando expiração da sessão...";

    } else if (remaining <= 300) {

        color = "#ef4444";

        warning = "Sua sessão está prestes a expirar.";

    } else if (remaining <= 1800) {

        color = "#f59e0b";

        warning = "Atenção: sua sessão expirará em breve.";
    }

    const countdown = document.getElementById(
        "session-countdown"
    );

    const progress = document.getElementById(
        "session-progress-fill"
    );

    if (countdown && progress) {

        countdown.textContent =
            formatSessionTime(remaining);

        countdown.style.color = color;

        progress.style.width = `${percentage}%`;

        progress.style.backgroundColor = color;

        setText(
            "session-percentage",
            formatNumber(percentage, 1) + "% restante"
        );

        setText("session-warning", warning);

        document.getElementById(
            "session-warning"
        ).style.color = color;
    }

    if (
        remaining === 0 &&
        performance.now() - sessionLastCheck >= 5000
    ) {

        synchronizeSession();
    }
}


async function synchronizeSession() {

    if (sessionSyncBusy || sessionRedirecting) {
        return;
    }

    sessionSyncBusy = true;

    sessionLastCheck = performance.now();

    try {

        const response = await fetch(SESSION_URL, {

            cache: "no-store",

            credentials: "same-origin",

            signal: AbortSignal.timeout(15000)
        });

        if (response.status === 401) {

            redirectExpiredSession();

            return;
        }

        if (!response.ok) {

            throw new Error("Sessão indisponível");
        }

        const data = await response.json();

        if (!data.authenticated) {

            redirectExpiredSession();

            return;
        }

        if (
            !Number.isFinite(data.remaining_seconds) ||
            !Number.isFinite(data.duration_seconds) ||
            data.duration_seconds <= 0
        ) {

            throw new Error("Dados de sessão inválidos");
        }

        sessionInfo = data;

        sessionReference = performance.now();

        setText(
            "session-expiration",
            new Date(
                data.expires_at * 1000
            ).toLocaleString("pt-BR")
        );

        updateSessionCountdown();

    } catch (error) {

        console.error(
            "Erro ao verificar sessão:",
            error
        );

    } finally {

        sessionSyncBusy = false;
    }
}


document.addEventListener("DOMContentLoaded", () => {

    synchronizeSession();

    setInterval(updateSessionCountdown, 1000);

    setInterval(
        synchronizeSession,
        SESSION_SYNC_INTERVAL
    );

    document.addEventListener(
        "visibilitychange",
        () => {

            if (!document.hidden) {

                synchronizeSession();
            }
        }
    );

    window.addEventListener(
        "pageshow",
        synchronizeSession
    );
});
