# Browse and restore

## Browse backups

**Browse backups** shows everything that was backed up, as it was at the end
of any backup run: pick a mailbox or OneDrive, then a point in time. Search
and open items; mail shows as text, and downloads as `.eml`.

```{figure} /images/browse.webp
:alt: Browse backups: Megan Bowen's mailbox as of the latest backup, folders on the left and messages with subject, folder and sender
:figclass: screenshot

A mailbox as it was at the end of a backup run.
```

```{figure} /images/browse-message.webp
:alt: An email opened from the backup: sender, recipient, date, an attachment and the message text, with a Download .eml button
:figclass: screenshot dialog

Opening a message.
```

Downloads:

- **Mail**: one message as `.eml`, or a selection as a ZIP of `.eml` files.
- **Calendar events and tasks**: `.ics`.
- **Contacts**: `.vcf`.
- **OneDrive files**: one at a time, or a ZIP.

## Restore

Choose items, a folder, search results or everything, then **Restore…**:

- **To the original place.** Folders that no longer exist are created.
  Items still in place and unchanged are skipped, so nothing is doubled. An
  item edited since comes back as a copy beside it.
- **To a new folder**, in the same or another mailbox or OneDrive, keeping
  the folder structure. Everything is restored, even items still in place.

```{figure} /images/restore.webp
:alt: The Restore dialog: the whole mailbox (18,342 items), restore into the same mailbox or another, original folders or a new folder, and Notify when it finishes
:figclass: screenshot dialog

Choose where items go back to.
```

Mail comes back as it was: read or unread, flags, dates and attachments.
Restored meetings send no invitations. OneDrive files keep their dates.

Restores run in the background; the bell at the top shows progress, and
**Jobs** keeps each run with a downloadable log.

```{figure} /images/jobs.webp
:alt: The Jobs page: the running backup with its progress, the list of jobs with schedules and last results, and recent runs
:figclass: screenshot

Jobs, what is running, and recent runs.
```

```{figure} /images/run-details.webp
:alt: Details of a successful run: result, start time, duration, a Download log button, and per-object counts of new, changed, deleted and unchanged items
:figclass: screenshot dialog

Each run's details, per mailbox, drive and Entra ID category.
```

:::{note}
What is restorable is still growing during the beta. See
{doc}`../planning/modules` for each module's details and limits; for
example, empty OneDrive folders and sharing permissions are not backed up
yet.
:::
