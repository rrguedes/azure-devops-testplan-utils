# Azure DevOps Test Plan Utils

Relatorio dos planos de testes com estado **Active** de uma organizacao e um
projeto do Azure DevOps Services, usando a API REST 7.1. Requer Python 3.11+
e usa `python-dotenv` para carregar a configuracao local.

## Configuracao e uso

Crie um Personal Access Token (PAT) com escopo **Test Management (Read)**
(`vso.test`). O usuario do token precisa ter acesso ao projeto e aos planos.
Para usar `--limit`, inclua tambem **Work Items (Read)** (`vso.work`), necessario
para consultar a data de criacao dos planos.
Nunca salve o token no codigo, em arquivos versionados ou nos argumentos do comando.

Crie um arquivo `.env` no diretorio de onde executar o comando (normalmente
a raiz do projeto), com sua configuracao:

```dotenv
AZURE_DEVOPS_ORGANIZATION=minha-organizacao
AZURE_DEVOPS_PROJECT="Meu Projeto"
AZURE_DEVOPS_PAT=seu-pat
```

O arquivo e carregado automaticamente por `python-dotenv`, em UTF-8. Variaveis
ja definidas no ambiente tem prioridade sobre o `.env`; `--organization` e
`--project` tem prioridade sobre ambos. O `.env` esta ignorado pelo Git, mas
contem credenciais em texto simples: nao compartilhe nem versione esse arquivo.
Sem `.env`, a configuracao por ambiente continua funcionando.

Execute no PowerShell:

```powershell
uv run azure-devops-testplan-utils
uv run azure-devops-testplan-utils --format json
uv run azure-devops-testplan-utils --format csv --output .\planos.csv
uv run azure-devops-testplan-utils --format json --output .\planos.json
uv run azure-devops-testplan-utils --limit 5
uv run azure-devops-testplan-utils --limit 5 --format csv --output .\planos.csv
```

`--limit N` retorna ate N planos **Active**, ordenados pela data de criacao em
ordem decrescente (mais novos primeiro), em qualquer formato de saida. N deve
ser um inteiro positivo; se houver menos planos, retorna todos os disponiveis.
A data usada e `System.CreatedDate` do work item, nao a data de inicio,
ultima alteracao ou uma estimativa pelo ID. Em datas iguais, o maior ID vem
primeiro. Todas as paginas de planos sao consideradas; somente os selecionados
tem seus pontos de teste consultados. Datas ausentes ou invalidas geram erro,
sem retornar uma selecao possivelmente incorreta.

Sem `--limit`, todos os planos Active continuam sendo retornados na ordem da API,
sem consultar work items nem exigir o escopo adicional.

Informe somente o nome da organizacao, nao sua URL. Organizacao e projeto
tambem podem ser fornecidos por `--organization` e `--project`.

Sem `uv`, instale com `python -m pip install .` e execute
`python -m azure_devops_testplan_utils` com as mesmas opcoes.

## Depuracao no VS Code

Instale as extensoes Python e Python Debugger e execute `uv sync` para preparar
o ambiente `.venv`. Configure o `.env` na raiz do projeto e coloque os breakpoints
em `src/azure_devops_testplan_utils/cli.py` ou no codigo que deseja inspecionar.
Em **Run and Debug**, selecione **Python: Azure DevOps Test Plans** e pressione
**F5**.

A configuracao em [.vscode/launch.json](.vscode/launch.json) executa o modulo
com o Python de `.venv\Scripts\python.exe` no Windows e usa a raiz como diretorio
de trabalho. Assim, o proprio aplicativo carrega o `.env`, sem credenciais na
configuracao do depurador.
Para depurar os cinco mais recentes, acrescente `"args": ["--limit", "5"]`
a configuracao.

## Contagens e conclusao

A unidade e o **ponto de teste** (caso + suite + configuracao). Um mesmo caso
em duas suites ou configuracoes conta duas vezes. O relatorio considera o
resultado atual de cada ponto, nao o historico de execucoes. Inclui a suite
raiz e todas as subsuites, com paginacao de planos e pontos.

| Campo JSON/CSV | Significado |
| --- | --- |
| `plan_id`, `plan_name` | ID e nome do plano Active |
| `total` | Total de pontos distintos no plano |
| `passed` | Resultado Passed |
| `failed` | Resultado Failed (fail) |
| `not_applicable` | Resultado Not Applicable |
| `executed` | Passed + Failed + Not Applicable, conforme a regra adotada |
| `not_executed` | None + Not Executed: agrupa "nao executados" e "not executed" |
| `other` | Demais resultados, incluindo Blocked, Paused, InProgress, Aborted e resultados desconhecidos |
| `other_outcomes` | Detalhamento dos demais resultados, com nomes em minusculas |
| `completion_percent` | `100 * (passed + failed + not_applicable) / total`, arredondado a 2 casas |

Assim, `total = executed + not_executed + other`. Por convencao deste relatorio,
Not Applicable entra em Executados e na conclusao, mesmo sem uma execucao efetiva.
Resultados como Blocked nao sao convertidos em Failed nem em Not Executed.
Planos vazios apresentam conclusao de `0.0%`. A tabela mostra Outros como total;
JSON e CSV incluem seu detalhamento (`other_outcomes` e um objeto JSON na celula CSV).
As colunas JSON/CSV usam nomes estaveis em ingles e CSV usa virgula como separador.

Sem planos Active, JSON retorna `[]` e CSV retorna somente o cabecalho.
Falhas de rede, autenticacao ou resposta invalida encerram com codigo diferente
de zero, sem emitir um relatorio parcial. O timeout de cada requisicao e 30 segundos.
Nao ha retentativas automaticas; em HTTP 429, aguarde e execute novamente.
As leituras sao sequenciais, nao um snapshot transacional do Azure DevOps.

## Testes locais

```powershell
uv run python -m unittest discover -s tests -v
```

Os testes simulam a API; nao precisam de token nem acessam sua organizacao.

## Referencias da API

- [Listagem de planos e filtro de ativos](https://learn.microsoft.com/en-us/rest/api/azure/devops/testplan/test-plans/list?view=azure-devops-rest-7.1)
- [Pontos de teste, resultados e busca recursiva](https://learn.microsoft.com/en-us/rest/api/azure/devops/testplan/test-point/get-points-list?view=azure-devops-rest-7.1)
- [Work items e campo System.CreatedDate](https://learn.microsoft.com/en-us/rest/api/azure/devops/wit/work-items/list?view=azure-devops-rest-7.1)