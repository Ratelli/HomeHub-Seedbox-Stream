# Compilação do aplicativo Android

## Ambiente

- Android SDK 36, com ferramentas de compilação compatíveis e JDK compatível com a versão do Gradle/AGP do projeto.
- Python 3.14 compatível com a configuração do Chaquopy.
- Arquitetura do APK: arm64-v8a. Android mínimo: API 29; target SDK: 36.
- Use o Gradle Wrapper incluído no projeto e configure o SDK localmente, sem versionar `local.properties`.

## Compilar no Windows

No PowerShell, na pasta `android` do projeto, configure o caminho para o Python de sua máquina:

```powershell
$env:HOMEHUB_BUILD_PYTHON = "C:\caminho\para\python.exe"
.\gradlew.bat assembleRelease --console=plain --stacktrace
```

A configuração utiliza a variável `HOMEHUB_BUILD_PYTHON` em vez de um caminho fixo. O build utiliza os executáveis nativos ARM64 em `app/src/main/jniLibs/arm64-v8a/`. Não substitua esses arquivos por bibliotecas de outra arquitetura.

## Assinatura

A chave oficial de assinatura é privada, fica fora do repositório e não faz parte dos fontes distribuídos. Para uma compilação própria, use uma chave própria. Caso o Gradle produza um APK sem assinatura, alinhe-o com `zipalign` antes de assiná-lo com `apksigner`, e confirme a assinatura com `apksigner verify --verbose --print-certs`. Consulte a [documentação Android](https://developer.android.com/build/building-cmdline?hl=pt-BR).

## Referência homologada

0.1.1-beta, versionCode 55 (RC3 promovido sem recompilação). Chaquopy 17.2.0 e runtime Python 3.14.8. O APK oficial homologado tem SHA256 `362118673a511bb1486f3b188af23ec75ea22eef2fc7b3768fa043dc199d87ce`. A assinatura oficial não é necessária para compilações próprias; use uma chave própria. Não se afirma que builds próprios reproduzam o mesmo hash. Instalação limpa em outros aparelhos ainda não foi homologada nesta versão.
