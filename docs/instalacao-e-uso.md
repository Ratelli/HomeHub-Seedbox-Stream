# Instalação e utilização

## Primeiro acesso

1. Baixe o APK assinado a partir da distribuição oficial, quando disponível. Confira o SHA256 publicado.
2. Permita a instalação a partir da origem utilizada apenas se necessário. Revogue essa permissão após instalar.
3. Abra o HomeHub e conceda as permissões necessárias para notificações e armazenamento, conforme a versão do Android e os recursos que utilizará.
4. Inicie o servidor no aplicativo. Acesse o endereço mostrado na tela, ou escaneie o QR Code a partir de outro dispositivo na mesma rede.
5. No primeiro acesso, defina sua senha administrativa. Não reutilize senhas de outros serviços.

Se o painel não abrir, confirme se o servidor está em execução, se os dispositivos estão na mesma rede e se o endereço exibido não mudou. Redes com isolamento de clientes podem bloquear a comunicação.

## Torrents

Adicione um arquivo `.torrent` ou link magnet e selecione o armazenamento autorizado. O Transmission utiliza a porta de pares padrão 51413; ela é distinta da porta administrativa do painel. O funcionamento com trackers privados depende das regras de cada tracker. Não presuma que toda versão do cliente será aceita.

O FAT32 não permite arquivos individuais maiores que 4.294.967.295 bytes. O espaço livre e as permissões do volume continuam limitando as operações. Não remova o cartão enquanto houver gravações ou transferências ativas.

## Arquivos e quarentena

Use o explorador para enviar, baixar e gerenciar arquivos nos diretórios autorizados. A quarentena permite recuperar itens elegíveis antes da expiração. A retenção padrão é de 7 dias; a exclusão definitiva ou expiração não substitui um backup. A revisão de exclusão interrompida fica disponível para arquivos individuais elegíveis com manifesto selado. Confira o plano e confirme explicitamente se deseja prosseguir. Conflitos de identidade e diretórios parcialmente excluídos permanecem protegidos. Antes de remover dados ou desinstalar, copie os arquivos importantes para outro local. Arquivos em diretórios específicos do aplicativo podem ser removidos durante a desinstalação.

Os Downloads do Android são somente leitura nesta Beta. Não é permitido enviar, mover, renomear, apagar ou colocar esses arquivos em quarentena pelo HomeHub.

## Mídia

Ative o servidor de mídia, configure os diretórios permitidos no painel e solicite uma atualização da biblioteca quando necessário. No cliente DLNA (TV ou outro dispositivo compatível), localize o HomeHub na rede. O suporte aos formatos depende também do aparelho de reprodução. Não há promessa de transcodificação. Os Downloads do Android podem ser compartilhados ou deixar de ser compartilhados pela aba Arquivos ou pelo servidor de mídia. O compartilhamento expõe a pasta inteira a clientes DLNA da rede local, sem a autenticação do painel. Remover o compartilhamento não apaga os arquivos.

## Monitoramento

O painel exibe dados de hardware e histórico. A coleta pode ser configurada em 5, 10, 15, 30 ou 60 segundos; a retenção do histórico pode variar de 24 horas a 30 dias. Os padrões são 5 segundos e 48 horas. Nos períodos de até uma hora, são exibidas amostras individuais; nos maiores, agrupamentos temporais fixos. As lacunas são estimadas pelo intervalo atual e pela resolução de exibição: mudanças de frequência e interrupções curtas podem afetar sua interpretação. O histórico não substitui monitoramento externo de disponibilidade.

## Execução prolongada

Em alguns fabricantes, como Xiaomi/MIUI, é necessário permitir inicialização automática e retirar restrições de bateria para que os serviços permaneçam ativos. Em Xiaomi/MIUI, ative também o cadeado do HomeHub nos aplicativos recentes, quando disponível. O aviso dentro do HomeHub usa confirmação manual e não detecta o cadeado real. A opção de iniciar ao ligar depende dessas permissões do sistema. A tentativa de recuperação após encerramento inesperado depende do Android e não foi homologada em aparelho real; não se espera que o serviço ignore uma parada voluntária ou uma parada forçada pelo usuário. Mantenha o aparelho ventilado, use alimentação adequada e interrompa o uso se houver aquecimento anormal, bateria estufada ou danos.

## Atualização e desinstalação

Use versões assinadas pela mesma chave oficial para atualizar o aplicativo. Uma instalação de desenvolvimento com assinatura diferente pode exigir desinstalação antes de instalar a versão oficial, com possível perda de dados. Faça backup antes. Não limpe os dados ou desinstale por rotina.
