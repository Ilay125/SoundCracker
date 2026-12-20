# Deploying on the always-on Windows computer

These files have been written but **not run on the target machine**. Go through the steps
once and check each result.

## What runs where

```
participant's browser  --HTTPS 443-->  Caddy  --HTTP-->  backend on 127.0.0.1:8000
                                       (certificate)      (site + API + storage)
```

- **Exposed to the internet:** TCP 443 (the site) and TCP 80 (certificate renewal and the
  redirect to HTTPS). Nothing else.
- **Not exposed:** port 8000. The backend listens on the loopback address only.
- **Storage:** the `data_dir` set in `config\server.toml`. It is never served over HTTP.

## 1. Install the app

1. Install **Python 3.14** (python.org installer, tick "Add python.exe to PATH").
2. Copy this `TypeRacer` folder to the computer, for example `C:\TypeRacer`.
3. Open a Command Prompt (cmd) in that folder and run:

   ```bat
   setup
   typeracer init-config
   ```

   `setup` creates `.venv` and installs the packages with pip. `init-config` creates
   `config\server.toml` and prints the invite code. All commands in this guide are for cmd.

4. Edit `config\server.toml`:
   - `data_dir`: an absolute path with enough space, outside this folder, for example
     `"D:/typeracer-data"`. One minute of audio is about 11 MB.
   - `trust_proxy_headers = true`, because Caddy is in front. Without it, one visitor's wrong
     invite codes would pause everyone for 30 seconds instead of just that visitor.
   - `[consent]`: replace every `REPLACE` text. Participants read this before agreeing.
   - `[[invite]]`: keep the generated code, or add one block per group of friends.
5. Test on the machine itself: `typeracer serve`, open `http://localhost:8000/debug.html`,
   then stop it with Ctrl+C.

## 2. Give the computer a name on the internet

1. Get a domain or a free dynamic-DNS name (for example from DuckDNS or No-IP) and point it at
   your home's public IP address. Install the provider's updater if the address changes.
2. In the router: give the computer a fixed local address, then forward **TCP 80 and 443** to it.
3. Check that your provider gives you a real public address. If the router's WAN address
   differs from what a "what is my IP" site shows, you are behind carrier NAT and port
   forwarding cannot work; see "If port forwarding is impossible" below.

## 3. Install and configure Caddy

1. Install Caddy: `winget install CaddyServer.Caddy` (or download `caddy.exe` and put it on PATH).
2. Edit `deploy\Caddyfile`: replace `typing.example.com` with your name.
3. Check it: `caddy validate --config deploy\Caddyfile`.
4. Try it by hand, with the backend running in another window:
   `caddy run --config deploy\Caddyfile`. On first start Caddy fetches the certificate; that
   needs ports 80 and 443 to reach this computer.

## 4. Start everything at boot

Open a Command Prompt with **Run as administrator**, go to the `TypeRacer` folder, and run:

```bat
deploy\windows\install_tasks.cmd
```

It registers two scheduled tasks ("TypeRacer Backend" and "TypeRacer Caddy") that start at
boot and restart themselves, and opens Windows Firewall for inbound TCP 80 and 443. The tasks
run `deploy\windows\start_backend.cmd` and `start_caddy.cmd`.

- Check them: `schtasks /Query /TN "TypeRacer Backend"` and `schtasks /Query /TN "TypeRacer Caddy"`.
- Remove everything: `deploy\windows\install_tasks.cmd uninstall`. Data and configuration stay.
- See what would be registered without changing anything: `deploy\windows\install_tasks.cmd check`.

Also set the computer to never sleep (Settings, System, Power), and reboot once to confirm
both tasks come back.

## 5. Check from outside

From a phone on mobile data, or any other network:

1. `https://<your name>/api/health` shows `"status":"ok"` and `"storage_writable":true`.
2. `https://<your name>/debug.html`: section 1 is all OK, and the microphone test in section 3 works.
3. `https://<your name>/?invite=<code>`: do one round and submit it. On the server,
   `typeracer list` shows it.
4. `http://<your name>:8000/` must **not** load.

## Day to day

| Task | How |
|---|---|
| Check that all is well | `typeracer status`: server running or not, rounds and minutes collected, last upload, free disk space, recent activity, problems |
| See what came in | `typeracer list`, `typeracer coverage` |
| Export the dataset | `typeracer export --zip` writes `exports\dataset-<time>\` and a zip |
| Delete someone's data | `typeracer delete --participant P-XXXXXXXXXX`, or `typeracer delete --nickname NICKNAME` if they gave one |
| Find someone by nickname | `typeracer nicknames` lists them all; `typeracer nicknames NICKNAME` looks one up |
| Check stored files | `typeracer verify-storage` |
| Backend log | `<data_dir>\logs\backend.log` |
| Upload and deletion history | `<data_dir>\logs\audit.log` |
| Task wrapper logs | `deploy\windows\service.log`, `deploy\windows\caddy.log` |
| Restart the backend | `restart` in the `TypeRacer` folder. It stops whatever is serving on port 8000 and starts it again: through the scheduled task if you installed it (use an administrator Command Prompt), otherwise in a new window. Needed after updating the code, not after changing an invite code. |
| Restart Caddy | Only after editing `deploy\Caddyfile`: `caddy reload --config deploy\Caddyfile`. |
| Back up | Copy the whole `data_dir` while idle. Each round folder is self-contained. `nicknames.json` in it is private: keep it with the backup, not with any dataset you share. |
| Update the app | Replace the `frontend`, `backend`, `tools` folders, run `setup`, restart the backend task. `config\server.toml` and `data_dir` stay as they are. |

Invite codes are read at startup, so restart the backend after editing them. To stop
collecting, remove the invite codes or run the uninstall command.

## Opening the site from inside your own home network

From a computer on the same network as the server, the public address often does not load
(the page times out). Many home routers cannot send a connection out to their own public
address and back in. Friends elsewhere are not affected.

Ways around it:

- **On the server itself**, open `http://localhost:8000/?invite=YOUR-CODE`. `typeracer invite`
  prints that link. The microphone works there.
- **On a phone**, switch off Wi-Fi and use mobile data.
- **On another computer at home**, point the public name at the server's local address. Find
  that address by running `ipconfig` on the server (the "IPv4 Address", for example
  `192.168.1.50`). Then, on the other computer, in a Command Prompt opened with "Run as
  administrator", using your own name and address:

  ```bat
  echo 192.168.1.50 YOUR-NAME.ddns.net>> %SystemRoot%\System32\drivers\etc\hosts
  ipconfig /flushdns
  ```

  The site then loads over https as usual, microphone included. This only works while that
  computer is at home: when you take a laptop elsewhere, remove the line again with
  `notepad %SystemRoot%\System32\drivers\etc\hosts` (also from an administrator prompt).
- Some routers have a setting called NAT loopback or hairpinning that fixes it for every device.

Opening `http://192.168.1.50:8000` from another computer does not work, by design: the backend
only listens on the server itself, and browsers refuse the microphone on a plain http address.

## If port forwarding is impossible

The backend does not care what sits in front of it, as long as the browser sees HTTPS and one
origin. Two alternatives that need no open ports, neither of them set up here:

- **Cloudflare Tunnel**: `cloudflared` on this computer forwards a hostname to
  `http://127.0.0.1:8000`. Needs a Cloudflare account and a domain there.
- **Tailscale Funnel**: `tailscale funnel 8000` gives a public `https://<machine>.<tailnet>.ts.net`
  address. Needs a Tailscale account.

With either, skip Caddy and the "TypeRacer Caddy" task, and note that the provider sees the
traffic in transit.
