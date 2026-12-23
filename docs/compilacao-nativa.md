# Componentes nativos: registro de preparação

Este documento registra a proveniência e o procedimento conhecido. Não certifica que a compilação limpa seja reproduzível. O pacote candidato de fontes nativos e as receitas completas devem acompanhar a distribuição após a revisão.

## Identificação

| Componente | Referência |
| --- | --- |
| Transmission | 4.1.5, commit `004527f8d1e96dd853a041fa56a88f699201ed79` |
| MiniDLNA/ReadyMedia | tag `v1_3_3`, commit `1a9b32ee7a1c89e54e9f148199b73f9b33ad45ba` |
| Libid3tag | 0.16.4, commit `fff52d4e27a6f8e3a714bd304e4258d9e1b0dad8` |
| vcpkg | commit `085a2c3559229d0f0828d8eabc5d8acecefef2ba` |
| NDK | r30; versão detalhada preservada nos registros do pacote |

O `configure.ac` do MiniDLNA declara 1.1.3 embora a base Git seja a tag `v1_3_3`. Na R7, os quatro arquivos modificados eram `icons.c`, `libav.h`, `scanner.c` e `upnpsoap.c`. Na Beta 1.1, acrescentou-se uma alteração em `select.c` (veja abaixo). O pacote candidato contém os fontes modificados e o patch. Não reaplique um patch sobre uma árvore que já contém as alterações.

## Transmission: registro do build bem-sucedido

Ambiente WSL/Linux, CMake/Ninja, NDK Android e vcpkg na versão indicada. O triplet `arm64-android` e os commits dos submódulos estão no pacote nativo. As dependências instaladas foram CURL 8.23.0 (OpenSSL), OpenSSL 3.5.10 e Zlib 1.4. O patch local carrega Zlib estática antes de CURL.

A configuração abaixo descreve o comando utilizado, assumindo a árvore de desenvolvimento preparada e as dependências já compiladas. O caminho de exemplo é relativo ao diretório de trabalho.

```bash
export VCPKG_ROOT="$PWD/vcpkg"
export ANDROID_NDK_HOME="$PWD/android-ndk-r30"
export ANDROID_NDK_ROOT="$ANDROID_NDK_HOME"
ROOT="$PWD"
DEPS="$ROOT/vcpkg/installed/arm64-android"
BUILD="$ROOT/build-transmission-4.1.5-arm64"
cmake -S "$ROOT/transmission-4.1.5" -B "$BUILD" -G Ninja \
 -DCMAKE_BUILD_TYPE=Release \
 -DCMAKE_TOOLCHAIN_FILE="$ROOT/vcpkg/scripts/buildsystems/vcpkg.cmake" \
 -DVCPKG_TARGET_TRIPLET=arm64-android \
 -DVCPKG_OVERLAY_TRIPLETS="$ROOT/triplets" \
 -DVCPKG_TARGET_ANDROID=ON -DVCPKG_MANIFEST_MODE=OFF \
 -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-29 -DANDROID_STL=c++_static \
 -DZLIB_ROOT="$DEPS" -DZLIB_USE_STATIC_LIBS=ON -DCURL_USE_STATIC_LIBS=ON \
 -DOPENSSL_ROOT_DIR="$DEPS" -DOPENSSL_USE_STATIC_LIBS=ON \
 -DTHREADS_HAVE_PTHREAD_ARG=TRUE \
 -DENABLE_DAEMON=ON -DENABLE_CLI=OFF -DENABLE_GTK=OFF -DENABLE_QT=OFF \
 -DENABLE_MAC=OFF -DENABLE_UTILS=OFF -DENABLE_TESTS=OFF -DENABLE_NLS=OFF \
 -DENABLE_UTP=ON -DENABLE_WERROR=OFF -DWITH_CRYPTO=openssl \
 -DWITH_INOTIFY=ON -DWITH_KQUEUE=OFF -DWITH_SYSTEMD=OFF \
 -DUSE_SYSTEM_B64=OFF -DUSE_SYSTEM_DEFLATE=OFF -DUSE_SYSTEM_DHT=OFF \
 -DUSE_SYSTEM_EVENT2=OFF -DUSE_SYSTEM_MINIUPNPC=OFF -DUSE_SYSTEM_NATPMP=OFF \
 -DUSE_SYSTEM_PSL=OFF -DUSE_SYSTEM_UTP=OFF
cmake --build "$BUILD" --target transmission-daemon --parallel 2
```

No build de referência, a configuração aninhada da Libevent falhou ao detectar pthread. Após confirmar a compilação e vinculação de uma pequena aplicação pthread para Android 29, a seguinte correção foi aplicada à árvore de build existente, sem desabilitar threads:

