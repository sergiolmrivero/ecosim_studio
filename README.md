# EcoSimStudio

[![PyPI](https://img.shields.io/pypi/v/ecosim-studio)](https://pypi.org/project/ecosim-studio/)
[![Python](https://img.shields.io/pypi/pyversions/ecosim-studio)](https://pypi.org/project/ecosim-studio/)
[![Tests](https://github.com/sergiolmrivero/ecosim_studio/actions/workflows/tests.yml/badge.svg)](https://github.com/sergiolmrivero/ecosim_studio/actions/workflows/tests.yml)
[![License: GPL-3.0](https://img.shields.io/pypi/l/ecosim-studio)](https://github.com/sergiolmrivero/ecosim_studio/blob/main/LICENSE)

*English | [Português](https://github.com/sergiolmrivero/ecosim_studio/blob/main/README.pt-BR.md)*

A local web application for [ABMEcoSim](https://pypi.org/project/ABMEcoSim/) models. With it you can:

1. **Model and Scenarios**: write `model.json` and `scenarios.json` in forms, and read and
   update them. Both formats are accepted: the old one (lists) and the new one (dictionaries).
   Files are always saved in the new format, with a backup in `.studio_backups/`.
2. **Code**: generate a skeleton of `agents/` and `spaces/` from the model and the scenarios: one
   `DiscreteEventAgent` class per agent type and one `Space` per space type, with their variables
   and parameters listed. The skeleton runs as generated.
3. **Run and Dashboard**: run the model, as `execute_model.py` does, and explore the results, as in
   the `Kaldor_Schumpeter_corrigido.ipynb` notebook:
   - series by period, with one line per run and the mean of the runs;
   - mean, sum or another statistic across agents;
   - space variables;
   - distribution across agents in one period (histogram, Gini, largest share);
   - aggregated or raw CSV;
   - *Compare all scenarios*: one line per scenario, and a table of the differences with a 95% interval.

   The **Notebook** tab runs the model and analyses the results in Python, with JupyterLab inside the
   application. See [below](#notebook).

4. **From a model document**: supply a macroeconomic model as LaTeX, Markdown, PDF, Word or ODT, and let Claude agents
   turn it into a specification that you approve, and then into a verified Python model. See
   [below](#from-a-model-document-to-a-model).
5. **From the code of a model**: let a Claude agent write the specification of an imported model that has no
   document. See [below](#from-the-code-of-an-imported-model-to-a-specification).

The interface is in English or Portuguese; choose the language at the top right. Names and texts of your
model stay as you wrote them.

It uses only the Python standard library, plus what ABMEcoSim already requires (numpy, pandas and
pyarrow) and `jsonschema`. There is no web framework and no build step.

## Install

```bash
pip install ecosim-studio             # also installs ABMEcoSim, numpy, pandas and pyarrow
pip install "ecosim-studio[claude]"   # optional: with the Claude agents, about 150 MB more
pip install "ecosim-studio[notebook]" # optional: with JupyterLab, for the Notebook tab
```

Requires Python 3.13 or later. To read Word and ODT documents, also install [pandoc](https://pandoc.org),
version 2.15 or later. It is a separate program that converts documents.

## Run

```bash
ecosimstudio --open              # http://127.0.0.1:8765, workspace in ./workspace
# or
python -m ecosim_studio --open
```

The product is called EcoSimStudio; its package on PyPI keeps the name `ecosim-studio`. The commands
`ecosimstudio` and `ecosim-studio` are the same.

The workspace (projects and executions) is the `workspace/` folder of the current directory; use
`--workspace` to put it elsewhere.

### From source

```bash
git clone https://github.com/sergiolmrivero/ecosim_studio.git
cd ecosim_studio
pip install -e .                 # editable mode: ecosim-studio runs this code
# or, without installing:
pip install -r requirements.txt
python run_studio.py --open      # workspace in ./workspace, next to run_studio.py
```

**Inside VS Code:** open this folder, choose the Python interpreter where ABMEcoSim is installed, and press
<kbd>F5</kbd> (*EcoSimStudio (VS Code browser)*). The Studio starts in the terminal and opens in a tab of the
editor. Put options such as `--port` in `args` of `.vscode/launch.json`. This needs the Python extension and a
recent VS Code with the integrated browser.

## Notebook

The tab **Notebook** opens JupyterLab for the project. The first time, EcoSimStudio writes
`notebooks/run_scenarios.ipynb`, which runs all scenarios, draws the results and compares the scenarios. After that the
file is yours and is not written again.

```python
from ecosim_studio.notebook import Model

model = Model()
execution = model.run()                              # all scenarios, as in the scenarios file
execution = model.run('Scenario1', runs=2, periods=50, seed=7)
execution = model.open()                             # or the newest earlier execution
execution.plot('Firm', ['price'], first_period=100)  # mean of the runs, 10th to 90th percentile
execution.series('Firm', ['price'], stat='sum')      # pandas: one row per scenario, run and period
execution.data('Firm', ['price'])                    # pandas: one row per agent, run and period
```

- A run in a notebook is an execution like any other: the tabs Execution and Dashboard show it, and a model made from
  a specification needs the same checks and permissions. Interrupting the cell stops the run.
- JupyterLab is optional. If it is missing, the tab shows the command that installs it.
- It starts when the tab is opened and ends with EcoSimStudio, or with **Stop Jupyter**. Save the notebook before.
- A notebook can run any program. JupyterLab therefore listens on your computer only and has its own secret key, and the tab
  is not offered when EcoSimStudio is started with `--host` for other computers.

## From a model document to a model

Choose **Start from a model document**, find your `.tex`, `.md`, `.docx`, `.odt` or PDF file, or a ZIP archive with included files, with
**Browse…** (or drop it on the dialog), and follow the nine steps, which are shown on the tabs *Document*, *Specification* and *Verification*:

| Step | What happens | What you do |
|---|---|---|
| Read the document | A Claude agent lists every equation, table and definition with its line or page | Agree that the document is sent to Claude, and set a budget |
| Write the specification | Economic agents, variables, equations, markets, payments, order of events | |
| Check the economics | Contradictions, missing definitions, signs and timing become questions | Answer them |
| Approve | | Compare the items with your document, confirm and approve them |
| Generate the configuration | The program writes `model.json`, `scenarios.json` and `config.json` | |
| Generate the code | The program writes the structure and the accounting, Claude the equations and the behavior | |
| Calibrate | Missing values are requested with a source for each | Allow the request |
| Verify | Equations against hand calculations, accounts in every period, same seed and same result | Allow the first run |
| Run and analyse | All scenarios, with a report | Read it |

No code is written before you approve the specification, and a later change of an equation withdraws the
approval of that equation. The accounts of the model must close in every period of every run.

- **Key and cost.** The Claude agents need an API key of Anthropic. EcoSimStudio asks for it when a
  step needs it; the button **Claude access** changes or removes it. The key is kept in memory until the
  application stops, and is never saved. To avoid typing it each time, set the environment variable
  `ANTHROPIC_API_KEY` (or the credentials of a cloud provider) yourself. The use is billed to that account. Work stops when the
  estimated cost reaches your budget; what is finished is kept.
- **What leaves your computer.** The document and the files of this project are sent to Anthropic. Do not
  use this function for a document that you may not share. Everything else works without Claude.
- **With a Claude plan (Pro, Max) instead of a key.** Choose *With my Claude plan* under **Claude access**. The Claude
  steps are then done in [Claude Code](https://code.claude.com/docs) with your own login, and count towards the limits of
  your plan. The dialog prepares the project (like `ecosimstudio claude-setup <project>`) and shows what to type. The
  same program checks the work, and the results appear in EcoSimStudio.
- **Correcting.** The tab *Document* shows each item next to the page or the lines it comes from. Correct an
  equation there or on the tab *Specification*: LaTeX text, calculation and examples calculated by hand are
  checked while you type.
- **Removing files.** *Remove files…* on the tab *Document* leaves out one or more files of the document. They stay on
  your disk in `docs/source/`, and *Put back* uses them again. The document is read again only if a removed file
  had been read.
- **Changing your mind.** After a change, only the functions that depend on it are written again. A function
  that you have edited yourself is never replaced without your decision: the tab *Code* shows the version
  written before, yours and the new one. The tab also shows each equation next to its function and tests.
- **Values.** Numbers of agents, values, distributions, runs and periods can be changed on the tabs Model and
  Scenarios; they are saved in the specification too. The structure is changed in the specification.
- **Interruptions.** After a cancelled job, a lost connection or a used-up budget, *Continue* goes on with
  what is missing. The panel at the bottom shows progress and estimated cost on every tab.
- **PDF.** The Claude agent reads equations from images of the pages, also of scanned ones. The program
  checks that no page and no numbered equation was passed over, but not whether each sign was read
  correctly: compare the items with the page beside them. LaTeX is safer. If you add
  both, LaTeX is used, and you are asked about each difference.
- **Markdown.** Write the equations in LaTeX: `$$ ... $$`, `\[ ... \]`, environments such as `align`, or a block of
  code marked `math`. Other code and comments are not read as equations. Put the whole model into one `.md` file;
  nothing else has to be installed.
- **Word and ODT.** The program converts the document to LaTeX on your computer and counts its formulas before
  and after. If some were lost, for example those of the old equation editor, which are only pictures, it says
  so before Claude reads anything. An old `.doc` file must first be saved as `.docx`.
- **Markets.** Buyers meet sellers at random, take the best of some observed prices, or stay with their last
  seller and change with a probability that depends on the difference of the prices.
- **Calibration.** Values are assigned with a source, or solved: the program calculates the steady state from
  the equations that you have approved, with constant prices or steady inflation. You see the result, next to
  the numbers of your document, and accept it before the model uses it.
- **Parameter sweeps.** On the tab *Execution* you choose which parameters vary, over which values, and which
  results are measured. You see the number of runs and the time before you start. The results are a chart
  and a table by value, and a CSV file with one row per run. If the program has solved the steady state of the
  model, it solves it again for each value.
- **Credit and bankruptcy.** Loans are contracts with a rate and a duration; firms and banks can fail, by the
  rules that your model describes. Every loss is entered in the accounts of those who bear it.
- **Stylized facts.** On the tab *Verification* a run of at least 100 periods (after the first ones) can be compared
  with the business cycle of real economies: volatility, persistence, movement with output, sizes of firms.
- **Generated code runs on your computer** in a separate process with limits of time and memory. This
  protects against mistakes, not against an attacker. For a document from an unknown source use a virtual
  machine.

The same steps on the command line, with a folder that contains the document in `docs/source/`:

```bash
ecosimstudio status path/to/project                     # state, questions, permissions needed
ecosimstudio allow path/to/project consent --name "Your name"   # agree to send the document
ecosimstudio stage path/to/project intake --claude      # one step
ecosimstudio decide path/to/project <question> <option> --name "Your name"
ecosimstudio conflicts path/to/project                  # functions that you and the specification changed
ecosimstudio resolve path/to/project "agents/firm.py: Firm.plans" keep --name "Your name"   # or: new
ecosimstudio check code path/to/project                 # also: document, spec, config, tests, accounting
ecosimstudio run path/to/project --runs 20 --periods 100
```

### From the code of an imported model to a specification

A model that you have imported, and that was not made from a document, can get a specification too. On the tab
*Code* choose **Write a specification from this code…**. EcoSimStudio makes a new project (`<name>_spec`) with a copy
of the Python files and of the chosen model and scenarios files. **The imported project is not changed.** In the new
project the nine steps are the same, with the code in the place of the document:

- Each item of the specification names the file and line that it comes from, and the tab *Document* shows them.
- The program lists all functions, agent types, numbers of agents and parameters itself. It does not accept a reading
  that leaves out a function, or a parameter with another value, without a question to you (IN-11, IN-12).
- It checks that nothing was passed over, but not whether each rule was understood correctly: compare the items with
  the code beside them.
- The specification has a fixed format, for example three rules of matching. Where your code does something else, you
  are asked. A model with many rules of its own gives many questions.
- You can stop at the specification. If you go on, the code that is generated is new and belongs to the new project.
- Tests, results and the README of the model are not copied. Code and files are sent to Anthropic only after you agree.

On the command line: `ecosimstudio from-code path/to/model path/to/new_project`, then the steps above.

### Projects written for EcoSimpy

Since version 0.1.0 the application uses ABMEcoSim, the new name of EcoSimpy; the functions are the
same. A project that imports EcoSimpy can be opened and edited, but it has to be converted before it
runs. When you open one, the application shows the lines that change and asks before converting. The
same can be done on the command line:

```bash
ecosimstudio migrate path/to/project           # shows the differences and asks
ecosimstudio migrate path/to/project --texts   # also changes comments, texts and notebooks
```

- The original files are copied to `.studio_backups/<date>_migration/files/` first. If the converted
  code cannot be imported, the application offers to restore them.
- An import built from a text (`importlib.import_module("EcoSimpy")`) or a package that needs EcoSimpy
  is not converted: its file and line are shown, and you change it by hand.
- **Seeds**: the seed chosen for an execution now has precedence over a `seed` in `model.json`, and the
  framework derives from it a separate seed for each scenario and run. The same seed therefore gives
  other random draws than in version 0.0.5; within this version, results are reproducible.

### Existing models

To bring in an existing model:

```bash
# copy the project to the workspace (the original is not changed)
ecosim-studio --import ../../models/Kaldor_Schumpeter

# or edit the original folder in place (backups in .studio_backups/)
ecosim-studio --link ../../models/Kaldor_Schumpeter
```

The same options are available from the **New project** and **Import** buttons of the interface.
The file lists are read again when you open the **Execution** tab, with the **Refresh files**
button there and with **Reload** on the Model and Scenarios tabs, so files added to the project
folders outside the Studio show up without reopening the project.
A copy brings the model and its data files (CSV, parquet, ...), but not the contents of `runs/`,
`results/` and `analisys/`, nor caches, `.git`, virtual environments and `.studio_backups/`; its
`config.json` is updated to point to the copy.

The **Export** button copies the current project to a folder you choose with **Browse…**, for
example to share it or to keep it outside the workspace. The copy leaves out caches, `.git`, virtual
environments and `.studio_backups/`; the contents of `runs/`, `results/` and `analisys/` are copied
only if you ask. `config.json` is updated to point to the new folder, so the copy can be imported
again with **Import**.

The **Delete** button removes the current project, after you type its name to confirm. For a project
of the workspace (created or copied), its folder is deleted. For a project edited in place
(`--link`), it is only removed from the list: its folder is not touched. Its executions are deleted
too unless you uncheck that option. A project with a running execution cannot be deleted.

`ecosim-studio` options (the same as `run_studio.py`):

| option | default | description |
|---|---|---|
| `--port` | 8765 | HTTP port |
| `--host` | 127.0.0.1 | accepts local connections only; the API writes files and runs model code |
| `--workspace` | `./workspace` | where copied projects and executions are stored |
| `--version` | | shows the version |
| `--import DIR` / `--link DIR` | | imports a project (copy or in place) |
| `--name` | folder name | name of the imported project |
| `--open` | | opens the browser |

### A complete example: the benchmark model

The model of Caiani et al. (2016), with 8000 households, 120 firms, 10 banks, a government and a central bank, can be
built as a project, from its LaTeX document to finished runs. This takes about 15 minutes and needs a copy of this
repository; the package on PyPI does not contain `tests/`:

```bash
python tests/benchmark.py workspace/projects/BenchmarkModel
```

Its document, specification and code were written by hand, not by Claude agents.

## Layout

```
ecosim_studio/
├── pyproject.toml         package metadata (PyPI: ecosim-studio)
├── run_studio.py          runs from the source folder, without installing
├── ecosim_studio/
│   ├── cli.py             ecosimstudio and ecosim-studio commands / python -m ecosim_studio
│   ├── server.py          HTTP server (http.server) + JSON API routes
│   ├── projects.py        projects, reading/writing model.json and scenarios.json,
│   │                      distribution test (var_dist)
│   ├── codegen.py         generation of the agents/ and spaces/ skeletons
│   ├── codegen_templates.json  text of the skeletons (code lines, comments, messages)
│   ├── migrate.py         conversion of projects written for EcoSimpy
│   ├── documents.py, markdown.py, pdf.py, word.py  model documents: files, equations, page images, conversion
│   ├── code_source.py     the code of an imported model in the place of a document
│   ├── calibration/       values, steady state and parameter sweeps
│   ├── workflow.py        the nine stages from a document to a model
│   ├── revision.py, corrections.py, values.py  changes: edited functions, equations, values
│   ├── runner.py          runs one simulation in a subprocess
│   ├── results.py         executions (start, status, cancel) and dashboard data
│   ├── lab.py             JupyterLab of the Notebook tab
│   ├── notebook.py        runs a model and reads its results in a notebook
│   ├── notebook_template.json  cells of the notebook of a new project
│   └── static/            pages in plain JavaScript; i18n/ holds the translations;
│                          vendor/katex draws the equations (MIT license)
├── tests/                 python -m unittest discover -s tests -v
└── workspace/             created on first run
    ├── projects/<name>/   projects copied or created here
    ├── projects.json      projects registered in place (--link)
    └── executions/<project>/<YYYYMMDD_HHMMSS_micros>/
        ├── status.json, log.txt, metadata.json, config_resolved.json
        └── runs/*.parquet  one file per observer
```

A **project** is an ABMEcoSim model folder with `agents/` and `spaces/`, like
`models/Kaldor_Schumpeter`. Model and scenario files **do not have to be in `models/` and
`scenarios/`**. The application looks for `.json` files in any subfolder of the project, up to 5
levels deep, and classifies them by content:

- **model**: has `agents` and either `schedule` or `spaces`;
- **scenarios**: has `scenarios`.

This also holds in `models/` and `scenarios/`: a scenarios file saved in `models/` is listed with
the scenarios, and a JSON that is neither (e.g. `parameters.json`) is not listed. A JSON in those
two folders that cannot be parsed is still listed by its folder, so it can be opened and fixed.
Files of each kind's default folder come first. The search skips `runs/`,
`results/`, `analisys/`, `skeleton/`, `.studio_backups/`, virtual environments and hidden folders. A
folder without `models/` and `scenarios/` is also accepted as a project, as long as it has at least
one model file and one scenarios file.

Each file is identified by its path relative to the project, for example
`experiments/v2/model.json`. That path is what the selectors show and what you type in *Save as*
and *New file*; missing subfolders are created. A name without a folder (`model.json`) still means
`models/` or `scenarios/`. When a model runs, `config_resolved.json` points `paths.models` and
`paths.scenarios` to the folder of each chosen file.

Each **execution** runs in a separate process. This makes sure the `agents` and `spaces` packages
are imported anew each time, and that the server keeps responding during the simulation. As in the
notebook, an execution:

- writes a `config_resolved.json` that points `runs/`, `results/` and `analisys/` to the execution
  folder, leaving the project untouched, and `models`/`scenarios` to the folders of the chosen
  files;
- passes the chosen seed to the simulation, which seeds numpy, `random` and `sim.random` for each run
  (also when `model.json` has a seed), and sets `sim.shock_seed`;
- records the observers and their parquet files in `metadata.json`.

## Notes

- **Distributions (`var_dist`)**: for a stochastic variable, pick a distribution from the list:
  normal, uniform, exponential, log-normal, beta, gamma, triangular (continuous) or Bernoulli,
  binomial, Poisson, uniform integers, multinomial, choice (discrete). Each parameter gets its own
  field (lists as `[0.2, 0.3, 0.5]`; leave a field empty to use the default), and the variable is
  saved in the format of ABMEcoSim's `probDistributions`, which draws the value without
  evaluating code:
  `"var_dist": {"distribution": "gamma", "parameters": {"shape": 2.0, "scale": 1.0}}`.
  The parameters have the names of numpy's `np.random` functions; hovering a field shows what it
  means. *Custom expression (np)* keeps any other expression as a string (old format, still
  evaluated by ABMEcoSim). When a scenarios file still has `np.random.<distribution>(...)` strings,
  *Convert to new format* rewrites them as descriptions. A conversion is kept only if it draws the
  same values with the same seeds. Multinomial returns a vector, not a single number. The *Test*
  button draws 2000 values, as ABMEcoSim does, and shows the mean, standard deviation, range and
  share of negative values. It catches, for example, a normal with `loc=1.55, scale=1.0` that
  yields a negative γ.
- **Skeleton**: by default it goes to `skeleton/` inside the project and does not replace the model
  code. When written to `agents/`/`spaces/`, existing files are kept unless you check *Overwrite*;
  in that case they are backed up to `.studio_backups/` first.
- **Text of the skeletons**: every line, comment and message of the generated code is in
  `ecosim_studio/codegen_templates.json`, with `${name}` fields filled by `codegen.py`; its
  `_about` and `_fields` entries explain the format and the names each line can use. Editing a text
  there needs no change in `codegen.py` and takes effect on the next generation. A template that
  would produce invalid Python is refused with the file and line, so broken code is never written.
- **Dashboard**: agent series are aggregated by scenario, run and period before the mean across
  runs, as in the notebook. The table under each chart shows the same values without hovering.
- **Comparison of scenarios**: replicas with the same number draw the same random numbers in all scenarios,
  so they are compared in pairs. A difference is called clear when its 95% interval does not contain zero.
  With many variables, about one in twenty looks clear by chance.
- **Another language**: copy `ecosim_studio/static/i18n/pt-BR.js`, translate the texts and add the language to
  `NAMES` in `i18n.js`. `tests/test_language.py` lists what is missing.

## Publishing a new version to PyPI

1. Update `__version__` in `ecosim_studio/__init__.py`.
2. Commit and push, then create a GitHub release with the tag `vX.Y.Z`.
3. The `.github/workflows/publish.yml` workflow builds the sdist and the wheel and publishes them
   to PyPI.

To check locally: `python -m build && python -m twine check dist/*`.

## License

EcoSimStudio is distributed under GPL-3.0-only, like ABMEcoSim. See
[LICENSE](https://github.com/sergiolmrivero/ecosim_studio/blob/main/LICENSE).

What this means for your models:

- The generated code imports ABMEcoSim. If you **distribute** a model (publish it, or give it to
  someone else), distribute its source code under the GPL-3.0 too.
- Using a model yourself, or inside your institution, creates no duty to publish it.
- Simulation results, tables and figures are not affected: they are yours, under any terms.

This is a summary, not legal advice; the text of the license is what counts.
