# Avisos de componentes de terceiros

A licença MIT do HomeHub abrange o código próprio, não substitui as licenças dos componentes incorporados. Os textos originais das licenças e os avisos de direitos autorais devem ser mantidos. Este inventário distingue o conteúdo do APK das referências históricas. As versões das dependências nativas registradas abaixo vêm das receitas anteriores e dependem da confirmação de cada arquitetura.

| Componente | Versão / referência | Licença ou referência |
| --- | --- | --- |
| Transmission | 4.1.5 | GPLv2 ou GPLv3, com permissão adicional para OpenSSL |
| MiniDLNA / ReadyMedia | base v1_3_3, com alterações HomeHub e adaptação do patch Debian `20-select-del-after-fini.patch` | GPLv2 exclusivamente. Consultar `COPYING` e cabeçalhos |
| FFmpeg | 9.1 | LGPL 2.1 ou posterior, conforme a configuração sem GPL/nonfree/version3. Consultar textos originais |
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
| Chart.js | 4.4.9 | MIT. Preservar avisos originais |
| CPython | 3.11.17 (Chaquopy) | Licenças e avisos originais |
| Chaquopy | 17.2.0 | MIT; componentes do runtime têm licenças próprias |
| Click, Blinker, itsdangerous, Jinja2, MarkupSafe, Werkzeug | 8.5.1, 1.9.0, 2.2.0, 3.1.6, 3.0.3, 3.1.9 | Avisos originais dos pacotes |
| setuptools, pyelftools | 68.2.2, 0.26 | Avisos originais dos pacotes |
| @kurkle/color | 0.3.2 | Aviso original |
| Kotlin, Kotlin Coroutines | 2.2.10, 1.9.0 | Avisos originais |
| AndroidX Core KTX, Activity KTX | 1.18.0, 1.13.0 | Avisos originais |
| AppCompat, ConstraintLayout, Material Components | 1.6.1, 2.1.4, 1.10.0 | Avisos originais |

## Inventário da versão 1.0 · build 102

O APK assinado preserva o arquivo histórico de avisos da R7. A referência a CPython 3.14.8 nesse arquivo pertence à versão anterior. A aplicação atual carrega libpython3.11.so em ambas as arquiteturas. O anexo HomeHub-1.0-avisos.zip traz a licença da revisão identificada e separa as referências históricas dos textos extraídos da build 102. O pacote instalado de MarkupSafe é 3.0.3. A referência anterior era 3.0.4 e os textos de licença conferidos são idênticos.

Os 13 pacotes Python incluem 14 ocorrências de avisos não vazios, incluindo repetições entre arquiteturas. Os marcadores Android e os hashes de cada biblioteca compartilhada estão em [inventário da build](docs/inventario-102.md). Marcadores sem versão legível não foram convertidos em versões presumidas.

O projeto inclui [a modificação final das consultas do MiniDLNA](tests/dlna.py) e as [notas de compilação](docs/compilacao-nativa.md). Os componentes externos mantêm suas próprias licenças. Os avisos não substituem os fontes e os materiais de compilação e revinculação.

O anexo HomeHub-1.0-fontes-nativos.tar.gz reúne os fontes nativos, os materiais de revinculação do MiniDLNA nas duas arquiteturas e as alterações das consultas DLNA. A versão ARM32 inclui GNU libiconv 1.19.1. Consulte os avisos e as receitas no anexo.

## Distribuição 1.0.1

O Transmission 4.1.5 e os demais binários nativos permanecem iguais aos da 1.0. Os anexos de avisos e fontes nativos são cópias integrais dos pacotes da 1.0 com nomes atualizados. As referências internas à versão anterior foram preservadas.
