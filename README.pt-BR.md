# EcoSimStudio

[![PyPI](https://img.shields.io/pypi/v/ecosim-studio)](https://pypi.org/project/ecosim-studio/)
[![Python](https://img.shields.io/pypi/pyversions/ecosim-studio)](https://pypi.org/project/ecosim-studio/)
[![Tests](https://github.com/sergiolmrivero/ecosim_studio/actions/workflows/tests.yml/badge.svg)](https://github.com/sergiolmrivero/ecosim_studio/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/pypi/l/ecosim-studio)](https://github.com/sergiolmrivero/ecosim_studio/blob/main/LICENSE)

*[English](README.md) | Português*

Aplicação web local para modelos [ABMEcoSim](https://pypi.org/project/ABMEcoSim/). Permite:

1. **Modelo e Cenários**: definir em formulários o `model.json` e os `scenarios.json`, lê-los e
   atualizá-los. Os dois formatos são aceitos: o antigo (listas) e o novo (dicionários). O
   arquivo é sempre gravado no formato novo, com cópia de segurança em `.studio_backups/`.
2. **Código**: gerar, a partir do modelo e dos cenários, um esqueleto de `agents/` e `spaces/`. É
   uma classe `DiscreteEventAgent` por tipo de agente e uma `Space` por tipo de espaço, com as
   variáveis e os parâmetros listados. O esqueleto já executa.
3. **Execução e Dashboard**: executar o modelo, como no `execute_model.py`, e explorar os
   resultados, como no `Kaldor_Schumpeter_corrigido.ipynb`:
   - séries por período com uma linha por réplica e a média das réplicas;
   - média, soma ou outra estatística entre os agentes;
   - variáveis dos espaços;
   - distribuição entre agentes num período (histograma, Gini, maior participação);
   - CSV agregado ou bruto.

Usa só a biblioteca padrão do Python, mais o que o ABMEcoSim já exige: numpy, pandas e pyarrow.
Não há framework web nem etapa de build.

## Instalar

```bash
pip install ecosim-studio        # instala também o ABMEcoSim, numpy, pandas e pyarrow
```

## Executar

```bash
ecosimstudio --open              # http://127.0.0.1:8765, workspace em ./workspace
# ou
python -m ecosim_studio --open
```

O produto se chama EcoSimStudio; o pacote no PyPI continua com o nome `ecosim-studio`. Os comandos
`ecosimstudio` e `ecosim-studio` são iguais.

O workspace (projetos e execuções) fica na pasta `workspace/` do diretório atual; use
`--workspace` para escolher outro lugar.

### A partir do código-fonte

```bash
git clone https://github.com/sergiolmrivero/ecosim_studio.git
cd ecosim_studio
pip install -e .                 # modo editável: ecosim-studio passa a usar este código
# ou, sem instalar:
pip install -r requirements.txt
python run_studio.py --open      # workspace em ./workspace, ao lado do run_studio.py
```

### Projetos escritos para o EcoSimpy

A partir da versão 0.1.0 a aplicação usa o ABMEcoSim, o novo nome do EcoSimpy; as funções são as
mesmas. Um projeto que importa o EcoSimpy pode ser aberto e editado, mas precisa ser convertido antes
de executar. Ao abrir um deles, a aplicação mostra as linhas que mudam e pergunta antes de converter.
O mesmo pode ser feito na linha de comando:

```bash
ecosimstudio migrate caminho/do/projeto           # mostra as diferenças e pergunta
ecosimstudio migrate caminho/do/projeto --texts   # muda também comentários, textos e notebooks
```

- Os arquivos originais são copiados antes para `.studio_backups/<data>_migration/files/`. Se o código
  convertido não puder ser importado, a aplicação oferece restaurá-los.
- Um import feito a partir de um texto (`importlib.import_module("EcoSimpy")`) ou um pacote que precisa
  do EcoSimpy não é convertido: o arquivo e a linha são mostrados, e a mudança é feita à mão.
- **Sementes**: a semente escolhida para uma execução agora tem precedência sobre um `seed` no
  `model.json`, e o framework deriva dela uma semente para cada cenário e replicação. Por isso a mesma
  semente dá sorteios diferentes dos da versão 0.0.5; dentro desta versão, os resultados são
  reproduzíveis.

### Modelos existentes

Para trazer um modelo existente:

```bash
# copia o projeto para o workspace (o original não é alterado)
ecosim-studio --import ../../models/Kaldor_Schumpeter

# ou edita a pasta original no lugar (cópias de segurança em .studio_backups/)
ecosim-studio --link ../../models/Kaldor_Schumpeter
```

As mesmas opções existem nos botões **New project** e **Import** da interface.
As listas de arquivos são relidas ao abrir a aba **Execution**, pelo botão **Refresh files** dessa
aba e pelo **Reload** das abas Model e Scenarios, então arquivos criados nas pastas do projeto fora
do Studio aparecem sem reabrir o projeto.
A cópia traz o modelo e seus arquivos de dados (CSV, parquet, ...), mas não o conteúdo de `runs/`,
`results/` e `analisys/`, nem caches, `.git`, ambientes virtuais e `.studio_backups/`; o
`config.json` dela passa a apontar para a cópia.

O botão **Export** copia o projeto atual para uma pasta que você escolhe (um caminho absoluto), por
exemplo para compartilhá-lo ou guardá-lo fora do workspace. A cópia deixa de fora caches, `.git`,
ambientes virtuais e `.studio_backups/`; o conteúdo de `runs/`, `results/` e `analisys/` só é copiado
se você pedir. O `config.json` passa a apontar para a nova pasta, então a cópia pode ser importada de
novo com **Import**.

O botão **Delete** remove o projeto atual, depois que você digita o nome dele para confirmar. Num
projeto do workspace (criado ou copiado), a pasta é apagada. Num projeto editado no lugar (`--link`),
ele só sai da lista: a pasta não é tocada. As execuções do projeto também são apagadas, a menos que
você desmarque essa opção. Um projeto com uma execução em andamento não pode ser excluído.

Opções do `ecosim-studio` (as mesmas do `run_studio.py`):

| opção | padrão | descrição |
|---|---|---|
| `--port` | 8765 | porta HTTP |
| `--host` | 127.0.0.1 | só aceita conexões locais; a API grava arquivos e executa código do modelo |
| `--workspace` | `./workspace` | onde ficam os projetos copiados e as execuções |
| `--version` | | mostra a versão |
| `--import DIR` / `--link DIR` | | importa um projeto (cópia ou no lugar) |
| `--name` | nome da pasta | nome do projeto importado |
| `--open` | | abre o navegador |

## Estrutura

```
ecosim_studio/
├── pyproject.toml         metadados do pacote (PyPI: ecosim-studio)
├── run_studio.py          executa a partir do código-fonte, sem instalar
├── ecosim_studio/
│   ├── cli.py             comandos ecosimstudio e ecosim-studio / python -m ecosim_studio
│   ├── server.py          servidor HTTP (http.server) + rotas da API JSON
│   ├── projects.py        projetos, leitura/gravação de model.json e scenarios.json,
│   │                      teste de distribuições (var_dist)
│   ├── codegen.py         geração dos esqueletos agents/ e spaces/
│   ├── codegen_templates.json  texto dos esqueletos (linhas de código, comentários, mensagens)
│   ├── migrate.py         conversão de projetos escritos para o EcoSimpy
│   ├── runner.py          executa uma simulação num subprocesso
│   ├── results.py         execuções (início, estado, cancelamento) e dados do dashboard
│   └── static/            index.html, app.css, app.js, charts.js (SVG, sem dependências)
├── tests/                 python -m unittest discover -s tests -v
└── workspace/             criado na primeira execução
    ├── projects/<nome>/   projetos copiados ou criados aqui
    ├── projects.json      projetos registrados no lugar (--link)
    └── executions/<projeto>/<AAAAMMDD_HHMMSS_micros>/
        ├── status.json, log.txt, metadata.json, config_resolved.json
        └── runs/*.parquet  um arquivo por observador
```

Um **projeto** é uma pasta de modelo ABMEcoSim com `agents/` e `spaces/`, igual a
`models/Kaldor_Schumpeter`. Os arquivos de modelo e de cenários **não precisam estar em `models/` e
`scenarios/`**. A aplicação procura arquivos `.json` em qualquer subpasta do projeto, até 5 níveis,
e os classifica pelo conteúdo:

- **modelo**: tem `agents` e `schedule` ou `spaces`;
- **cenários**: tem `scenarios`.

Isso vale também em `models/` e `scenarios/`: um arquivo de cenários salvo em `models/` aparece entre
os cenários, e um JSON que não é nenhum dos dois (por exemplo `parameters.json`) não aparece. Um JSON
dessas duas pastas que não pode ser lido continua listado pela pasta, para que possa ser aberto e
corrigido. Os arquivos da pasta padrão de cada tipo vêm primeiro. A busca
ignora `runs/`, `results/`, `analisys/`, `skeleton/`, `.studio_backups/`, ambientes virtuais e
pastas ocultas. Uma pasta sem `models/` e `scenarios/` também é aceita como projeto, desde que tenha
pelo menos um arquivo de modelo e um de cenários.

Cada arquivo é identificado pelo caminho relativo ao projeto, por exemplo
`experimentos/v2/model.json`. É esse caminho que aparece nos seletores e que se digita em
*Save as* e *New file*; as subpastas que faltarem são criadas. Um nome sem pasta
(`model.json`) continua indicando `models/` ou `scenarios/`. Ao executar, o `config_resolved.json`
aponta `paths.models` e `paths.scenarios` para a pasta de cada arquivo escolhido.

Cada **execução** roda em um processo separado. Isso garante que os pacotes `agents` e `spaces`
sejam importados de novo a cada vez e que o servidor siga respondendo durante a simulação. Como no
notebook, a execução:

- grava um `config_resolved.json` que aponta `runs/`, `results/` e `analisys/` para a pasta da
  execução, sem tocar no projeto, e `models`/`scenarios` para as pastas dos arquivos escolhidos;
- passa a semente escolhida à simulação, que fixa as do numpy, do `random` e de `sim.random` em cada
  replicação (também quando o `model.json` tem uma semente), e define `sim.shock_seed`;
- registra em `metadata.json` os observadores e seus parquets.

## Notas

- **Distribuições (`var_dist`)**: numa variável estocástica, escolha uma distribuição na lista:
  normal, uniforme, exponencial, log-normal, beta, gama, triangular (contínuas) ou Bernoulli,
  binomial, Poisson, inteiros uniformes, multinomial, choice (discretas). Cada parâmetro tem seu
  próprio campo (listas como `[0.2, 0.3, 0.5]`; campo vazio usa o valor padrão), e a variável é
  gravada no formato do `probDistributions` do ABMEcoSim, que sorteia o valor sem avaliar
  código: `"var_dist": {"distribution": "gamma", "parameters": {"shape": 2.0, "scale": 1.0}}`.
  Os parâmetros têm os nomes das funções `np.random` do numpy; passar o mouse sobre um campo
  mostra o seu significado. *Custom expression (np)* mantém qualquer outra expressão como texto
  (formato antigo, ainda avaliado pelo ABMEcoSim). Quando um arquivo de cenários ainda tem textos
  `np.random.<distribuição>(...)`, *Convert to new format* os reescreve como descrições. Uma
  conversão só é mantida se sortear os mesmos valores com as mesmas sementes. A multinomial devolve
  um vetor, não um número. O botão *Test* sorteia 2000 valores, como o ABMEcoSim faz, e mostra
  média, desvio, faixa e a parcela de negativos. O teste serve para pegar, por exemplo, uma normal
  com `loc=1.55, scale=1.0` que gera γ negativo.
- **Esqueleto**: por padrão vai para `skeleton/` dentro do projeto e não substitui o código do
  modelo. Gravado em `agents/`/`spaces/`, mantém os arquivos que já existem, a menos que você
  marque *Overwrite*; nesse caso faz uma cópia em `.studio_backups/` antes.
- **Texto dos esqueletos**: todas as linhas, comentários e mensagens do código gerado estão em
  `ecosim_studio/codegen_templates.json`, com campos `${nome}` preenchidos pelo `codegen.py`; as
  entradas `_about` e `_fields` explicam o formato e os nomes que cada linha pode usar. Editar um
  texto ali não exige mudar o `codegen.py` e vale na próxima geração. Um modelo que geraria Python
  inválido é recusado com o arquivo e a linha, então código quebrado nunca é gravado.
- **Dashboard**: séries de agentes são agregadas por cenário, réplica e período antes da média
  entre réplicas, como no notebook. A tabela de cada gráfico mostra os mesmos valores sem
  precisar passar o mouse.

## Publicar uma nova versão no PyPI

1. Atualize `__version__` em `ecosim_studio/__init__.py`.
2. Faça commit e push, e crie uma *release* no GitHub com a tag `vX.Y.Z`.
3. O workflow `.github/workflows/publish.yml` gera o sdist e o wheel e publica no PyPI.

Para testar localmente: `python -m build && python -m twine check dist/*`.

## Licença

O EcoSimStudio é distribuído sob a GPL-3.0-only, como o ABMEcoSim. Veja [LICENSE](LICENSE).

O que isso significa para os seus modelos:

- O código gerado importa o ABMEcoSim. Se você **distribuir** um modelo (publicar ou entregar a
  outra pessoa), distribua também o código-fonte sob a GPL-3.0.
- Usar um modelo você mesmo, ou dentro da sua instituição, não cria obrigação de publicá-lo.
- Resultados de simulação, tabelas e figuras não são afetados: são seus, nos termos que quiser.

Isto é um resumo, não aconselhamento jurídico; vale o texto da licença.
