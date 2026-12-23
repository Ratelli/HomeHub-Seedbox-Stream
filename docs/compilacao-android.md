# Compilar e testar a versão 1.0.1

Use Android SDK 36, JDK compatível com AGP 9.5.3, Python 3.11 e o Gradle Wrapper incluído. A distribuição usou Build Tools 36.1.0. Configure o SDK localmente. Não versione local.properties nem material de assinatura.

No PowerShell, na raiz do repositório, com JAVA_HOME e ANDROID_HOME configurados, execute

```powershell
$env:HOMEHUB_BUILD_PYTHON = py -3.11 -c "import sys; print(sys.executable)"
cd android
.\gradlew.bat assembleRelease --console=plain
```

O APK gerado em app/build/outputs/apk/release precisa de assinatura própria para instalação. A chave de distribuição é privada. Uma assinatura diferente impede atualizar a instalação oficial. Use um ambiente de teste separado. O manifesto usa API 24 como mínimo e 36 como alvo. A Activity restringe o processo de 64 bits à API 29 ou superior.

## Testes isolados

Em Linux, na raiz, com Python 3.11+ e Node.js 18+, execute

```sh
python3 -B tests/qa.py android/app/src/main/python/homehub_web
python3 -B tests/qa_101.py android/app/src/main/python/homehub_web
node tests/interface.js
```

Os testes usam dados temporários e simulações. No aparelho, valide a prioridade durante um download com vários arquivos e confira a biblioteca externa por DLNA. A alteração de seleção continua exigindo pausa.
