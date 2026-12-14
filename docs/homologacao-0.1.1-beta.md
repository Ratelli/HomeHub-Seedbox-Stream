# Homologação local — Beta 1.1

Data de aprovação para publicação: 14/12/2026. Redmi Note 8, Android 10, ARM64. Versão 0.1.1-beta, versionCode 55 (RC3). O binário homologado foi preservado na promoção.

SHA256 do APK: `362118673a511bb1486f3b188af23ec75ea22eef2fc7b3768fa043dc199d87ce`.

## Resultados

| Grupo | Resultado registrado |
| --- | --- |
| A — Atualização e preservação | 14/14, RC1 |
| B — Histórico | 17.182 registros em 24 h, meta nominal 17.280 (99,43%), RC3 |
| C — Aviso MIUI | 6/6, RC3 |
| D1 — Parada voluntária | Servidor permaneceu parado por 2m17s |
| D2 — Morte inesperada | Inconclusivo: `am kill` não encerrou o processo em primeiro plano; requisito dispensado pelo responsável |
| D3 — Inicialização automática | Confirmada pelo BootReceiver, antes da abertura manual do app |
| E — MiniDLNA | 10/10, incluindo reprodução simultânea e navegação interna/externa |
| F — Regressão geral | 6/6, RC3 |
| G — Estabilidade | 35h39m56s de execução do serviço, três PIDs principais preservados; nenhuma falha localizada no buffer de crashes consultado |
| H — Versionamento e histórico visual | 15/15 registrados no RC2 |
| I — Upload e quarentena | Upload externo de 57,26 MiB concluído com SHA256 exibido; item anteriormente bloqueado deixou de constar da quarentena |

Os resultados incluem verificações relatadas pelo responsável, registros de diagnóstico e capturas de tela. Não são um laudo independente nem uma cobertura completa de testes automatizados. Os cenários complementares de upload não foram todos comprovados individualmente. O teste de estabilidade ocorreu em condições de utilização local, com o cadeado da MIUI ativo. Buffers de logs podem descartar eventos antigos. A quantidade de registros compara uma janela observada com a meta nominal de coleta; não garante disponibilidade contínua ou ausência de atrasos.

## Limitações conhecidas

- Recuperação após morte inesperada do processo implementada, mas não comprovada. Inicialização após reboot foi comprovada; parada voluntária foi respeitada.
- O cadeado é confirmado manualmente. O fabricante pode interferir na disponibilidade do serviço mesmo com as permissões concedidas.
- Instalação limpa e execução em outros modelos/versões Android não foram homologadas nesta rodada.
- Não há certificação de build limpo reproduzível dos componentes nativos nem auditoria completa de segurança.
- Gráficos de períodos longos agregam amostras; pequenas lacunas podem não aparecer. A detecção de lacunas usa o intervalo atual, não um histórico das alterações de configuração.
- O ícone DLNA pode permanecer desatualizado no cache de alguns clientes; limpar seletivamente o cache resolveu o caso observado no VLC.

Use somente na rede local confiável, com cópias independentes de dados importantes. Consulte o manual e os avisos de terceiros.
