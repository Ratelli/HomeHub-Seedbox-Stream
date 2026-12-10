# Histórico de versões

## 0.1.0-beta — R7 (10/12/2026)

- Aplicativo Android independente do Termux; ARM64, Android 10 ou superior.
- Transmission 4.1.5 e MiniDLNA personalizado; gerenciamento de torrents internos e externos.
- Flask com Cheroot 11.1.2; suporte a transferências de arquivos superiores a 4 GiB quando o sistema de arquivos permite.
- Monitoramento, histórico, quarentena, QR Code e controle dos serviços.
- Downloads do Android acessíveis somente para leitura; compartilhamento DLNA opcional pela aba Arquivos e pelo servidor de mídia.
- Remoção da exceção específica de recuperação legada de identidade externa; preservação do mecanismo de marcador persistente.
- Incorporação dos avisos de terceiros no recurso Android `assets/homehub-third-party-licenses.zip`.

Estado: homologação funcional local informada pelo responsável pelo projeto; testes externos e de estabilidade prolongada pendentes. VersionCode 52.

## 0.0.20.1-beta — referência homologada

- Ajustes finais de interface do aplicativo e painel web.
- Controle dos serviços e QR Code para acesso ao painel.
- Gerenciamento de torrents, arquivos, quarentena, mídia e histórico.
- Intervalos de coleta e retenção do histórico configuráveis.

## Alpha — referência histórica

Implementação inicial no Termux, com Transmission, Flask, monitoramento e DLNA. Mantida como referência histórica separada do aplicativo Android independente.
