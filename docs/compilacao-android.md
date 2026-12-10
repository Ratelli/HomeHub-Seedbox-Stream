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

0.1.0-beta, versionCode 52. Chaquopy 17.2.0 e runtime Python 3.14.8. O código e os binários do APK homologado são preservados no backup privado. A assinatura oficial não é necessária para compilações próprias; use uma chave própria. Testes de instalação limpa da R7 em outros aparelhos ainda não foram documentados.
