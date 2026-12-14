# AutoApply

Assistente local para organizar o perfil profissional, encontrar vagas e preparar um currículo por oportunidade. Você conclui a candidatura na página da empresa.

Baseado no [AutoApply de Abhishek Mandapmalvi](https://github.com/AbhishekMandapmalvi/AutoApply), distribuído sob a [licença MIT](LICENSE).

## Instalação

Com Python 3.11 ou mais recente, execute os comandos na pasta do projeto. No Windows, use o Prompt de Comando (CMD).

```cmd
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe run.py
```

No Linux, use o terminal.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python run.py
```

Abra o endereço exibido no terminal, normalmente <http://127.0.0.1:5000>. Use **Ctrl+C** para encerrar.

O perfil, o histórico e os currículos ficam na pasta `.autoapply` do seu usuário. Para testar com dados separados, defina `AUTOAPPLY_DATA_DIR` antes de iniciar.

## Como usar

1. Abra **Conversa** para contar sua trajetória no vocabulário da sua área. Você pode pausar, retomar, navegar pelas perguntas já respondidas e corrigir a resposta mais recente quando a entrevista guardar o estado anterior. Em **Meu perfil**, importe um PDF, DOCX, TXT ou Markdown, confira os contatos e fatos e confirme o que quiser usar no currículo. Salve a revisão e aprove o perfil para buscar vagas.
2. Em **Preferências**, informe cargos, cidades, modalidade, contrato, salário e empresas bloqueadas. Abra as opções avançadas para outros filtros. Para vagas internacionais, indique destinos, autorizações de trabalho e necessidade de patrocínio. O salário desejado orienta a busca e o mínimo para mudança serve de referência para avaliar a realocação.
3. Em **Vagas**, use **Buscar em várias fontes**. Configure as fontes e empresas que quer consultar, ou abra a busca diretamente nos portais pelos atalhos. Use **Importar alerta ou link** para salvar um anúncio. Quando a descrição estiver indisponível, abra a fonte e cole o texto completo para comparar.
4. Abra uma vaga e compare os requisitos com os fatos que você confirmou. Revise as lacunas e o currículo ao lado da vaga antes de aprovar itens e baixar o PDF ou DOCX. Para gerar outra versão, volte à comparação. O **Histórico** guarda as vagas e mantém disponíveis os currículos já salvos.

O perfil e as preferências são salvos automaticamente. Confira a indicação de salvamento antes de fechar o navegador.

Nas perguntas abertas, use **Ditar resposta** em um navegador com reconhecimento de fala, como o Chrome. Permita o acesso ao microfone e revise a transcrição em português do Brasil antes de responder. O navegador pode processar o áudio em seu serviço de reconhecimento. Você também pode digitar diretamente.

## Fontes de vagas

Os quadros públicos de Greenhouse, Lever, Ashby, SmartRecruiters e Workable são consultados por empresa cadastrada. JSearch e SerpApi são agregadores opcionais. A busca da IA complementa as fontes quando há um modelo autorizado. O relatório de cada busca mostra resultados por fonte, descartes, erros, filtros ampliados e a cota conhecida.

Para configurar um agregador, obtenha uma chave no [OpenWeb Ninja](https://www.openwebninja.com/api/jsearch) ou no [SerpApi](https://serpapi.com/dashboard). Execute o comando da fonte escolhida e informe a chave na entrada oculta. No Windows, use o CMD.

```cmd
.venv\Scripts\python.exe scripts\job_source_keys.py set jsearch
.venv\Scripts\python.exe scripts\job_source_keys.py set serpapi
```

No Linux, substitua `.venv\Scripts\python.exe` por `.venv/bin/python` e use `scripts/job_source_keys.py`. Use o mesmo `AUTOAPPLY_DATA_DIR` com que iniciou o app, caso use uma pasta de teste. A chave fica no cofre do sistema. Veja a comparação de cobertura, custos e o benchmark em [Pesquisa das fontes](docs/job-sources.md).

Em **Preferências**, revise os cargos e as variações sugeridas antes de salvar. As consultas enviam os termos selecionados e filtros geográficos ou profissionais. Alertas `.eml` são extraídos localmente, a partir do arquivo fornecido. Links de LinkedIn, Indeed, Glassdoor e Gupy ficam disponíveis para abrir no navegador.

## IA e dados locais

A entrevista e a importação local funcionam sem chave. A busca web usa um modelo compatível com a [API Responses da OpenAI](https://developers.openai.com/api/docs/guides/tools-web-search).

No ícone de **Configurações**, escolha o provedor e conceda ou revogue cada autorização separadamente. A entrevista pode usar respostas profissionais para fazer perguntas de acompanhamento. A busca web usa termos relacionados ao seu perfil. A comparação e o currículo usam a descrição da vaga e fatos confirmados. Os campos de contato da entrevista ficam no computador. A chave é guardada no cofre do sistema quando configurada pelo app.

Para omitir um nome do currículo, registre em **Meu perfil**, na seção de restrições de divulgação, uma regra como “Não divulgar o nome ‘Cliente Exemplo’ no currículo”.

### Usar seu plano do ChatGPT

O AutoApply pode usar uma conta ChatGPT Plus ou Pro elegível por meio da integração oficial em prévia. Solicitações elegíveis consomem o uso incluído no plano. A alternativa **OpenAI** em **Provedor** continua usando sua chave de API. [Documentação da OpenAI](https://developers.openai.com/siwc/token-sharing-open-source)

1. Em **Configurações**, selecione **ChatGPT (usar meu plano)** e clique em **Entrar com ChatGPT**.
2. Entre no ChatGPT no navegador padrão, autorize o AutoApply e volte ao app. Escolha um dos modelos exibidos para sua conta.
3. Clique em **Testar conexão**. O teste envia solicitações reais de exemplo sem usar seu perfil e pode consumir parte do limite do plano. O resultado informa se a busca na web e a saída com JSON Schema funcionaram com o modelo selecionado.
4. Ative as autorizações individuais para os recursos que pretende usar. O login habilita a conexão e cada autorização determina quais operações podem enviar seus dados profissionais.

O AutoApply protege a sessão do ChatGPT e as chaves dos agregadores no Gerenciador de Credenciais do Windows ou em um cofre Secret Service desbloqueado na sua sessão Linux, como o GNOME Keyring. Se a sessão do ChatGPT expirar ou for revogada, volte a **Configurações** para entrar de novo. Use **Sair do ChatGPT** para encerrar a sessão no AutoApply. Pelo link **Gerenciar uso no ChatGPT**, você pode ver os limites e gerenciar o acesso autorizado ao app. [Configurações de uso do ChatGPT](https://chatgpt.com/settings/usage)

## Testes

```cmd
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe scripts\run_test_modules.py
```

Os testes automatizados do login simulam a autorização e as respostas do provedor. Use **Testar conexão** para verificar os recursos com sua conta.