```bash
cmake -S "$ROOT/transmission-4.1.5/third-party/libevent" \
 -B "$BUILD/third-party/libevent.bld/src/event-build" \
 -DCMAKE_HAVE_LIBC_PTHREAD:INTERNAL=1 \
 -DTHREADS_HAVE_PTHREAD_ARG:BOOL=FALSE \
 -DEVENT__DISABLE_THREAD_SUPPORT:BOOL=OFF
cmake --build "$BUILD" --target transmission-daemon --parallel 2
```

O executável foi preparado com `llvm-strip --strip-all -o destino origem`. Seu SHA256 é `40cdcf6b3cdf6b7f13ffe8d70dc453452a1d741a5f77058adfed8984251e0354`; executou `--version` no Redmi Note 8. O hash identifica a compilação distribuída, não é garantia de que uma nova compilação produzirá bytes idênticos.

## MiniDLNA: registro do build de referência

Compilador `aarch64-linux-android29-clang`; `CFLAGS=-O2 -fPIE`; linker `-pie -Wl,-z,max-page-size=16384`. O configure foi executado com:

```bash
./configure --build=x86_64-pc-linux-gnu --host=aarch64-linux-android \
 --disable-static --disable-nls --with-os-name=Android --with-os-version=10 \
 --with-log-path=/data/local/tmp/homehub-media \
 --with-db-path=/data/local/tmp/homehub-media
```

As opções restantes e os diretórios das bibliotecas estáticas estão registrados em `compilacao/minidlna-flags.txt` no pacote de fontes. O FFmpeg 9.1 foi configurado com `CONFIG_GPL=0`, `CONFIG_NONFREE=0`, `CONFIG_VERSION3=0`. A configuração detalhada foi preservada. O binário personalizado da R7 correspondia ao SHA256 `073b39425e6c3689ac76e28832692ff0f8859ace9f6d825702bd1c964c91ba2d`. Não é o binário da Beta 1.1.

## Pendências antes da redistribuição

- Completar e conferir receitas de obtenção, compilação e instalação das dependências, incluindo Libid3tag, FFmpeg e MiniDLNA; recuperar as instruções reais de aplicação dos patches.
- Confirmar a lista efetiva de bibliotecas vinculadas e preservar os materiais para recompilação ou revinculação conforme as licenças aplicáveis.
- Conferir a correspondência dos fontes e avisos de direitos autorais com os binários distribuídos. O backup privado contém artefatos e configurações adicionais.
- Conferir o inventário final de dependências do APK, incluindo bibliotecas Python, Android e JavaScript.

A geração do pacote de 114 MB e seu SHA256 não substitui essas verificações.

## Complemento da revisão R7

Foram recuperados `ffmpeg-config.mak`, `config.status` e Makefile do MiniDLNA, caches CMake do Transmission, Libevent e Libid3tag e receitas vcpkg. Os registros têm caminhos locais substituídos por `${HOMEHUB_NATIVE_ROOT}`; não são scripts prontos para executar diretamente.

O pacote `HomeHub-MiniDLNA-Relink-0.1.0-beta.tar.gz` contém 31 objetos, 11 bibliotecas estáticas e `revincular.sh`. Em WSL/Linux x86_64, após extrair o pacote, execute `sha256sum -c SHA256-MATERIAIS.txt`, defina `ANDROID_NDK_HOME` apontando para NDK r30 (30.0.16248370) e execute `bash revincular.sh`. O teste produziu um ELF AArch64 PIE com as mesmas dependências dinâmicas e layout das seções executáveis do binário homologado. O SHA256 permaneceu diferente após strip; não se afirma reprodução byte a byte ou equivalência funcional. O binário oficial não foi substituído.

Fontes e receitas do runtime auxiliar também foram preservados. Antes da redistribuição, conferir correspondência com os binários, instruções completas de build/instalação, avisos de alteração nos fontes GPL e licenças restantes. Não publicar os backups privados integrais.

## Receita revisada

Consulte `fontes/compilacao/RECONSTRUIR-ANDROID.md` no pacote nativo da release. A receita FFmpeg inclui `swresample` e `swscale` conforme a configuracao original. As flags de assembly tambem precisam corresponder aos registros preservados. O guia e uma reconstrucao documentada, sem validacao de build limpo.

## MiniDLNA — alteração específica da Beta 1.1

