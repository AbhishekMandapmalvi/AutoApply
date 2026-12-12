# AutoApply

Assistente local para organizar o perfil profissional, encontrar vagas e preparar um currículo por oportunidade. Você conclui a candidatura na página da empresa.

Baseado no [AutoApply de Abhishek Mandapmalvi](https://github.com/AbhishekMandapmalvi/AutoApply), distribuído sob a [licença MIT](LICENSE).

## Instalação no Windows

Com Python 3.11 ou mais recente, abra o PowerShell na pasta do projeto e execute:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe run.py
```

Abra no navegador o endereço local que aparece no terminal, normalmente **http://127.0.0.1:5000**. Encerre com **Ctrl+C**.

O perfil, o histórico e os currículos ficam em `%USERPROFILE%\.autoapply`. Para fazer um teste com dados separados, defina `$env:AUTOAPPLY_DATA_DIR = "$PWD\.validation\teste"` antes de iniciar.

## Como usar

1. Em **Meu perfil**, cadastre suas informações ou importe um currículo em PDF, DOCX, TXT ou Markdown. Revise e marque quais fatos você confirma.
2. Em **Preferências de vagas**, defina cargos, localidades e modalidades de trabalho.
3. Em **Vagas e candidaturas**, adicione páginas de carreiras do Greenhouse ou do Lever e execute a busca. Confira a descrição, os requisitos e as lacunas. A pontuação indica aderência ao perfil.
4. Gere e revise o currículo antes de baixar o PDF ou DOCX. Use **Abrir vaga** para se candidatar no site da empresa e atualize o status no AutoApply.

A extração local de documentos e a geração de currículo com os fatos confirmados funcionam sem chave. Para usar as opções de IA, configure seu provedor em **Configurações**. A interface informa quais dados são enviados ao provedor, e o aplicativo usa o cofre do sistema para guardar a chave.

## Testes

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m pytest
```
