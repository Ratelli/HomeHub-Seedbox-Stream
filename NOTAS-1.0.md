# HomeHub 1.0 — Seedbox & Stream

Versão estável para uso em rede local. APK universal, build 102, pacote `com.homehub.seedboxstream`.

## Novidades desde a Beta 0.1.2

- Importe até 200 GiB e 5.000 arquivos por envio, respeitando o espaço livre e os limites do volume. A barra mostra velocidade e tempo restante.
- Acompanhe a fila, o percentual da verificação e a retomada automática. A importação bloqueia o seed se houver divergência.
- Altere a prioridade por arquivo durante o download. Pause para mudar quais arquivos serão baixados.
- No DLNA, navegue pelas mídias sem abrir as pastas técnicas de importação. A organização física do disco é preservada.
- Consulte totais da sessão, histórico e estado dos serviços. A interface foi revisada para telas menores.

## Instalação

Baixe **HomeHub-1.0-universal.apk** nos anexos. Confira o SHA-256 com `Get-FileHash .\HomeHub-1.0-universal.apk -Algorithm SHA256` no PowerShell.

```text
0e8e0b5dfac46af4205167e3db9a2381fa7b81428b655df56ef1b53f975c6714
```

Atualize sobre a instalação oficial sem limpar dados. Guarde um backup independente. Após a atualização, aguarde eventuais verificações do Transmission.

ARM64 requer Android 10 ou superior. ARM32 a partir do Android 7 é experimental. Na TV Box 7.1 houve interrupções durante o teste da RC1. A causa permanece em aberto. A versão final foi testada para prioridade durante o download e ocultação de pastas técnicas no DLNA.

Use em rede local confiável. [Manual](https://github.com/Ratelli/HomeHub-Seedbox-Stream/blob/v1.0.0/docs/instalacao-e-uso.md) · [Problemas](https://github.com/Ratelli/HomeHub-Seedbox-Stream/issues)

## Componentes de terceiros

O arquivo HomeHub-1.0-avisos.zip complementa os avisos históricos do APK e inclui a licença do CPython 3.11.17. Consulte o [inventário](https://github.com/Ratelli/HomeHub-Seedbox-Stream/blob/v1.0.0/docs/inventario-102.md).

O anexo HomeHub-1.0-fontes-nativos.tar.gz reúne os fontes nativos, os materiais de revinculação do MiniDLNA nas duas arquiteturas e as alterações das consultas DLNA. A versão ARM32 inclui GNU libiconv 1.19.1. Consulte os avisos e as receitas no anexo.
