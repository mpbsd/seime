# SEIME

A terminal application (built with [Textual](https://textual.textualize.io/))
that reads two kinds of PDF and keeps their data in SQLite:

1. **Employees** — the SIGRH report *Demonstrativo de Pessoal Lotado*.
2. **Meeting attendance** — SEI *Lista de Presença* documents (both
   *com direito a voz e voto* and *com direito apenas a voz*), made of
   electronic-signature blocks.

It shows who attended each meeting, who was absent, lets you justify absences
with codes, and exports everything to CSV or ODS. Records are edited in your
own editor (`$VISUAL`, `$EDITOR`, or vim).

## Install

```sh
pipx install seime        # or: pip install seime
```

Requires Python ≥ 3.10.

## Use

```sh
seime                     # open the TUI
seime --db ~/ime.db       # use another database
```

### Environment variables

| Variable           | Default                         |                                                                                                                                                                 |
| ---                | ---                             | ---                                                                                                                                                             |
| `SEIME_DB`         | `~/.local/share/seime/seime.db` | database file (`--db` overrides it; without either, `$XDG_DATA_HOME/seime/seime.db` is used, which is the default path when `XDG_DATA_HOME` is unset)           |
| `SEIME_THEME`      | `textual-dark`                  | colour scheme (`--theme` overrides it); `seime --list-themes` lists them: `nord`, `gruvbox`, `dracula`, `tokyo-night`, `solarized-light`, `catppuccin-mocha`, … |
| `VISUAL`, `EDITOR` | `vim`                           | editor used to edit records                                                                                                                                     |

```sh
export SEIME_DB=~/ufg/ime.db
export SEIME_THEME=gruvbox
```

`Ctrl+P` → *Change theme* tries schemes live (for that session only).

### Keys

Navigation follows vim everywhere: no command uses `h` `j` `k` `l`.

| Navigation                                    |                                                                                  |
| ---                                           | ---                                                                              |
| `j` `k`                                       | down / up (tables and the meeting tree)                                          |
| `h` `l`                                       | left / right in the attendance grid; in the tree `h` closes a year, `l` opens it |
| `l` in the tree, `h` on the first grid column | move between the tree and the grid (like `Ctrl+W h/l`)                           |
| `g` `G`                                       | first / last row                                                                 |
| `Ctrl+D` `Ctrl+U` · `Ctrl+F` `Ctrl+B`         | half page / page down and up                                                     |
| `0` `$`                                       | first / last column                                                              |
| `/` · `Esc`                                   | search · clear the search and go back to the table                               |

| Everywhere  |                                                                                                                                             |
| ---         | ---                                                                                                                                         |
| `1` `2` `3` | Employees · Attendance · Justification codes                                                                                                |
| `i`         | Import employees PDF (staff report)                                                                                                         |
| `a`         | Import attendance PDFs (listas de presença) — both take a file, a directory or a glob; Tab completes paths; the dialog can also auto-detect |
| `x`         | Export (`.ods` or `.csv`, chosen by the file extension)                                                                                     |
| `q`         | Quit · `Ctrl+P` opens the command palette                                                                                                   |

| Employees     |                                                                                                        |
| ---           | ---                                                                                                    |
| `Enter` / `e` | Edit in `$EDITOR`                                                                                      |
| `o`           | New employee                                                                                           |
| `D`           | Delete (asks for confirmation)                                                                         |
| `m`           | Toggle *member* (whether the person is expected at meetings; temporary contracts start as non-members) |
| `t`           | Show everyone (also inactive employees and external signers)                                           |
| `L`           | Link an external signer to an employee (merges their records)                                          |

| Attendance       |                                                                                          |
| ---              | ---                                                                                      |
| tree on the left | years → meetings; a year shows the attendance grid, a meeting its roster                 |
| `c`              | Justify ("change") the absence under the cursor (opens `$EDITOR`; empty code removes it) |
| `e`              | Edit meeting data (number, type, date, process…)                                         |
| `D`              | Delete meeting (asks for confirmation)                                                   |
| `f`              | Show only absences/justifications                                                        |

Grid symbols: **P** voz e voto · **V** apenas voz · **F** falta (absence) ·
**CODE** justified · **·** not expected (not a member, or not yet admitted /
already gone at that date).

| Codes         |                                                                         |
| ---           | ---                                                                     |
| `e` / `Enter` | Edit the whole code list in `$EDITOR` (`OLD>NEW` renames a code in use) |

Default codes: `FER` férias, `LIC` licença, `AFA` afastamento, `SER` em
serviço/representação, `AUL` aula no horário, `BAN` banca/evento, `OUT` outro.
Change them to whatever the council adopts.

### Command line

```sh
seime import ~/Downloads/*.pdf          # kind detected automatically
seime import relatorio.pdf --kind employees
seime export ~/frequencia.ods           # everything, one sheet per table
seime export ~/2026.csv --what attendance --year 2026
seime export ~/registros.csv --what records
```

## How the data is matched

* **Employees** are keyed by *matrícula*. Re-importing a newer report updates
  them; employees of the same unit missing from the new report are marked
  inactive (from the report date on), never deleted, so their history stays.
  Only the *Servidores Lotados* table is read; rows split by a page break are
  joined.
* **Meetings** are identified by council + number + year
  (`sessão ordinária nº 409/2026 do Conselho Diretor…`). Both lists of a
  meeting (voz e voto, apenas voz) go to the same meeting; the meeting date is
  the date of the earliest signature. If the two lists disagree on
  ordinária/extraordinária, the voz-e-voto list wins and a warning is shown.
* **Signatures** are matched to employees by name, ignoring accents and case.
  Signers not found in the staff report (students, people from other units)
  become *external* people; they appear when present but are never counted as
  absent. If one later shows up in a staff report under the same name, it is
  merged automatically; otherwise use `l` to link it by hand.
* A person is **expected** at a meeting if they are a member, were admitted
  on or before the meeting date and had not left. Everyone expected who did not
  sign is absent (`F`) unless justified.
* Re-importing the same SEI document replaces what it contributed.

## Development

```sh
pip install -e '.[dev]'
pytest                                  # unit + headless TUI tests
SEIME_SAMPLES=~/pdfs pytest             # also run against real PDFs
python -m build && twine check dist/*   # build locally
```

### Releases

The version comes from git tags (`hatch-vcs`). The GitHub workflow in
`.github/workflows/publish.yml` runs the tests on every push and pull request
and, on every push to `main`, uploads to PyPI:

* `git tag v0.2.0 && git push --tags` publishes **0.2.0**, a normal release;
* each commit after the tag publishes **0.2.1.devN**, a pre-release that
  `pip install seime` skips unless `--pre` is given.

One-time setup: create the project's *trusted publisher* on PyPI
(owner/repo, workflow `publish.yml`, environment `pypi`) and an environment
named `pypi` in the GitHub repository settings. No API token is needed.

Real PDFs contain personal data: keep them out of the repository
(`tests/data/` is excluded from the sdist).

## License

MIT
