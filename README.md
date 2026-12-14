# HomeHub: Seedbox & Stream

Transforme um dispositivo Android em um servidor doméstico de torrents, arquivos e mídia, administrado pelo navegador na rede local.

**Versão:** 0.1.1-beta (Beta 1.1, versionCode 55). APK RC3 aprovado para publicação em 14/12/2026, após homologação funcional local no Redmi Note 8 (Android 10, ARM64). O mesmo binário foi promovido, sem recompilação.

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

Consulte o [manual de instalação e uso](docs/instalacao-e-uso.md). Consulte a [página de releases](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases) para verificar a disponibilidade do APK assinado e dos materiais de licença e fontes correspondentes. Não instale arquivos de origem desconhecida.

O painel usa HTTP na rede local (porta padrão 18080). Não encaminhe essa porta para a internet nem use o painel em uma rede pública ou não confiável. Use torrents e mídia que você tem direito de compartilhar.

## Desenvolvimento

Consulte [compilação Android](docs/compilacao-android.md) e [componentes nativos](docs/compilacao-nativa.md). A versão usa Kotlin, Chaquopy, Python, Flask e Cheroot. O código próprio é disponibilizado sob a licença MIT; os componentes de terceiros conservam suas licenças. Consulte [avisos de terceiros](THIRD_PARTY_NOTICES.md).

## Contato e apoio

Os canais oficiais de contato e doação estão disponíveis na página de contato do painel. Doações são voluntárias e não são necessárias para utilizar o aplicativo.

## Aviso Beta

Mantenha cópias independentes dos arquivos importantes. A versão Beta pode conter falhas. O HomeHub não substitui um sistema de backup.

## Distribuição 0.1.1-beta

A distribuição deve reunir o APK assinado, fontes nativos correspondentes (incluindo o MiniDLNA corrigido), materiais de revinculação, avisos consolidados, fontes/receitas do runtime e `SHA256SUMS.txt`. Consulte a página de releases para conferir os arquivos disponíveis.

A homologação local e suas limitações estão registradas em [Homologação da Beta 1.1](docs/homologacao-0.1.1-beta.md). A recuperação após encerramento inesperado pelo Android está implementada, mas não foi comprovada em aparelho real. Não se trata de uma garantia de disponibilidade ou auditoria completa de segurança.

### Materiais da distribuição

Na Release `v0.1.1-beta`, confira o APK e `SHA256SUMS.txt`, junto com `HomeHub-Fontes-Nativos-Revisados-0.1.1-beta.tar.gz`, `HomeHub-MiniDLNA-Relink-0.1.1-beta.tar.gz`, `HomeHub-Licencas-Distribuicao-0.1.1-beta.zip` e `HomeHub-Runtime-Fontes-Candidato.zip`. O pacote do runtime mantém a identificação de candidato da revisão anterior.
