# Codex Context Window

[简体中文](README.zh-CN.md) · [Download for Windows x64](https://github.com/laelist/codex-context-window/releases/latest/download/CodexContextWindow-windows-x64.exe) · [Releases and checksums](https://github.com/laelist/codex-context-window/releases)

A small, unofficial desktop companion for Codex. Change the user-wide context window, check the window a conversation actually used, and estimate how many calls or tasks your remaining quota might cover. English and Simplified Chinese are built in.

![English interface with simulated activity](docs/english.png)

*The screenshot uses synthetic data. Model availability, rates and limits can change.*

> **Upgrading from v1.0.0 on Windows?** That EXE cannot initialize HTTPS. Close it and [download the latest EXE manually](https://github.com/laelist/codex-context-window/releases/latest/download/CodexContextWindow-windows-x64.exe) once. Verify its checksum and replace the old file. The title-bar update check works from v1.0.1 onward.

## Get started

1. Have Codex installed and signed in. This app uses the local `codex app-server`. It works with Codex configuration and does not change the ChatGPT desktop app.
2. Save the portable EXE in a writable folder. Launch it without administrator privileges. If Windows reports a missing MSVC runtime, install the [Microsoft Visual C++ x64 Redistributable](https://aka.ms/vs/17/release/vc_redist.x64.exe). The EXE is unsigned. Compare its SHA-256 with the release before use.
3. Use **English** or **中文** in the title bar. The app starts in the system language where supported and remembers your choice. Switching languages rebuilds the view and resets unsaved estimates.
4. Select **Default**, **500K**, **800K** or a custom size. The setting is global for clients using the same Codex home. Default removes the `model_context_window` override from `config.toml`. Each model still has its own limits. New models appear via the local model catalog when available. Rates may need a separate update.
5. After a new request in Codex, select the conversation and click **Refresh**. An earlier record can still show the previous window. If necessary, restart Codex and check a new request. Saving the configuration and verifying an actual request are separate steps.

## Read the estimates

- **Plan** opens on the left. **Models & usage** opens on the right. Selecting a model there only changes the estimate.
- **Calls** count model requests. **Tasks** use completed turns with linked subagents. A long conversation may contain many turns. Each scenario spends the same balance, so do not add the rows.
- The app favors recent usage by model, window and reasoning effort. Below 20 matching calls in 7 days it looks back 30 days, then uses available older samples. The model table uses independent profiles and labels borrowed samples. If even the reference profile has fewer than 20 valid calls, automatic request and token estimates stay blank. Manual scenarios and completed-turn estimates have separate data requirements.
- **Large numbers show estimated capacity. The captions show sample sizes.** Hover over a value to see its range and confidence. A model may have measured call samples while its task estimate still uses turns from other models.
- After a Pro reset or tier change, the app can use a calibrated earlier cycle from the same account within the last 7 days. Tier projections use the Pro allowance ratios and only the current balance. These estimates have low confidence. Older calls on a previous Pro tier can inform same-model usage patterns independently of the balance.
- Initial calibration needs consecutive readings. For example, when weekly usage moves from 0% to 3%, the two complete middle bands need at least 40 valid calls in total. Until enough data is available, the cards can show sample counts with a dash for remaining capacity. Manual calibration is still available.
- The model comparison uses 6.3 Astra as 1×. Plan comparisons have their own baseline. Cache hits, output, reasoning, long inputs, changing account limits and incomplete history can all change the forecast. Review the range and sample sizes. Your account and actual invoice take precedence.
- The bundled [rates](scripts/rates.json) are a snapshot. You can supply model entries under `standard` in `$CODEX_HOME/context-rates.json` using the same structure. Check current terms before making cost decisions.

## Data and updates

Codex home defaults to `~/.codex` and respects `CODEX_HOME`. The widget reads local model metadata, conversation titles, session events and usage. It queries account and quota through Codex, which may contact its service. A refresh displays the available cached data or balance while verifying local history. A bounded in-memory cache retains usage counters and task boundaries for unchanged files and excludes message text. Usage summaries are cached locally in `cache/context-window` under Codex home. Preferences are stored in `CodexContextWindow` under local app data. Treat these files and screenshots of your own account as private.

**Updates** contacts the public GitHub Releases API only when clicked. It sends no conversation, configuration, account credentials or usage data to GitHub. To install a newer stable version, confirm the download. The Windows EXE checks the asset name, HTTPS destination, size, GitHub-provided SHA-256 and embedded version before replacing itself. It keeps the old version beside the EXE as `<name>.v<version>.bak`. Starting with the updater in v1.0.2, a failed launch or an exit within the first five seconds triggers a rollback attempt. Keep the new window open during this check. If a failure occurs later, close the app and rename the backup to the original EXE name. An existing backup with the same name blocks installation.

The digest checks integrity and depends on the security of the release account. There is no independent code signature. Source installations open the release page for manual updates.

## Run from source

Use Python 3.12 in a clean virtual environment. The packaged release targets Windows x64. Running the Qt source on Ubuntu requires a desktop environment and Codex CLI. This release has been tested on Windows only.

```sh
python -m pip install -r requirements.txt
python scripts/window_tool.pyw
```

### Tests and Windows build

Run from the repository root. The GUI tests use a simulated account and require a desktop session.

```sh
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests
python tests/stress_usage.py
python tests/smoke_windows.py
python tests/smoke_language.py
python tests/smoke_idle.py
python -m PyInstaller --clean --noconfirm tools/windows.spec
python tests/smoke_release.py --github
```

The release smoke test checks the packaged TLS data, runs the EXE's offline preflight and rejects a mismatched version. The optional `--github` flag also makes the EXE fetch public stable-release metadata without installing anything. Run it before publishing. For an offline build, omit the flag.

The output is `dist/CodexContextWindow-windows-x64.exe`. Open development pull requests against `develop`. Release pull requests target `main`. Both branches require **Windows tests** and **Windows build**. CI uses simulated data and does not publish releases.

To release an update, bump `VERSION` in [updates.py](scripts/updates.py), test the build with `--check-build X.Y.Z`, tag that same commit `vX.Y.Z` and publish a stable GitHub release with the exact asset name, notices and checksums. Keep the matching source and library source links available.

## License

Original code and assets use the [MIT License](LICENSE). The Windows application includes Qt, PySide6 and Shiboken under LGPLv3. See [third-party notices, library sources and replacement instructions](THIRD_PARTY_NOTICES.md). This project is independent of OpenAI.
