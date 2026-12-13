# Meeting transfer format, version 1

Perspective Meetings 2.0 uses a UTF-8 JSON object up to 10,000,000 bytes. The file version is independent of the app version. See the [example file](meetings-v1.json).

| Field | Value |
| --- | --- |
| `version` | Integer 1 |
| `folders` | Array of objects with `id`, `name` and optional `parentID` |
| `meetings` | Array of objects with `id`, `name`, `link` and optional `folderID` |

Use stable hyphenated UUID strings, unique within each array. Names must contain non-whitespace text. A null or omitted reference means the top level. Other references must resolve to folders in this file. Array order is arbitrary. Include empty folders. Exclude Trash, system folders and sync metadata. Keep each complete [supported meeting link](behavior.md#links-and-privacy) as a string, including query parameters. Never log links or open them during import.

Validate the whole file before saving. Reject unsupported versions, duplicate IDs, missing references, cycles and invalid links. Ignore extra object fields. Resolve folders from the root down, reusing a local folder by ID first, then by normalized sibling name under its resolved parent. Reject system folder ID conflicts. Preserve local names and locations. Keep local meetings with matching IDs, even in Trash. Add all other meetings, including repeated names, and save the changes together.

For a compatibility check, import the example into an empty library. Expect two meetings named Weekly, one at the top level and one under Work / Design. Import again and expect zero additions. Export and compare IDs, folder paths and the exact encoded link strings, ignoring array order.
