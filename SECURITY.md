# Security

This server runs on your computer, next to Bambu Studio, with the permissions of the MCP client that starts it.
Here is everything it touches.

## Your printer

- **Read only in cloud mode.** `printer_status` opens one MQTT connection over TLS (port 8883) on your local
  network, sends a single `pushall` request and closes. `printer_camera` reads one picture (port 6000) and
  `printer_files` / `download_printer_file` read the SD card over FTPS (port 990), all with the LAN access code.
- **Commands are off.** `delete_printer_files`, `skip_objects`, `ams_load`, `ams_unload` and the direct start of a print
  exist only with `UBMCP_ALLOW_COMMANDS=true` in the server's configuration, which the assistant cannot change. Even
  then each first answers what it would do and a code, and acts only when called again with that code.
- **The printer is recognized first.** On every connection (status, camera, SD card) the certificate must be signed by
  Bambu Lab, with the root certificates of your Bambu Studio, and carry the serial number of your printer, before the
  access code is sent. `UBMCP_TLS_VERIFY=false` turns this off.
- **Left out of `printer_data`:** serial numbers, spool and account ids, network addresses and camera links. The name of
  the job is shown. `printer_status` shows the last four characters of the serial number, and the message "several
  devices answer" lists their local addresses, to tell which one is the printer.
- **The LAN access code** is read from Bambu Studio's `BambuStudio.conf` (or `BAMBU_PRINTER_ACCESS_CODE`) at the
  moment of the connection. It is never returned to the assistant, logged or written anywhere.
- **The only cache** is `~/.config/officina-bambu-mcp/printers.json`: serial number → IP address, so the printer
  is found faster next time. (The Bambu Lab login, if you make one, is kept apart: see below.)

## Your Bambu Lab account

These tools exist only with `UBMCP_ALLOW_CLOUD=true`.

- **Used only if you log in.** `cloud_login` asks Bambu Lab to email you a login code, then logs in with it: no
  password is asked or stored. `filament_inventory` then reads the spools of your Filament Manager. Nothing in the
  account is changed.
- **The token** is written to `~/.config/officina-bambu-mcp/cloud.json`, readable by your user only, and is never
  returned to the assistant or logged. `cloud_logout` deletes it. `BAMBU_CLOUD_TOKEN` can be used instead of the file.

## Your files

- Projects, sliced files and print files go to `UBMCP_DIR` (default `~/Documents/officina-bambu`). Files that
  exist are never overwritten: a new name is picked. Opened projects are read as a copy.
- `save_filament_preset` writes a filament preset in Bambu Studio's user folder, as Bambu Studio itself does.
  Updating an existing preset copies the old file to `~/.config/officina-bambu-mcp/preset-backups` first.
- Slicing works in a temporary folder.

- A program that a downloaded project asks to run after slicing (`post_process`) is left out, with a warning, and
  cannot be set from the assistant.

## The network

The server has no telemetry. Outside your local network it contacts only `raw.githubusercontent.com`, once per Bambu
Studio version, to download the source files with the descriptions of the parameters (`UBMCP_CATALOG=off` prevents it),
and Bambu Lab's API when you turn on and use `cloud_login` and `filament_inventory`.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's **Report a vulnerability** button (Security tab of this repository).
If it concerns code of the original project, tell its author too.
