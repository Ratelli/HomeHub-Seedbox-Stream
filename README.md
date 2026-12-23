<img src="android/app/src/main/res/mipmap-xxxhdpi/ic_launcher.webp" width="84" alt="HomeHub">

# HomeHub: Seedbox & Stream

Use um Android como servidor doméstico. Gerencie torrents e arquivos pelo navegador e reproduza sua biblioteca em uma TV ou outro cliente DLNA da mesma rede. O APK já inclui Transmission e MiniDLNA. Dispensa Termux.

**Versão 1.0.1 · build 105**  
[Baixar APK universal](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases/download/v1.0.1/HomeHub-1.0.1-universal.apk) · [SHA-256](https://github.com/Ratelli/HomeHub-Seedbox-Stream/releases/download/v1.0.1/SHA256SUMS.txt) · [Notas](NOTAS-1.0.1.md) · [Histórico](CHANGELOG.md)

| Processo Android | Mínimo | Uso observado |
|---|---|---|
| ARM64 · arm64-v8a | Android 10 (API 29) | Redmi Note 8 |
| ARM32 · armeabi-v7a | Android 7.0 (API 24) | Experimental em TV Box Rockchip 7.1 |

O sistema e as permissões do fabricante afetam o funcionamento em segundo plano. Em aparelhos antigos pode faltar leitura de RAM ou haver interrupções nos serviços e no histórico.

## Comece aqui

1. Faça backup dos arquivos importantes. Instale o APK. Para atualizar, mantenha a instalação anterior e seus dados.
2. Abra o HomeHub, autorize o armazenamento necessário e inicie o servidor.
3. Na mesma rede, use o QR Code ou o endereço exibido. Configure o acesso no primeiro uso.
4. Em **Torrents**, adicione um torrent autorizado. Para aproveitar dados existentes, siga o [manual de importação](docs/instalacao-e-uso.md).
5. No cliente DLNA, abra o servidor HomeHub e selecione a mídia.

**Use somente em rede local confiável.** O painel usa HTTP na porta 18080. Não exponha a administração à internet. A senha do painel não restringe os clientes DLNA. Confira os arquivos compartilhados.

## Recursos

- Ajuste a prioridade de cada arquivo durante o download e acompanhe a verificação de peças.
- Importe pastas, monitore o envio e consulte o espaço interno e externo.
- Controle os serviços e consulte gráficos de hardware e tráfego no histórico.

[Compilar](docs/compilacao-android.md) · [Componentes nativos](docs/compilacao-nativa.md) · [Segurança](SECURITY.md) · [Contribuir](CONTRIBUTING.md) · [Relatar problema](https://github.com/Ratelli/HomeHub-Seedbox-Stream/issues)

Código próprio sob [licença MIT](LICENSE). Consulte os [avisos de terceiros](THIRD_PARTY_NOTICES.md).

## Novidades da versão 1.0.1

- Corrige a reserva de espaço interno ao adicionar torrents. Os dados já verificados deixam de contar como espaço pendente. A margem de 256 MiB permanece.
- Após a primeira verificação integral de uma importação para seed, o HomeHub deixa o Transmission decidir quando verificar novamente. Divergências continuam bloqueando o seed.
- Evita repetir a preparação no HD externo para downloads completos elegíveis, com todos os arquivos selecionados e conferidos no mesmo volume. Downloads incompletos e dados incertos mantêm as proteções.

<details>
<summary>Imagens do aplicativo</summary>

![Aplicativo Android](docs/images/app-android.png)

![Dashboard](docs/images/dashboard.png)

![Torrents](docs/images/torrents.png)

![Arquivos](docs/images/arquivos.png)

![Serviços](docs/images/servicos.png)

![TV LG 1](docs/images/tv-lg-1.png)

![TV LG 2](docs/images/tv-lg-2.png)

![VLC 1](docs/images/vlc-1.png)

![VLC 2](docs/images/vlc-2.png)

</details>
