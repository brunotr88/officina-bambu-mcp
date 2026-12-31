# officina-bambu-mcp

![license](https://img.shields.io/badge/license-MIT-green)

> **Unofficial community project.** Not affiliated with, endorsed by or supported by Bambu Lab.
> "Bambu Lab", "Bambu Studio", "Bambu Connect" and "Bambu Handy" are trademarks of their respective owners.

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant (Claude Code, Claude Desktop or any MCP
client) work with **Bambu Studio** and read a **Bambu Lab printer**: create and edit projects, use every slicing
parameter, slice, look at the result and hand it to Bambu Studio, where you press Print.

It is a fork of [unofficial-bambu-mcp](https://github.com/danielefinocchiaro/unofficial-bambu-mcp) by Daniele
Finocchiaro, who wrote most of it. This version adds what was needed for an **X2D on Windows**.

[In italiano](#in-italiano)

## What this version adds

| | |
|---|---|
| **Every parameter** | All the parameters of *your* Bambu Studio (577 in 2.9.2.65), found by words, in your language too: name, explanation, page, limits, choices, value now. Wrong values are refused with what is accepted. For the project, a filament, one nozzle, an object, a part or a height band. |
| **Two nozzles** | The nozzle of each filament is kept when a project is opened and saved, can be changed, and is checked in the print file. On the X2D new projects use the left (main) nozzle. |
| **Everything the printer says** | `printer_status` for a summary with both nozzles, chamber and AMS HT; `printer_data` for every value it reports. The printer stays in cloud mode and Bambu Handy keeps working. |
| **Look, don't touch** | Commands to the printer do not exist until you turn them on. The printer must prove who it is before it gets the access code. |
| **Windows and WSL** | The server can run in WSL and use the Bambu Studio installed on Windows. |

The rest comes from the original: projects from STL, 3MF, shapes, text and SVG; painting, cutting, modifiers, height
bands, supports, brim ears; arranging; previews of plates and layers; print risks; purge volumes; presets; calibration
prints. All tools: [docs/TOOLS.md](docs/TOOLS.md).

## Install

You need [uv](https://docs.astral.sh/uv/) and Bambu Studio (uv brings Python 3.11 or newer).

```bash
claude mcp add bambu -- uvx --from git+https://github.com/brunotr88/officina-bambu-mcp@v0.4.1 officina-bambu-mcp
```

Other clients: command `uvx`, arguments `--from`, `git+https://github.com/brunotr88/officina-bambu-mcp@v0.4.1`,
`officina-bambu-mcp`. Then ask: *"Which Bambu Studio do I have, and how many parameters does it have?"*

To read the printer, add it once in Bambu Studio: the server uses the LAN access code saved there. No Developer Mode,
no LAN-only mode.

## Configuration

Everything is optional.

| Variable | Default | Meaning |
|---|---|---|
| `UBMCP_ALLOW_COMMANDS` | off | `true`: tools that change the printer (start a print, skip objects, load and unload the AMS, delete files). Bambu firmware accepts most of them only in LAN-only mode with Developer Mode |
| `UBMCP_ALLOW_CLOUD` | off | `true`: log in to the Bambu account, by emailed code, to read the spools of the Filament Manager |
| `UBMCP_TLS_VERIFY` | on | `false`: do not check the printer's certificate |
| `UBMCP_LANGUAGE` | Bambu Studio's | Language of the parameters, e.g. `it`, `de`, `en` |
| `UBMCP_CATALOG` | on | `off`: do not download the descriptions of the parameters |
| `UBMCP_DIR` | `Documents/officina-bambu` | Where projects and print files are saved |
| `BAMBU_STUDIO_EXE`, `BAMBU_STUDIO_DATA`, `BAMBU_STUDIO_RESOURCES` | found | Bambu Studio's program, data folder and resources |
| `BAMBU_PRINTER_SERIAL`, `BAMBU_PRINTER_ACCESS_CODE`, `BAMBU_PRINTER_IP` | from Bambu Studio | The printer to read |

What the server touches and contacts: [SECURITY.md](SECURITY.md).

## What was tested

- **Bambu Studio 2.9.2.65 on Windows, server in WSL2, X2D profile.** 505 parameters were changed and sliced: Bambu
  Studio took each value. Five others it refuses for good reasons (e.g. a resin printer); 47 are texts, shapes or lists
  and were not tried automatically; the rest are read-only, G-code, or have their own tool. A four-color project keeps its nozzles, and its weight within 0.2 %.
- **Unit tests** on Linux: a real X2D report from ha-bambulab, certificates, files with two nozzles.
- **Not tested yet:** reading a real X2D with this version; the hand-over to Bambu Studio's window and to Bambu Connect
  from WSL; macOS and native Windows with the changes of this version; any command to a printer.

Known limits: a filament parameter has one value for both nozzles; the camera of X1, X2 and H2 printers (RTSP) is not
supported; the area the right nozzle cannot reach is only warned about, not avoided when arranging.

## In italiano

Un server MCP che permette a un assistente (Claude Code, Claude Desktop e altri) di lavorare con **Bambu Studio** e di
leggere una stampante **Bambu Lab**. Deriva da
[unofficial-bambu-mcp](https://github.com/danielefinocchiaro/unofficial-bambu-mcp) di Daniele Finocchiaro.

- **Tutti i parametri** del Bambu Studio installato, cercabili anche in italiano («stiratura», «densità riempimento»),
  con spiegazione, limiti e scelte.
- **Due ugelli** (X2D, H2D, H2C): la scelta dell'ugello resta quando si apre e si salva un progetto.
- **Stato completo della stampante** in sola lettura, restando nel cloud e con Bambu Handy attiva.
- **Nessun comando alla stampante** finché non lo si accende nella configurazione: il file si apre in Bambu Studio e il
  pulsante Stampa lo preme una persona.
- Funziona anche da **WSL** con il Bambu Studio di Windows.

Installazione: il comando è nella sezione [Install](#install). Per i nomi in italiano: `UBMCP_LANGUAGE=it`.

## License

[MIT](LICENSE). Credits and sources: [NOTICE](NOTICE).
