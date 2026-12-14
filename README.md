# Magister Archive for Home Assistant

Search **all your Magister messages and the content of their attachments** from a Home Assistant dashboard.
The Magister app cannot search message bodies or PDFs; this integration can.

- Keeps a local archive of every message (inbox, sent, deleted) with its attachments.
- Full-text search (SQLite FTS5) over subject, sender, message body **and attachment text**
  (PDF, Word, Excel, PowerPoint, plain text, HTML). Images are searchable by file name only.
- A Lovelace card with a search box, filters (all / messages / attachments), highlighted snippets,
  the full message and buttons to open or download each attachment.
- Reading messages through the archive does **not** mark them as read in Magister.
- Reuses the login of the [Magister School](https://github.com/OdynBrouwer/magister-school-integration)
  integration, so there is nothing to type twice. Manual login is also possible.

## Installation

### Marketplace (recommended)

1. In Home Assistant open **Settings → Marketplace**, choose **Custom repositories** and add
   `https://github.com/mchoui/ha-magister-archive` with category **Integration**.
2. Install **Magister Archive**. Updates show up in the Marketplace when a new release is published.
3. Go to **Settings → Devices & services → Add integration → Magister Archive**.

### Manual

Copy `custom_components/magister_archive` into your `config/custom_components/` folder and restart.

## Setup

The config flow lets you pick an existing *Magister School* account, or enter school, username, password and
(optional) TOTP secret by hand. The first sync downloads every message and attachment; afterwards only new
messages are fetched (default every 30 minutes, configurable in the options).

Data is stored in `config/magister_archive/<entry_id>/` (`archive.db` plus an `attachments/` folder) and is
**kept** when you remove the integration.

## The card

The card is loaded automatically by the integration. Add it to any dashboard, ideally as a panel view:

```yaml
views:
  - title: Messages
    path: messages
    type: panel
    cards:
      - type: custom:magister-archive-card
        # entry_id: 01ABC…   # optional, when you have more than one archive
        # title: School mail # optional
```

## Entities and services

| Item | Description |
| --- | --- |
| `sensor.magister_archive_<id>_messages` | Number of archived messages; attributes: unread, attachments, attachments with text, last sync, last message |
| `magister_archive.sync` | Check Magister for new messages now |
| `magister_archive.reindex` | Re-extract text from all stored attachments |

## Security

- All HTTP endpoints require a Home Assistant login; the option **Admins only** limits them to administrators.
- Attachments open through short-lived signed URLs. Only PDFs, images and plain text are shown inline;
  everything else is downloaded, so attachment content cannot run scripts in your Home Assistant session.
- Message bodies are rendered in a sandboxed iframe without script permissions.

## Credits

- [OdynBrouwer/magister-school-integration](https://github.com/OdynBrouwer/magister-school-integration) (MIT)
  for the Magister login and API client.
- [nlitsme/magister-tool](https://github.com/nlitsme/magister-tool) (MIT), on which that client is based.

See [NOTICE.md](NOTICE.md) for the third-party licence notices.

This project is not affiliated with Iddink or Magister.
