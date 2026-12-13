# Windows development

Jeff Bishop is leading the Windows version. This directory is ready for the Windows project, build instructions and tests. No Windows executable is available yet.

Start with [shared behavior](../docs/behavior.md) and the [accessibility checks](../docs/testing.md). A useful first milestone is to save a named link, close the app, reopen it and join using only the keyboard. Verify the same steps with Narrator or NVDA.

Choose the Windows framework and local storage format here. Keep platform-specific code in this directory. Implement import and export using the [shared JSON format](../docs/transfer.md) and [test file](../docs/meetings-v1.json). The Apple app currently has no Windows sync API.
