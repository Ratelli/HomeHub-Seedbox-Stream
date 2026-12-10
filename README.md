# HomeHub: Seedbox & Stream

Transforme um dispositivo Android em um servidor doméstico de torrents, arquivos e mídia, administrado pelo navegador na rede local.

**Versão:** 0.1.0-beta (R7, versionCode 52). Homologação funcional local no Redmi Note 8 concluída em 10/12/2026. A distribuição externa depende da revisão dos materiais de licença e fontes correspondentes.

## Recursos

- Cliente BitTorrent Transmission, com arquivos torrent e links magnet, controle de transferências e armazenamento interno ou microSD autorizado.
- Servidor de mídia DLNA para reprodução em clientes compatíveis na rede local.
- Gerenciamento de arquivos pelo navegador: upload, download, movimentação, cópia, renomeação, exclusão e recuperação pela quarentena, respeitando as permissões e limites do volume.
- Acesso somente leitura aos Downloads do Android, com compartilhamento DLNA opcional pelo painel.
- Monitoramento do dispositivo e histórico de hardware.
- Controle dos serviços, opção de inicialização com o dispositivo e QR Code para acesso ao painel.
- Autenticação local com senha definida pelo usuário.

## Requisitos

- Android 10 (API 29) ou superior, com arquitetura ARM64 (arm64-v8a).
- Rede local confiável e espaço livre suficiente.
- Dispositivo ligado e com permissões de execução em segundo plano concedidas quando necessárias.

O aplicativo é independente do Termux. A compatibilidade com todos os modelos Android não está garantida; o Redmi Note 8 com Android 10 é o dispositivo de referência.

## Instalação e uso

Consulte o [manual de instalação e uso](docs/instalacao-e-uso.md). Após a revisão para publicação, o APK assinado e os materiais de licença e fontes correspondentes serão disponibilizados juntos na página de versões do repositório. Não instale arquivos de origem desconhecida.

O painel usa HTTP na rede local (porta padrão 18080). Não encaminhe essa porta para a internet nem use o painel em uma rede pública ou não confiável. Use torrents e mídia que você tem direito de compartilhar.

## Desenvolvimento

Consulte [compilação Android](docs/compilacao-android.md) e [componentes nativos](docs/compilacao-nativa.md). A versão usa Kotlin, Chaquopy, Python, Flask e Cheroot. O código próprio é disponibilizado sob a licença MIT; os componentes de terceiros conservam suas licenças. Consulte [avisos de terceiros](THIRD_PARTY_NOTICES.md).

## Contato e apoio

Os canais oficiais de contato e doação estão disponíveis na página de contato do painel. Doações são voluntárias e não são necessárias para utilizar o aplicativo.

## Aviso Beta

Mantenha cópias independentes dos arquivos importantes. A versão Beta pode conter falhas. O HomeHub não substitui um sistema de backup.

## Distribuicao 0.1.0-beta

A [pagina de releases](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases) reunira o APK assinado, fontes nativos, materiais de revinculacao, avisos consolidados, fontes do runtime e SHA256SUMS.txt. A release permanece em preparacao ate a revisao de distribuicao ser encerrada.
