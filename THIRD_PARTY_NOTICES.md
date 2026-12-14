# Avisos de componentes de terceiros

A licença MIT do HomeHub abrange o código próprio, não substitui as licenças dos componentes incorporados. Os textos originais das licenças e os avisos de direitos autorais devem ser mantidos. Este inventário é preliminar até a inspeção do APK final e a conferência dos fontes correspondentes.

| Componente | Versão / referência | Licença ou referência |
| --- | --- | --- |
| Transmission | 4.1.5 | GPLv2 ou GPLv3, com permissão adicional para OpenSSL |
| MiniDLNA / ReadyMedia | base v1_3_3, com alterações HomeHub e adaptação do patch Debian `20-select-del-after-fini.patch` | GPLv2 exclusivamente; consultar `COPYING` e cabeçalhos |
| FFmpeg | 9.1 | LGPL 2.1 ou posterior, conforme a configuração sem GPL/nonfree/version3; consultar textos originais |
| Libid3tag | 0.16.4 | Consultar `COPYING` e os avisos dos fontes |
| CURL | 8.23.0 | Licença curl |
| OpenSSL | 3.5.10 | Apache-2.0 |
| Zlib | 1.4 | Licença zlib |
| Libexif | 0.6.26 | Consultar avisos do pacote |
| Libogg | 1.3.6 | Consultar avisos do pacote |
| FLAC | 1.5.0 | Consultar avisos e licenças conforme os arquivos utilizados |
| Libjpeg-turbo | 3.2.1 | Consultar avisos e licenças do pacote |
| Libvorbis | 1.3.7 | Consultar avisos do pacote |
| SQLite | 3.54.1 | Consultar avisos do pacote |
| Flask | 3.1.3 | BSD-3-Clause |
| Cheroot | 11.1.2 | BSD-3-Clause |
| more-itertools | 11.2.1 | Consultar licença original |
| jaraco.functools | 4.6.0 | Consultar licença original |
| qrcode | 8.2 | Consultar licença original |
| Chart.js | 4.4.9 | MIT; preservar avisos originais |
| CPython | 3.14.8 | Licenças e avisos originais |
| Chaquopy | 17.2.0 | MIT; componentes do runtime têm licenças próprias |
| Click, Blinker, itsdangerous, Jinja2, MarkupSafe, Werkzeug | 8.5.1, 1.9.0, 2.2.0, 3.1.6, 3.0.4, 3.1.9 | Avisos originais dos pacotes |
| setuptools, pyelftools | 68.2.2, 0.26 | Avisos originais dos pacotes |
| @kurkle/color | 0.3.2 | Aviso original |
| Kotlin, Kotlin Coroutines | 2.2.10, 1.9.0 | Avisos originais |
| AndroidX Core KTX, Activity KTX | 1.18.0, 1.13.0 | Avisos originais |
| AppCompat, ConstraintLayout, Material Components | 1.6.1, 2.1.4, 1.10.0 | Avisos originais |

O pacote candidato de fontes nativos contém fontes do Transmission, MiniDLNA, Libid3tag, submódulos, dependências nativas, patches e registros de compilação. Antes de distribuir os binários, disponibilizar os fontes correspondentes e os materiais de recompilação/revinculação exigidos, acompanhados de suas licenças originais. O link definitivo do pacote será incluído na distribuição após a revisão. Não anunciar conformidade completa apenas com base neste inventário.

Referências dos projetos: [Transmission](https://transmissionbt.com/), [ReadyMedia](https://sourceforge.net/projects/minidlna/), [FFmpeg](https://ffmpeg.org/) e [orientações de licença do FFmpeg](https://ffmpeg.org/legal.html), [Chart.js](https://www.chartjs.org/).

## Materiais preservados na R7

O recurso `android/app/src/main/assets/homehub-third-party-licenses.zip` contém 119 avisos coletados, manifesto e inventário Android. O pacote externo consolidado amplia esse recurso com as atribuições Android e demais avisos complementares. Os fontes nativos candidatos, registros complementares, materiais de revinculação e fontes/receitas auxiliares do runtime foram preservados separadamente. A revisão final dos avisos Android e da suficiência dos fontes correspondentes continua necessária. Não distribuir apenas o APK isolado.

## Atribuicao JPEG

This software is based in part on the work of the Independent JPEG Group.

## Arquivos da distribuicao

Os materiais da R7 (0.1.0-beta) constituem a referência anterior; não pressupor que os arquivos já estejam publicados. A distribuição 0.1.1-beta deve disponibilizar os fontes e materiais correspondentes ao MiniDLNA corrigido, juntamente com os demais componentes, na página Releases. Consulte `SHA256SUMS.txt`. O inventário não certifica suficiência jurídica ou reprodução byte a byte.

## Alteração MiniDLNA na Beta 1.1

Em 12/12/2026, o HomeHub adaptou a correção de `select_fini` e `select_del` do pacote Debian `minidlna 1.3.3+dfsg-2`, de Alexander GQ Gerasiov. Referência: [patch Debian 20-select-del-after-fini.patch](https://sources.debian.org/patches/minidlna/1.3.3%2Bdfsg-2/20-select-del-after-fini.patch/), bugs [#989828](https://bugs.debian.org/989828) e [#1138586](https://bugs.debian.org/1138586). Essa referência é para o patch específico, não para todas as alterações desse pacote Debian. As licenças e os avisos originais são preservados.

O FFmpeg incorporado conserva sua licença LGPL aplicável à configuração utilizada. A distribuição dos fontes correspondentes e dos materiais de revinculação deve respeitar as licenças de cada componente; a licença MIT do código próprio não substitui esses termos.

## Complemento da distribuição Beta 1.1

O pacote `HomeHub-Licencas-Distribuicao-0.1.1-beta.zip` conserva os avisos R7 e acrescenta o aviso datado da alteração do MiniDLNA. Os pacotes `HomeHub-Fontes-Nativos-Revisados-0.1.1-beta.tar.gz` e `HomeHub-MiniDLNA-Relink-0.1.1-beta.tar.gz` incorporam os materiais atualizados. Consulte `SHA256SUMS.txt` na Release. Isso não constitui certificação jurídica ou auditoria integral.
