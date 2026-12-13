# Shared meeting behavior

The Apple implementation provides a reference for the Windows client. These are user-facing behaviors. Each client can use native controls and storage.

## Identity and folders

A meeting has a stable ID, name, link and optional folder. A folder has an ID, name and optional parent. A missing parent means the top level. Keep orphaned records reachable and prevent cycles when moving folders. Reject duplicate sibling folder names after trimming and case folding.

Meeting names can repeat. Display the folder path when disambiguating. Never pick the first of several same-name meetings for a voice command. Cancelling a choice must leave all links unopened.

## Links and privacy

Save the complete URL including its query string. Apple accepts HTTP, HTTPS, zoommtg, zoomus, msteams, webex and wbx with a host, and FaceTime or FaceTime Audio with a destination. Preserve invalid legacy records for editing and disable joining them.

Opening details and joining are separate actions. Launch the system handler only for an explicit join. Show an error if launching fails. Use the name and folder for search metadata. Keep the URL out of search metadata and logs because it may contain credentials.

## Deletion and recovery

Move deleted meetings to Trash and exclude them from search and join requests. Restore to the top level. Deleting a folder promotes meetings and child folders to its parent.

Apple sync uses private CloudKit data. Perspective Meetings 2.0 supports manual transfer using the [JSON file format](transfer.md).
