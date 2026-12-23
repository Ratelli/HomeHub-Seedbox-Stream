# HomeHub 1.0.1 — Seedbox & Stream

Versão estável para rede local · APK universal · build 105

## Correções

- Corrige a reserva de espaço interno ao adicionar torrents. Os dados já verificados deixam de contar como espaço pendente. A margem de 256 MiB permanece.
- Após a primeira verificação integral de uma importação para seed, o HomeHub deixa o Transmission decidir quando verificar novamente. Divergências continuam bloqueando o seed.
- Evita repetir a preparação no HD externo para downloads completos elegíveis, com todos os arquivos selecionados e conferidos no mesmo volume. Downloads incompletos e dados incertos mantêm as proteções.

## Atualização

Faça backup dos dados importantes. Instale **HomeHub-1.0.1-universal.apk** sobre a instalação oficial, sem limpar os dados. Confira o SHA-256 no PowerShell com `Get-FileHash .\HomeHub-1.0.1-universal.apk -Algorithm SHA256`.

```
ba31521ec436452ac416aa69fa2947c50fcd5094cb45945822accc3e34d95445
```

ARM64 requer Android 10 ou superior. ARM32 requer Android 7 ou superior e permanece experimental. A versão final foi testada no Redmi Note 8 e na TV Box MXQ Pro 4K 5G. A estabilidade em segundo plano depende do aparelho. Use em rede local confiável.

[Manual](https://github.com/Ratelli/HomeHub-Seedbox-Stream/blob/v1.0.1/docs/instalacao-e-uso.md) · [Relatar problema](https://github.com/Ratelli/HomeHub-Seedbox-Stream/issues)

## Componentes de terceiros

O Transmission 4.1.5 e os demais binários nativos permanecem iguais aos da 1.0. Os anexos de avisos e fontes nativos são cópias integrais dos pacotes da 1.0 com nomes atualizados. As referências internas à versão anterior foram preservadas. Consulte os [avisos](https://github.com/Ratelli/HomeHub-Seedbox-Stream/blob/v1.0.1/THIRD_PARTY_NOTICES.md) e o arquivo SHA256SUMS.txt.
