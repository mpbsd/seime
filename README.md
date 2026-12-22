# SEIME

A terminal application (built with [Textual][]) that reads two kinds of PDF and
keeps their data in SQLite:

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

| Variable       | Default                               |                                                                                                                                                                                   |
| ---            | ---                                   | ---                                                                                                                                                                               |
| `SEIME_DB`     | `~/.local/share/seime/seime.db`       | database file (`--db` overrides it; without either, `$XDG_DATA_HOME/seime/seime.db`)                                                                                              |
| `SEIME_EDITOR` | `$VISUAL`, else `$EDITOR`, else `vim` | editor used to edit records and settings                                                                                                                                          |
| `SEIME_EXPORT` | your Downloads folder                 | where `.ods`/`.csv` exports go when you give only a file name (the Downloads folder comes from `xdg-user-dirs`, so a localized `~/Transferências` works; otherwise `~/Downloads`) |
| `SEIME_THEME`  | `textual-dark`                        | colour scheme (`--theme` overrides it); `seime --list-themes` lists them                                                                                                          |

```sh
export SEIME_DB=~/ufg/ime.db
export SEIME_EDITOR="nvim"
export SEIME_EXPORT=~/ufg/relatorios
export SEIME_THEME=gruvbox
```

`Ctrl+P` → *Change theme* tries schemes live (for that session only).

### Keys

The screen is kept minimal, the bottom bar shows only:

* `1` Employees,
* `2` Attendance,
* `3` Codes,
* `?` Keys, and
* `q` Quit.

**`?`** opens (and closes) the panel with every key available where you are and,
on the Attendance screen, the legend of symbols and the current rules.

Dialogs have no buttons — `Enter` confirms, `Esc` cancels, `y`/`n` answer.
Navigation follows vim everywhere: no command uses `h` `j` `k` `l`.

| Navigation                                    |                                                                                                                                                     |
| ---                                           | ---                                                                                                                                                 |
| `j` `k`                                       | down / up (tables and the meeting tree)                                                                                                             |
| `h` `l`                                       | left / right in the attendance grid; in the tree `h` closes a year, `l` opens it                                                                    |
| `l` in the tree, `h` on the first grid column | move between the tree and the grid (like `Ctrl+W h/l`)                                                                                              |
| `g` `G`                                       | first / last row                                                                                                                                    |
| `Ctrl+D` `Ctrl+U` · `Ctrl+F` `Ctrl+B`         | half page / page down and up                                                                                                                        |
| `0` `$`                                       | first / last column                                                                                                                                 |
| `/` · `Esc`                                   | filter the rows (see *Filtering* below) · clear the filter and go back to the table                                                                 |
| `z` · `Esc`                                   | maximize the focused pane (table, grid or tree) · restore it; with the attendance grid maximized, `h`/`l` hand the full screen to the tree and back |

| Everywhere  |                                                                                                                                             |
| ---         | ---                                                                                                                                         |
| `1` `2` `3` | Employees · Attendance · Justification codes                                                                                                |
| `i`         | Import employees PDF (staff report)                                                                                                         |
| `a`         | Import attendance PDFs (listas de presença) — both take a file, a directory or a glob; Tab completes paths; the dialog can also auto-detect |
| `x`         | Export (`.ods` or `.csv`, chosen by the file extension; a bare file name goes to `$SEIME_EXPORT`)                                           |
| `s`         | Settings in `$EDITOR` (grace period for signatures, quorum rule)                                                                            |
| `?`         | Show / hide the key panel (same as `Ctrl+P` → *Keys*)                                                                                       |
| `q`         | Quit · `Ctrl+P` opens the command palette                                                                                                   |

| Employees     |                                                                                                        |
| ---           | ---                                                                                                    |
| `Enter` / `e` | Edit in your editor (`$SEIME_EDITOR`)                                                                  |
| `o`           | New employee                                                                                           |
| `D`           | Delete (asks for confirmation)                                                                         |
| `m`           | Toggle *member* (whether the person is expected at meetings; temporary contracts start as non-members) |
| `t`           | Show everyone (also inactive employees and external signers)                                           |
| `L`           | Link an external signer to an employee (merges their records)                                          |

| Attendance       |                                                                                                                                                                                                                  |
| ---              | ---                                                                                                                                                                                                              |
| tree on the left | years → meetings; a year shows the attendance grid, a meeting its roster                                                                                                                                         |
| `c`              | On an absence: justify it ("change"; opens `$EDITOR`, empty code removes it). On a late signature (**TAR**): review it — keep `TAR`, accept as present (`P`), count as absent (`F`) or give a justification code |
| `e`              | Edit meeting data (number, type, date, process…)                                                                                                                                                                 |
| `D`              | Delete meeting (asks for confirmation)                                                                                                                                                                           |
| `f`              | Show only absences/justifications                                                                                                                                                                                |

Grid cells: **09:25** signed at that time (voz e voto) · **v09:25** apenas voz ·
**TAR** late signature, not yet reviewed · **10/12✓** late signature accepted as
present · **F** falta (absence) · **CODE** justified ·
**·** not expected (not a member, or not yet admitted / already gone at that
date). The tree groups meetings by year and body (Conselho Diretor, …).

| Codes         |                                                                         |
| ---           | ---                                                                     |
| `e` / `Enter` | Edit the whole code list in `$EDITOR` (`OLD>NEW` renames a code in use) |

