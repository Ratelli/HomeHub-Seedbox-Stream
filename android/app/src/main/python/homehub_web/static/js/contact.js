(function () {

    "use strict";

    document.addEventListener("DOMContentLoaded", () => {

        const button = document.getElementById(
            "project-pix-copy"
        );

        const field = document.getElementById(
            "project-pix-code"
        );

        const feedback = document.getElementById(
            "project-pix-feedback"
        );

        if (!button || !field || !feedback) {
            return;
        }

        button.addEventListener("click", async () => {

            let copied = false;

            if (
                window.isSecureContext &&
                navigator.clipboard
            ) {

                try {

                    await navigator.clipboard.writeText(
                        field.value
                    );

                    copied = true;

                } catch (error) {

                    copied = false;
                }
            }

            if (!copied) {

                field.focus();

                field.select();

                field.setSelectionRange(
                    0,
                    field.value.length
                );

                try {

                    copied = document.execCommand(
                        "copy"
                    );

                } catch (error) {

                    copied = false;
                }
            }

            if (copied) {

                feedback.textContent =
                    "Código Pix copiado com sucesso.";

                feedback.style.color = "var(--green)";

            } else {

                feedback.textContent =
                    "Código selecionado. Utilize a opção Copiar do seu dispositivo.";

                feedback.style.color = "var(--muted)";
            }

        });

    });

})();
