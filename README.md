# AutoApply

Assistente local para organizar o perfil profissional, encontrar vagas e preparar um currículo por oportunidade. Você conclui a candidatura na página da empresa.

Baseado no [AutoApply de Abhishek Mandapmalvi](https://github.com/AbhishekMandapmalvi/AutoApply), distribuído sob a [licença MIT](LICENSE).

## Instalação no Windows

Com Python 3.11 ou mais recente, abra o Prompt de Comando (CMD) na pasta do projeto e execute.

```cmd
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .
.venv\Scripts\python.exe run.py
```

Abra o endereço exibido no terminal, normalmente <http://127.0.0.1:5000>. Use **Ctrl+C** para encerrar.

O perfil, o histórico e os currículos ficam em `%USERPROFILE%\.autoapply`. Para testar com dados separados, execute `set "AUTOAPPLY_DATA_DIR=%CD%\.validation\teste"` antes de iniciar.

## Como usar

1. Abra **Conversa** para responder à entrevista. Você pode pausar e retomar. Em **Meu perfil**, importe um PDF, DOCX, TXT ou Markdown, confira os contatos e fatos e confirme o que quiser usar no currículo. Ao revisar a entrevista, salve a revisão e aprove o perfil para buscar vagas.
2. Em **Preferências**, informe cargos, cidades, modalidade, contrato, salário e empresas bloqueadas. Abra as opções avançadas para outros filtros. Para vagas internacionais, indique destinos, autorizações de trabalho e necessidade de patrocínio. O salário desejado orienta a busca e o mínimo para mudança serve de referência para avaliar a realocação.
3. Em **Vagas**, busque na web, consulte empresas cadastradas ou use **Colar vaga**. O preenchimento por link funciona para Greenhouse e Lever. Quando a descrição estiver indisponível, abra a fonte e cole o texto completo.
4. Abra uma vaga e compare os requisitos com os fatos que você confirmou. Revise as lacunas e o currículo ao lado da vaga antes de aprovar itens e baixar o PDF ou DOCX. Para gerar outra versão, volte à comparação. O **Histórico** guarda as vagas e mantém disponíveis os currículos já salvos.

O perfil e as preferências são salvos automaticamente. Confira a indicação de salvamento antes de fechar o navegador.

## IA e dados locais

A entrevista e a importação local funcionam sem chave. A busca web usa um modelo compatível com a [API Responses da OpenAI](https://developers.openai.com/api/docs/guides/tools-web-search).

No ícone de **Configurações**, escolha o provedor e conceda ou revogue cada autorização separadamente. A entrevista pode usar respostas profissionais para fazer perguntas de acompanhamento. A busca web usa termos relacionados ao seu perfil. A comparação e o currículo usam a descrição da vaga e fatos confirmados. Os campos de contato da entrevista ficam no computador. A chave é guardada no cofre do sistema quando configurada pelo app.

Para omitir um nome do currículo, registre em **Meu perfil**, na seção de restrições de divulgação, uma regra como “Não divulgar o nome ‘Cliente Exemplo’ no currículo”.

### Usar seu plano do ChatGPT

No Windows, o AutoApply pode usar uma conta ChatGPT Plus ou Pro elegível por meio da integração oficial em prévia. Solicitações elegíveis consomem o uso incluído no plano. A alternativa **OpenAI** em **Provedor** continua usando sua chave de API. [Documentação da OpenAI](https://developers.openai.com/siwc/token-sharing-open-source)

1. Em **Configurações**, selecione **ChatGPT (usar meu plano)** e clique em **Entrar com ChatGPT**.
2. Entre no ChatGPT no navegador padrão, autorize o AutoApply e volte ao app. Escolha um dos modelos exibidos para sua conta.
3. Clique em **Testar conexão**. O teste envia solicitações reais de exemplo sem usar seu perfil e pode consumir parte do limite do plano. O resultado informa se a busca na web e a saída com JSON Schema funcionaram com o modelo selecionado.
4. Ative as autorizações individuais para os recursos que pretende usar. O login habilita a conexão e cada autorização determina quais operações podem enviar seus dados profissionais.

O AutoApply protege as credenciais da sessão com o cofre do Windows e tenta renovar a sessão automaticamente. Se ela expirar ou for revogada, volte a **Configurações** para entrar de novo. Use **Sair do ChatGPT** para encerrar a sessão no AutoApply. Pelo link **Gerenciar uso no ChatGPT**, você pode ver os limites e gerenciar o acesso autorizado ao app. [Configurações de uso do ChatGPT](https://chatgpt.com/settings/usage)

## Testes

```cmd
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe scripts\run_test_modules.py
```

Os testes automatizados do login simulam a autorização e as respostas do provedor. Use **Testar conexão** para verificar os recursos com sua conta.
