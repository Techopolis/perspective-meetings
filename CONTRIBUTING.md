# Contributing to Perspective Meetings

For a bug, [open an issue](https://github.com/Techopolis/perspective-meetings/issues/new) with the platform, OS version, steps, expected result and actual result. For an accessibility issue, include the input method, screen reader and what you heard. Replace personal names, links and passcodes with examples.

1. Fork the repository and create a branch from main.
2. Keep Apple changes in `apple/` and document shared behavior in `docs/`. Submit Windows changes and issues to [Perspective Meetings for Windows](https://github.com/Community-Access/perspective-meetings-windows). Coordinate JSON format changes across both repositories.
3. Run the relevant [checks](docs/testing.md). Include a regression test when changing persistence or link handling.
4. Open a pull request describing what changed, which platforms you tested and any remaining gaps. Explain changes to existing saved data.

Documentation and accessibility reports are welcome without code. Contributions use the [MIT license](LICENSE). Keep credentials, signing files, device backups and private release materials out of commits.
