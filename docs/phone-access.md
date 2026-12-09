# Phone access

The engine runs as a small web server on the PC (`server.py`, port 8765, bound to 127.0.0.1 only).
The desktop window and the phone are two views of the same server: same conversation, same live progress.
The phone reaches it through Tailscale, a private network between your own devices. Nothing is exposed to the internet.

## One-time setup on the PC

1. Install Tailscale for Windows from https://tailscale.com/download and sign in.
2. Set the phone password (at least 10 characters):

       python set_password.py

3. Start the server hidden, and make it start with Windows:
   - Double-click `Server.bat` once to start it now.
   - Press Win+R, type `shell:startup`, Enter. Put a shortcut to `Server.bat` in that folder.
4. Publish it to your tailnet only (run once, it is remembered across reboots):

       tailscale serve --bg 8765

   The command prints an address like `https://<pc-name>.<tailnet>.ts.net`. The first time, it may ask
   you to enable HTTPS certificates for your tailnet in the browser; approve it.

## One-time setup on the phone

1. Install the Tailscale app and sign in with the same account. Leave the VPN switch on.
2. Open the `https://<pc-name>.<tailnet>.ts.net` address and log in with the password.
3. Add it to the home screen:
   - iPhone: Safari, Share, Add to Home Screen.
   - Android: Chrome menu, Add to Home screen / Install app.

## Daily use

- `Agents.bat` opens the desktop window. If the server is already running it connects to it,
  otherwise it starts one that stops when the window closes.
- The phone works only while the PC is on, awake and online.
- To stop sharing: `tailscale serve reset`.

## Security

- The server listens on 127.0.0.1 only. Only `tailscale serve` (your tailnet) and the PC itself reach it.
- Every API call needs a session cookie (HttpOnly, SameSite=Strict, 30 days).
  The phone gets it with the password; the desktop window with a one-time key generated at server start.
- The password is stored as a salted PBKDF2 hash in `config/server.yaml`.
- 5 wrong passwords lock login for 10 minutes.
- To log out every device, delete `logs/web_sessions.json` and restart the server.
