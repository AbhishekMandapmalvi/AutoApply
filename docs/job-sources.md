# Avaliação de fontes de vagas

Verificação de documentação e consultas públicas em 14 de dezembro de 2026. Preços em dólares americanos, segundo os planos publicados pelos fornecedores. A cobertura indica o mercado exposto pelo serviço. A disponibilidade de anúncios para cada cargo e cidade é medida pelo benchmark.

| Fonte | Acesso e custo | Brasil | Descrição e link | Limites e decisão |
| --- | --- | --- | --- | --- |
| JSearch | API oficial do OpenWeb Ninja. Plano gratuito de 200 requisições por mês e limite rígido. Plano Pro de US$ 25 por mês, com condições de excedente. | Código `br` documentado. | Normalmente devolve descrição e opções de candidatura. A API informa quando há um link da empresa ou do ATS. | Cada página consome uma requisição e pode conter até 10 anúncios. Cobertura depende do índice do Google para vagas e da consulta. Conector opcional com a chave direta do fornecedor. [Preço](https://www.openwebninja.com/api/jsearch#pricing), [paginação, links e limites](https://www.openwebninja.com/help/api/jsearch) |
| SerpApi Google Jobs | API oficial do SerpApi. Plano gratuito de 250 buscas por mês e 50 por hora. Plano Starter de US$ 25 por mês. | Parâmetros de país, idioma e cidade. Cobertura por consulta ainda por medir. | Descrição e opções de candidatura quando presentes no índice. A data pode vir como indicação relativa, como “há 3 dias”. | Até 10 anúncios por página. Os anúncios dependem do índice e o fluxo consulta a cota pela conta. Conector opcional. [Preço](https://serpapi.com/pricing), [Google Jobs](https://serpapi.com/google-jobs-api), [cota](https://serpapi.com/account-api) |
| Gupy | Portal de vagas gratuito para candidatos. A API oficial de recrutamento é destinada às empresas clientes. | Portal orientado ao Brasil. | O anúncio público pode ter descrição e link da própria empresa na Gupy. | Os termos de candidatos restringem agregar ou copiar partes da plataforma. O AutoApply usa o botão que abre o portal e pode receber links provenientes de outras fontes ou alertas. Nenhum conector depende do endpoint interno do portal. [Portal](https://portal.gupy.io/), [Diretrizes Gerais do Usuário e Integração com Outros Sistemas](https://www.gupy.io/termos-de-uso-recrutamento-e-selecao-candidatos) |
| Greenhouse | Job Board API oficial sem chave para leitura. Cota numérica gratuita não publicada nessa referência. | Por empresa cadastrada. O quadro consultado do QuintoAndar retornou vagas. | Descrição quando pedida com `content=true`, localização e URL oficial do anúncio. | Identificador do quadro necessário. A API pode limitar tráfego. `updated_at` representa a atualização, e deve ser exibida como tal se usada. [Job Board API](https://docs.greenhouse.io/job-board.html) |
| Lever | Postings API oficial de leitura, pública por empresa. Cota numérica de leitura não publicada nessa referência. | Por empresa cadastrada e localizações anunciadas. | Descrição, página do anúncio e link de candidatura quando publicados. | Quadro global ou europeu. A documentação distingue o limite de envio de candidaturas das operações de leitura. [Postings API](https://github.com/lever/postings-api) |
| Ashby | Job Postings API oficial de leitura por quadro. Cota numérica não publicada nessa referência. | Por empresa cadastrada e localizações anunciadas. | Descrição, links de anúncio e candidatura, localização, modalidade e data quando preenchidas. | Inclui vagas acessíveis por link que podem estar fora da listagem. O conector deve usar o indicador de publicação no quadro. [Job Postings API](https://developers.ashbyhq.com/docs/public-job-posting-api) |
| SmartRecruiters | Posting API pública por empresa. Cota numérica não publicada nessa referência. | Por empresa cadastrada e localizações anunciadas. | A lista traz os dados básicos; o detalhe pode trazer descrição em seções e link de candidatura. | A leitura do detalhe multiplica o custo de rede. Limitar requisições e tratar ausência de detalhe como um estado normal. [Posting API](https://developers.smartrecruiters.com/docs/endpoints) |
| Workable | Endpoint público para vagas publicadas. A API privada de conta tem regras e escopos próprios. Cota numérica de leitura pública não publicada. | Por empresa cadastrada e localizações anunciadas. | `details=true` solicita detalhes, inclusive descrição. Link aponta à publicação da empresa. | Depende do identificador da conta. O endpoint documentado redirecionou para o widget público, que foi consultado diretamente. [Acesso público e API de conta](https://help.workable.com/hc/en-us/articles/115012771647-Using-the-Workable-API-to-create-a-careers-page) |
| Adzuna | API oficial com ID e chave após cadastro. Existe modalidade gratuita de avaliação. Limites atuais variam por conta. | O esquema oficial inclui o código `br`. Uma pesquisa autorizada no Brasil ainda não foi rodada. | A busca fornece trecho e URL de redirecionamento do Adzuna. | O ganho de descrição completa precisa ser demonstrado antes de configurar outra integração. [Esquema oficial](https://developer.adzuna.com/swagger/spec/test2.json), [resposta da busca](https://developer.adzuna.com/docs/search), [uso e limites](https://developer.adzuna.com/docs/terms_of_service) |
| Jooble | REST API oficial com chave por país, solicitada no portal regional. Plano gratuito de 100 chamadas por dia por chave, com reinício à meia-noite UTC. | Portal e chave do Brasil. | Trecho e link para a página do anúncio no Jooble, que pode redirecionar. | Alternativa a reavaliar para cobertura. Entra como possível origem de links agregados, sem configurar outra credencial por enquanto. [Portal para chaves no Brasil](https://br.jooble.org/api/about), [documentação e limites](https://help.jooble.org/en/support/solutions/articles/60001448238) |
| Careerjet | API oficial para publishers com chave e Referer do site cadastrado. Cota ou mensalidade pública não confirmada. | Locale `pt_BR` em exemplo oficial. | Trecho da descrição e link rastreado para a vaga. | Exige enviar IP explícito e agente do navegador do usuário, além do Referer. O AutoApply limita os dados enviados aos critérios de busca. [Exemplo brasileiro](https://www.careerjet.com.br/partners/api/javascript), [parâmetros e formato](https://www.careerjet.com/partners/api) |

Os agregadores são alternativas configuráveis. Habilite só um para economizar cota ou rode o comparativo antes de escolher. A busca do AutoApply usa os quadros empresariais cadastrados e pode complementar com as outras opções habilitadas. O aplicativo lê os links de LinkedIn, Indeed e Glassdoor fornecidos por parceiros, busca web ou importação. O navegador abre o site para você decidir se continua.

## Verificação real sem credenciais

| Consulta | Resultado observado |
| --- | --- |
| Greenhouse, quadro QuintoAndar | HTTP 200, 90 anúncios e 90 campos de descrição. |
| Lever, quadro Palantir | HTTP 200, 309 anúncios e 309 campos de descrição. |
| Ashby, quadro Linear | HTTP 200, 30 anúncios e 30 campos de descrição. |
| SmartRecruiters, quadro BoschGroup | HTTP 200 na lista limitada a 3 anúncios. A primeira consulta de detalhe retornou 4 seções de descrição. |
| Workable, quadro Careers | HTTP 200, 2 anúncios e 2 campos de descrição no widget público com `details=true`. |
| Gupy, busca pública de estoquista em São Paulo | HTTP 200 no endereço de navegação do portal. Nenhum anúncio foi coletado diretamente. |
| Vagas.com, busca de estoquista em São Paulo | HTTP 200 com o título correspondente ao cargo e à cidade. |
| Indeed e LinkedIn, busca pública no Brasil | O endereço do Indeed tinha título correspondente no índice consultado. O teste a partir da rede de desenvolvimento recebeu, respectivamente, HTTP 403 e HTTP 429. Os botões abrem o navegador do usuário. |

Essas contagens são de quadros de empresas em um momento específico e incluem anúncios de outras regiões. Os testes automatizados dos conectores pagos usam respostas de exemplo. O comparativo com as mesmas três consultas e o ganho em descrições dependem de rodar o script com pelo menos uma chave própria.

## Benchmark em três buscas

No CMD, com o ambiente Python do AutoApply já instalado:

```cmd
.venv\Scripts\python.exe scripts\benchmark_job_sources.py --prompt-keys --output resultados-vagas.json
```

O script pede cada chave sem eco. Pressione Enter para pular uma fonte. Também aceita as variáveis de sessão `OPENWEBNINJA_API_KEY` para JSearch e `SERPAPI_API_KEY` para SerpApi. As consultas padrão são Auxiliar de estoque em Curitiba, Assistente administrativo em São Paulo e Enfermeiro em Recife. Use três argumentos `--query "Cargo | Cidade | Estado"` para trocar os casos. `--source jsearch` ou `--source serpapi` limita a uma fonte.

Cada consulta requisita somente a primeira página e mostra contagem de vagas, domínios de origem, quantidade com descrição, links diretos identificados e saldo quando disponível. O script também aceita as chaves já armazenadas no cofre. Use `--baseline-chatgpt` para rodar as mesmas três buscas pelo fluxo anterior com a IA configurada. Essa opção usa três chamadas adicionais. Se já tiver números da versão anterior, salve-os no formato abaixo e passe `--baseline referencia.json`.

```json
{
  "results": [
    {
      "query": ["Auxiliar de estoque", "Curitiba", "Paraná"],
      "state": "ok",
      "jobs": 0,
      "descriptions": 0
    }
  ]
}
```

Os zeros acima são exemplos de formato. O script calcula diferenças somente para as consultas que têm uma medição correspondente.