Em 12/12/2026, foi adaptado o patch Debian [20-select-del-after-fini.patch](https://sources.debian.org/patches/minidlna/1.3.3%2Bdfsg-2/20-select-del-after-fini.patch/), de Alexander GQ Gerasiov, relacionado aos bugs #989828 e #1138586. A alteração reinicializa `nevents` em `select_fini` e trata remoções após finalização ou repetidas em `select_del`.

| Artefato | SHA256 de referência |
| --- | --- |
| `select.c` original | `357ed4e0d6930cea9d6b940659795d18321e5c987b7baaa7ac52ea0c0a098429` |
| `select.c` corrigido (entrada usada no build) | `a731c5be5e4689b54f90788f83e8ba83ef0903ab57923ed852c9082163ae9e11` |
| `select-beta11.o` | `9c9d66f645675bd39af68971b3acb8bd04fe8ca7dbf3e479d62125fc7b66932d` |
| `libminidlna_daemon.so` da Beta 1.1 | `6843cc69bc7c0ce486a04bb28c7bc310bc76a31d2f493983b3442e040fe1faeb` |

A compilação incremental utilizou o NDK r30, `aarch64-linux-android29-clang`, `-DHAVE_CONFIG_H`, `-D_LARGEFILE_SOURCE -D_FILE_OFFSET_BITS=64 -O2 -fPIE`, os cabeçalhos da árvore original e das dependências. Somente o objeto de `select.c` foi substituído no comando de vinculação; os outros 30 objetos e bibliotecas estáticas permaneceram. O executável resultante foi preparado com strip, verificado como ELF AArch64 PIE com alinhamento de segmentos de 16 KiB e homologado no Redmi. A recompilação de controle reproduziu o binário de referência revinculado, não necessariamente o binário original publicado. O binário da Beta 1.1 não foi substituído após a homologação.

Os pacotes de fontes e de revinculação da R7 **não correspondem sozinhos à Beta 1.1**. Devem ser atualizados com o fonte, patch, objeto e receitas desta alteração, preservando os demais materiais e as licenças originais. A compilação limpa completa não foi validada; não há certificação de reprodução byte a byte, nem de auditoria de todas as correções de segurança de terceiros.

## Pacotes preparados para a distribuição 0.1.1-beta

- `HomeHub-Fontes-Nativos-Revisados-0.1.1-beta.tar.gz`: `fontes/compilacao/BETA-1.1-MINIDLNA.md`, patches alternativos para o fonte publicado e para a entrada exata do build, e aviso de alteração datado.
- SHA256 do `select.c` publicado (aviso no comentário, sem alteração de linhas de código): `273049ef72f9f3599787a435c544556d161b02516c17e46f4b230105202267f4`. A entrada exata do build continua `a731c5be5e4689b54f90788f83e8ba83ef0903ab57923ed852c9082163ae9e11`.
- `HomeHub-MiniDLNA-Relink-0.1.1-beta.tar.gz`: objeto corrigido no caminho `objetos/select.o`, outros 30 objetos e 11 bibliotecas estáticas preservados; manifesto atualizado.
- O teste de revinculacao produziu um binario byte a byte identico ao homologado. A compilação limpa integral continua não homologada.
- `HomeHub-Licencas-Distribuicao-0.1.1-beta.zip`: avisos anteriores e complemento específico da Beta 1.1.
- `HomeHub-Runtime-Fontes-Candidato.zip`: pacote anterior reutilizado. Assets do runtime comparados; em requirements-common.imy, 200 arquivos .pyc diferem exclusivamente no timestamp do cabeçalho PEP 552, com payload de bytecode idêntico, e 0 arquivos RECORD apresentam somente diferenças de serialização das mesmas linhas. Os demais conteúdos comparados são idênticos. Esta comparação não certifica a correspondência integral dos fontes do runtime.

Os registros e hashes R7 acima continuam históricos. Confira os hashes dos arquivos de distribuição em `SHA256SUMS.txt`.

## Atualização da versão 1.0

As referências anteriores descrevem etapas históricas. O projeto Android inclui os executáveis de ambas as ABIs em app/src/main/jniLibs. Transmission permanece idêntico à base 41faf0b. Para MiniDLNA, tests/dlna.py contém a transformação final das sete consultas por arquitetura. O procedimento abaixo, executado na raiz do clone com histórico, compara o resultado sem alterar os arquivos.

```sh
python3 -B - <<'PY'
import subprocess,sys,pathlib
sys.path.insert(0,'tests')
import dlna
for abi in dlna.ORIGINAL:
    p=pathlib.Path('android/app/src/main/jniLibs')/abi/'libminidlna_daemon.so'
    raw=subprocess.check_output(['git','show','41faf0b5a5dc0e832bdc6b07f8c03b2f99a41ce1:'+p.as_posix()])
    assert dlna.rewrite(raw,abi)==p.read_bytes()
    print(abi,'OK')
PY
```

O script documenta a modificação dos executáveis anteriores. A reconstrução desde os fontes de terceiros depende também das árvores, patches, ferramentas e receitas das duas arquiteturas.
