# Azure DevOps Test Plan Utils

Relatorio dos planos de testes com estado **Active** de uma organizacao e um
projeto do Azure DevOps Services, usando a API REST 7.1. Requer Python 3.11+
e usa `python-dotenv` para carregar a configuracao local.

!image.png

## Configuracao e uso

Crie um Personal Access Token (PAT) com escopo **Test Management (Read)**
(`vso.test`). O usuario do token precisa ter acesso ao projeto e aos planos.
Para selecionar os planos mais recentes (inclusive no comportamento padrao),
inclua tambem **Work Items (Read)** (`vso.work`), necessario para consultar a
data de criacao dos planos.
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

### Instalar e chamar diretamente no Windows

O UV nao e obrigatorio. Para instalar o comando isoladamente e disponibiliza-lo
no `PATH` do Windows, use o `pipx` (que requer Python 3.11 ou superior). Se
`python --version` nao funcionar, instale o Python, por exemplo com WinGet:

```powershell
winget install --exact --id Python.Python.3.13
```

Abra um novo PowerShell e confirme que `python --version` mostra Python 3.11
ou superior. Entao instale o `pipx`:

```powershell
python -m pip install --user pipx
python -m pipx ensurepath
```

Reabra o PowerShell, navegue ate a pasta do projeto e instale:

```powershell
pipx install --backend pip .
```

Depois disso, chame o programa diretamente, sem `uv run`:

```powershell
dev
dev --format json
dev --format csv --output .\planos.csv
dev --format json --output .\planos.json
dev --limit 5
dev --contains palavra-chave --limit 5
dev --limit 5 --format csv --output .\planos.csv
dev --all
```

Se o projeto ja estava instalado com `pipx`, atualize a instalacao a partir da
pasta do projeto para registrar o novo comando:

```powershell
pipx install --force --backend pip .
```

Execute a partir da pasta que contem o `.env`, pois a configuracao e carregada
do diretorio atual. Se o comando nao for encontrado, confira se o diretorio
de scripts do `pipx` esta no `PATH` e abra um novo terminal.

Por padrao, o comando retorna ate 3 planos **Active** mais recentes. `--limit N`
define outra quantidade; `--limit` sem valor tambem usa 3. Os planos sao ordenados pela data de criacao em
ordem decrescente (mais novos primeiro), em qualquer formato de saida. N deve
ser um inteiro positivo; se houver menos planos, retorna todos os disponiveis.
A data usada e `System.CreatedDate` do work item, nao a data de inicio,
ultima alteracao ou uma estimativa pelo ID. Em datas iguais, o maior ID vem
primeiro. Todas as paginas de planos sao consideradas; somente os selecionados
tem seus pontos de teste consultados. Datas ausentes ou invalidas geram erro,
sem retornar uma selecao possivelmente incorreta.

Use `--all` para retornar todos os planos Active na ordem da API, sem consultar
work items nem exigir o escopo adicional. `--all` e `--limit` nao podem ser
usados juntos.

`--contains TEXTO` filtra pelo titulo, sem diferenciar maiusculas de minusculas.
O texto pode aparecer em qualquer posicao, inclusive no inicio. O filtro e
aplicado antes do limite: `--contains Geofence --limit 5` retorna ate cinco
planos correspondentes mais recentes. Para texto com espacos, use aspas, por
exemplo `--contains "teste de regressao"`. O filtro tambem funciona com `--all`.

O progresso aparece no terminal de erro: mostra a busca das paginas de planos,
das datas e dos pontos, com uma barra quando o total e conhecido. A barra dos
pontos conta planos concluidos, nao o tempo restante. Quando o terminal de erro
esta redirecionado, o progresso nao e exibido; JSON e CSV nao sao alterados.

Informe somente o nome da organizacao, nao sua URL. Organizacao e projeto
tambem podem ser fornecidos por `--organization` e `--project`.

Para desenvolvimento, ainda e possivel usar `uv run` sem instalar o comando.
Como alternativa ao `pipx`, `python -m pip install .` instala o pacote no ambiente
Python atual; o comando de console fica disponivel nesse ambiente e tambem pode
ser executado como `python -m azure_devops_testplan_utils`.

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
