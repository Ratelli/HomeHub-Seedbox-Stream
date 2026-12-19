# HomeHub: Seedbox & Stream

Transforme um aparelho Android em um servidor doméstico de torrents, arquivos e mídia. Você controla os serviços pelo navegador na rede local.

**Beta 0.1.2 · build 84 · 19/12/2026**

[Baixar o APK universal](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases/download/v0.1.2-beta/HomeHub-0.1.2-beta-universal.apk) · [Verificar SHA-256](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases/download/v0.1.2-beta/SHA256SUMS.txt) · [Notas da versão](NOTAS-0.1.2-beta.md) · [Histórico](CHANGELOG.md)

## Compatibilidade

O mesmo APK inclui as duas arquiteturas. O HomeHub funciona sem Termux.

| Arquitetura do Android | Versão mínima | Aparelho usado nos testes da série 0.1.2 |
|---|---|---|
| ARM32 (`armeabi-v7a`) | Android 7.0 (API 24) | TV Box Rockchip com Android 7.1 |
| ARM64 (`arm64-v8a`) | Android 10 (API 29) | Xiaomi Redmi Note 8 com Android 10 |

A compatibilidade depende do aparelho e das permissões do sistema. Em alguns modelos antigos, a leitura de RAM pode ficar indisponível e o histórico pode apresentar lacunas.

## Instalação e atualização

1. Faça uma cópia dos arquivos importantes. Se já usa a Beta 0.1.1, pare o servidor e instale o APK sobre a versão anterior. LAB e Legacy usam instalações independentes.
2. No primeiro acesso, crie o usuário, autorize o armazenamento e siga a configuração das pastas.
3. Inicie o servidor. Em outro dispositivo da mesma rede, abra o endereço mostrado pelo aplicativo ou use o QR Code.
4. Para iniciar junto com o Android, habilite essa opção no aplicativo e confira as permissões de execução em segundo plano.

O painel usa HTTP na porta 18080. Use uma rede local confiável e mantenha essa porta fora da internet. Compartilhe apenas conteúdo autorizado.

> Atenção! Arquivos armazenados na pasta exclusiva do aplicativo em cartões de memória, pendrives ou HDs externos podem ser apagados ao desinstalar o HomeHub. Faça backup antes de desinstalar.

## Fazer seed de arquivos existentes

1. Em **Arquivos → Importar para Torrents**, escolha o destino e envie os arquivos ou a pasta. Se a importação já estiver listada, selecione-a para reutilizar os dados.
2. Clique em **Verificar peças** e escolha o arquivo `.torrent` correspondente.
3. Se o conteúdo estiver íntegro, use **Preparar seed**. O Transmission verifica os arquivos no local da importação com o torrent pausado.
4. Em **Torrents**, aguarde a confirmação de 100% e clique em **Retomar**.

Cada envio aceita até 5 GiB e 128 arquivos, conforme o espaço livre e os limites do sistema de arquivos. Os padrões por aparelho são 4 MB/s de download, 20 MB/s de upload, 30 peers globais e 10 por torrent. Ajuste em **Torrents → Configurações**.

## Outros recursos

- Gerencie torrents e links magnet pelo Transmission. Pause e retome transferências individualmente ou em grupo.
- Envie, baixe, copie, mova e renomeie arquivos. Recupere itens da quarentena quando disponíveis. A pasta Downloads do Android tem acesso somente para leitura.
- Compartilhe mídia com clientes DLNA na rede local.
- Acompanhe armazenamento, processador, sensores, histórico e estado dos serviços.

## Documentação e projeto

Consulte o [manual de uso](docs/instalacao-e-uso.md), as referências de [compilação Android](docs/compilacao-android.md) e de [componentes nativos](docs/compilacao-nativa.md). Para requisitos específicos desta Beta, consulte a tabela acima e a [configuração do aplicativo](android/app/build.gradle.kts).

O HomeHub usa Kotlin, Chaquopy, Python, Flask e Cheroot. O código próprio está sob a [licença MIT](LICENSE). Consulte também os [avisos de terceiros](THIRD_PARTY_NOTICES.md), as [orientações para contribuir](CONTRIBUTING.md) e a [política de segurança](SECURITY.md).

Os canais de contato e apoio voluntário ficam no painel. Esta versão está em testes. Mantenha cópias independentes dos dados importantes.

[Documentação da Beta 0.1.1](https://github.com/Ratelli/HomeHub-Seedbox-Stream/blob/v0.1.1-beta/README.md)
