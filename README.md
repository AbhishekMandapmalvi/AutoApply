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

Abra no navegador o endereço local que aparece no terminal, normalmente **http://127.0.0.1:5000**. Encerre com **Ctrl+C**.

O perfil, o histórico e os currículos ficam em `%USERPROFILE%\.autoapply`. Para fazer um teste com dados separados, execute `set "AUTOAPPLY_DATA_DIR=%CD%\.validation\teste"` antes de iniciar.

## Como usar

1. Em **Meu perfil**, abra **Começar entrevista**. Você pode responder uma pergunta por vez, abrir exemplos, pular ou pausar e voltar depois. Se tiver um currículo em PDF, DOCX, TXT ou Markdown, você pode importá-lo antes de começar para aproveitar as informações do documento. Revise o resumo, confirme os fatos profissionais e aprove o perfil para liberar a busca. O editor manual fica em **Revisão do perfil**.
2. Em **Preferências de vagas**, ajuste cargos, localidades e modalidades de trabalho. Para vagas internacionais, informe só os países de cidadania e de passaportes válidos. Registre separadamente os países onde já tem autorização de trabalho ou sabe que precisa de patrocínio. Esses dados ficam no perfil local.
3. Em **Vagas e candidaturas → Analisar vaga colada**, cole a descrição completa. Para links de vagas do Greenhouse ou Lever, **Preencher pelo link** consulta a fonte e carrega a descrição quando disponível. Após autorizar a IA, cada requisito é comparado com os fatos confirmados.
4. Prepare o rascunho, compare cada item com seu trecho de origem e aprove os itens que quer baixar em PDF ou DOCX. Por padrão, a IA redige o conteúdo no idioma identificado na descrição. Você conclui a candidatura no site da empresa.
5. Para encontrar novas vagas na web, use **Vagas e candidaturas → Buscar na web**. A busca prioriza vagas no Brasil e remotas com contratação no Brasil. O histórico guarda os links originais. Quando a fonte não permite confirmar a situação ou carregar a descrição completa, confira a vaga pelo link e cole o texto para analisar. **Buscar nas empresas cadastradas** continua consultando o Greenhouse e o Lever diretamente.

A entrevista em modo local, a extração local de documentos e a geração convencional de currículo para as fontes cadastradas funcionam sem chave. A comparação e a redação sob medida para uma vaga colada usam a IA. Para usar as opções de IA, configure seu provedor em **Configurações**. Na entrevista, a IA pode estruturar sua resposta profissional e propor uma pergunta de seguimento se você autorizar o envio daquela resposta. O aplicativo usa o cofre do sistema para guardar a chave. A busca na web usa a [API Responses da OpenAI](https://developers.openai.com/api/docs/guides/tools-web-search) e envia os termos profissionais e as preferências usadas na consulta. O aplicativo verifica a descrição e a disponibilidade diretamente nas APIs do Greenhouse e do Lever quando há um link compatível.

## Testes

```cmd
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe -m pytest
```
