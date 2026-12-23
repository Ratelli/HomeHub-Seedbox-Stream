# Histórico de versões

## [1.0.1](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases/tag/v1.0.1) — build 105

- Corrige a reserva de espaço interno ao adicionar torrents. Os dados já verificados deixam de contar como espaço pendente. A margem de 256 MiB permanece.
- Após a primeira verificação integral de uma importação para seed, o HomeHub deixa o Transmission decidir quando verificar novamente. Divergências continuam bloqueando o seed.
- Evita repetir a preparação no HD externo para downloads completos elegíveis, com todos os arquivos selecionados e conferidos no mesmo volume. Downloads incompletos e dados incertos mantêm as proteções.

## [1.0](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases/tag/v1.0.0) — build 102

- Importe até 200 GiB e 5.000 arquivos por envio, respeitando o espaço livre e os limites do volume. A barra mostra velocidade e tempo restante.
- Acompanhe a fila, o percentual da verificação e a retomada automática. A importação bloqueia o seed se houver divergência.
- Altere a prioridade por arquivo durante o download. Pause para mudar quais arquivos serão baixados.
- No DLNA, navegue pelas mídias sem abrir as pastas técnicas de importação. A organização física do disco é preservada.
- Consulte totais da sessão, histórico e estado dos serviços. A interface foi revisada para telas menores.

## [0.1.2-beta](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases/tag/v0.1.2-beta) — 19/12/2026

- APK universal, build 84, para ARM32 a partir do Android 7 e ARM64 a partir do Android 10.
- Importação de arquivos e pastas com progresso, até 5 GiB e 128 arquivos por envio.
- Verificação de peças e preparação de seed no local da importação, sem duplicar os arquivos. O envio começa após a confirmação de 100% e a retomada pelo usuário.
- Pausa e retomada individual ou em grupo. Limites padrão de 4 MB/s de download e 20 MB/s de upload, com 30 peers globais e 10 por torrent.
- Exibição de núcleos e frequências no painel e em Hardware, quando o sistema disponibiliza os dados.
- Ajustes na inicialização automática e no aviso sobre arquivos externos durante a desinstalação.

## 0.1.1-beta — Beta 1.1 (14/12/2026)

VersionCode 55. Promoção do mesmo APK RC3 assinado e homologado; Android 10+, ARM64.

- BUG-001: agendamento da coleta de histórico por relógio monotônico, com proteção contra coleta em rajadas após atrasos.
- BUG-002: orientações para reduzir interrupções causadas pelo gerenciamento de energia da MIUI; proteção depende do sistema e da configuração do usuário.
- IMP-001: aviso persistente e confirmação manual do cadeado nos aplicativos recentes em aparelhos Xiaomi/Redmi/POCO.
- IMP-002: tentativa limitada de recuperação de serviço pelo Android (`START_STICKY`), com verificação de permissões e serviços nativos. Parada voluntária respeitada. A recuperação após morte inesperada não foi comprovada.
- BUG-003: adaptação da correção Debian de `select_fini`/`select_del` no MiniDLNA 1.3.3 (bugs #989828 e #1138586).
- BUG-004: versão web obtida diretamente dos metadados Android.
- BUG-005: amostras reais em períodos curtos e agrupamento fixo em períodos longos, com lacunas representadas por uma heurística de tempo.
- BUG-006: ícone DLNA no VLC confirmado após revisão do cache do cliente; não exigiu alteração adicional no servidor.
- BUG-007: leitura do upload limitada ao corpo HTTP validado e nova tentativa protegida de validação de descritor externo.
- BUG-008: validação do diretório pai após remoção da quarentena e revisão assistida explícita para exclusões interrompidas de arquivos individuais com manifesto selado.

Homologação local: 35h39m56s de execução contínua do serviço, três PIDs principais preservados, inicialização automática comprovada e 17.182 registros em uma janela de 24 horas (99,43% da meta nominal). A aprovação do responsável não exige o teste de morte inesperada nesta versão. Consulte [os resultados e as limitações](docs/homologacao-0.1.1-beta.md).

## 0.1.0-beta — R7 (10/12/2026)

- Aplicativo Android independente do Termux; ARM64, Android 10 ou superior.
- Transmission 4.1.5 e MiniDLNA personalizado; gerenciamento de torrents internos e externos.
- Flask com Cheroot 11.1.2; suporte a transferências de arquivos superiores a 4 GiB quando o sistema de arquivos permite.
- Monitoramento, histórico, quarentena, QR Code e controle dos serviços.
- Downloads do Android acessíveis somente para leitura; compartilhamento DLNA opcional pela aba Arquivos e pelo servidor de mídia.
- Remoção da exceção específica de recuperação legada de identidade externa; preservação do mecanismo de marcador persistente.
- Incorporação dos avisos de terceiros no recurso Android `assets/homehub-third-party-licenses.zip`.

Estado: homologação funcional local informada pelo responsável pelo projeto; testes externos e de estabilidade prolongada pendentes. VersionCode 52.

## 0.0.20.1-beta — referência homologada

- Ajustes finais de interface do aplicativo e painel web.
- Controle dos serviços e QR Code para acesso ao painel.
- Gerenciamento de torrents, arquivos, quarentena, mídia e histórico.
- Intervalos de coleta e retenção do histórico configuráveis.

## Alpha — referência histórica

Implementação inicial no Termux, com Transmission, Flask, monitoramento e DLNA. Mantida como referência histórica separada do aplicativo Android independente.