Default codes:

* `TAR` assinatura tardia (set automatically, see below),
* `FER` férias,
* `LIC` licença,
* `AFA` afastamento,
* `SER` em serviço/representação,
* `AUL` aula no horário,
* `BAN` banca/evento,
* `OUT` outro.

Change them to whatever the council adopts.

### Filtering

`/` filters the rows of the screen you are on, as you type:

* **Employees** — name, matrícula, cargo, categoria, situação;
* **Attendance** — the people in the year grid or in a meeting's roster, by
  name, matrícula or role, and by status: `tar` (late signatures), `falta`,
  `presente`, `voz`, or a justification code such as `fer`;
* **Codes** — code or description.

Matching ignores accents and case, and every word must match: `ana falta`
shows only Ana's absences. `Enter` keeps the filter and returns to the table;
`Esc` clears it.

In the **year grid** the filter also takes conditions on each person's totals
for that year — `faltas`, `presenças`, `justificadas`, `tardias`, compared with
`=`, `!=`, `<`, `<=`, `>` or `>=`:

* `faltas = 0` — never absent;
* `faltas >= 9` — absent nine times or more;
* `presenças <= 3`, `justificadas > 0`, `tardias > 0`;
* `faltas < 9 tardias > 0` — conditions combine (all must hold), also with
  words: `professor faltas >= 3`.

Spaces are optional (`faltas>=3`) and accents do not matter (`presencas`). The
header shows the active conditions and how many people match. In a meeting's
roster only the words apply.

### Command line

```sh
seime import ~/Downloads/*.pdf                         # kind detected automatically
seime import relatorio.pdf --kind employees
seime export frequencia.ods                            # everything, into $SEIME_EXPORT (Downloads)
seime export ~/2026.csv --what attendance --year 2026
seime export ~/registros.csv --what records
seime export ~/assinaturas.csv --what signatures       # every signature, date and time
seime config grace 12h                                 # grace period for late signatures (default 0)
seime config quorum 2/3                                # quorum rule (default 50%+1)
seime export ~/quorum.csv --what quorum
```

## How the data is matched

* **Employees** are keyed by *matrícula*. Re-importing a newer report updates
  them; employees of the same unit missing from the new report are marked
  inactive (from the report date on), never deleted, so their history stays.
  Only the *Servidores Lotados* table is read; rows split by a page break are
  joined.
* **Signatures** are read block by block: the text is cut at each
  *"Documento assinado eletronicamente por"* and each block
  (*NAME, ROLE, em dd/mm/aaaa, às hh:mm*) is parsed on its own, after the page
  footers are removed, so one unreadable block can never take the date of the
  next. Every signature is stored with its **date and time exactly as printed**
  and the SEI number of its document (*Assinaturas* sheet in the export).
* **Meetings** are identified by the SEI **process** first: the *voz e voto* and
  *apenas voz* lists of a session share their process. A document that repeats
  an existing session number under another process (or signed more than 3 days
  apart) becomes a **separate meeting**, marked ⚠ in red with a warning — fix
  its number with `e`. The meeting date is the date written in the header, or
  else the day most signatures were made.
* **Late signatures** — signed after the meeting day plus the *grace period* —
  get the code **TAR** (*assinatura tardia*) automatically. They count in their
  own column (*Tardias*), neither as presence nor as absence, until you review
  them with `c`: keep `TAR`, accept as present (`P`), count as absent (`F`) or
  give a justification code, with an optional note. Decisions are kept when a
  PDF is imported again. `TAR` can be renamed on the codes screen (`TAR>NEW`)
  but not removed; `P`, `V` and `F` are reserved.
* The **grace period** is stored in the database and defaults to `0`: only
  signatures made on the day of the meeting are on time. `12h` accepts them
  until noon of the next day, `1d` until the end of the next day, and so on.
  Change it with `s` in the TUI or `seime config grace 12h`; the grid is
  recomputed at once (decisions you already made are kept).
* **Quorum**: a meeting needs, by default, **50% + 1** of the members expected
  at it (the people counted absent when they do not sign). Only *on-time* voz
  e voto signatures of those members count: late signatures never count, even
  after you accept them, and externals (students, other units) do not count.
  Meetings below quorum are marked ✗ in the tree and listed in the year
  header; each meeting shows *signed / members / required*. The rule is
  adjustable with `s` or `seime config quorum RULE`: `50%+1`, `60%` (rounded
  up), `2/3` (rounded up) or a fixed number such as `40`. The *Quórum* sheet of
  the export has the numbers of every meeting.
* Lists without a session number (e.g. *Reunião da Gestão do IME*) are imported
  as their own body in the tree, without counting absences (change it with `e`,
  *count_absences*).
* Names are matched to employees ignoring accents and case. **Social names**
  (*"Nome Social registrado(a) civilmente como Nome Civil"*) are shown as the
  social name; the civil name is used only to match the staff report.
  Signers not found in the staff report (students, people from other units)
  become *external* people; they appear when present but are never counted as
  absent. If one later shows up in a staff report under the same name, it is
  merged automatically; otherwise use `L` to link it by hand.
* If the two lists of a meeting disagree on ordinária/extraordinária, the voz
  e voto list wins and a warning is shown.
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

[Textual]: https://textual.textualize.io/
