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

1. Em **Meu perfil**, abra **Começar entrevista**. Você pode responder uma pergunta por vez, pular ou pausar e voltar depois. Se tiver um currículo em PDF, DOCX, TXT ou Markdown, você pode importá-lo antes de começar para aproveitar as informações do documento. Revise o resumo, confirme os fatos profissionais e aprove o perfil para liberar a busca. O editor manual fica em **Revisão do perfil**.
2. Em **Preferências de vagas**, ajuste cargos, localidades e modalidades de trabalho. Para vagas internacionais, informe só os países de cidadania e de passaportes válidos. Registre separadamente os países onde já tem autorização de trabalho ou sabe que precisa de patrocínio. Esses dados ficam no perfil local.
3. Em **Vagas e candidaturas**, adicione páginas de carreiras do Greenhouse ou do Lever e execute a busca. Confira a descrição, os requisitos e as lacunas. A pontuação indica aderência ao perfil.
4. Gere e revise o currículo antes de baixar o PDF ou DOCX. Use **Abrir vaga** para se candidatar no site da empresa e atualize o status no AutoApply.

A entrevista em modo local, a extração local de documentos e a geração de currículo com os fatos confirmados funcionam sem chave. Para usar as opções de IA, configure seu provedor em **Configurações**. Na entrevista, a IA pode estruturar sua resposta profissional e propor uma pergunta de seguimento se você autorizar o envio daquela resposta. O aplicativo usa o cofre do sistema para guardar a chave.

## Testes

```cmd
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe -m pytest
```
