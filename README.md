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

1. Em **Meu perfil**, comece a entrevista ou importe um currículo em PDF, DOCX, TXT ou Markdown. Responda uma pergunta por vez, pause quando quiser e retome do rascunho preservado. Confira os fatos e aprove o perfil para liberar a busca.
2. Em **Preferências de vagas**, ajuste cargos, localidades e modalidades. Para trabalhar em outros países, informe separadamente cidadanias, países de passaportes válidos, autorizações e necessidade de patrocínio.
3. Em **Vagas e candidaturas**, busque na web ou nas empresas cadastradas. **Resultados** mostra a última busca. **Histórico** reúne vagas salvas, candidaturas e análises anteriores. Você também pode começar por **Colar vaga** ou preencher a descrição com um link do Greenhouse ou do Lever.
4. Confira a descrição e os requisitos da vaga. Quando a descrição completa estiver indisponível, abra a fonte e cole o texto. Prepare o rascunho, revise o currículo ao lado da vaga e aprove os itens para baixar em PDF ou DOCX. A candidatura é feita no site da empresa.

A entrevista e a importação local funcionam sem chave. A busca na web usa um modelo compatível com a [API Responses da OpenAI](https://developers.openai.com/api/docs/guides/tools-web-search). A comparação e a redação sob medida usam o provedor configurado. O app informa quais dados serão enviados e guarda a chave no cofre do sistema.

Para omitir um nome do currículo, registre uma regra em **Meu perfil → Revisão do perfil → Restrições de divulgação e precisão**, por exemplo, ‘Não divulgar o nome “Cliente Exemplo” no currículo’. Abra e analise novamente uma vaga salva se o app pedir a atualização da análise antes de gerar ou baixar.

## Testes

```cmd
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m playwright install chromium
.venv\Scripts\python.exe -m pytest
```
