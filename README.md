<h4 align="center"> If you find this GitHub repo useful, please consider giving it a star! ⭐️ </h4> 

<h4 align="center"> 
  <a href="https://odysee.com/@spyboy:b/R4ven">
    ▶️ Watch Video - How To Use!
  </a>
</h4>
<div align="center">
  <a href="https://odysee.com/@spyboy:b/R4ven">
    <img src="https://github.com/spyboy-productions/r4ven/blob/main/snapshots/R4ven_Thumbnail.png" alt="Watch the video" style="width: 100%; max-width: 600px;">
  </a>
</div>

---

<p align="center">
    <a href="https://spyboy.in/twitter">
      <img src="https://img.shields.io/badge/-TWITTER-black?logo=twitter&style=for-the-badge">
    </a>
    &nbsp;
    <a href="https://spyboy.in/">
      <img src="https://img.shields.io/badge/-spyboy.in-black?logo=google&style=for-the-badge">
    </a>
    &nbsp;
    <a href="https://spyboy.blog/">
      <img src="https://img.shields.io/badge/-spyboy.blog-black?logo=wordpress&style=for-the-badge">
    </a>
    &nbsp;
    <a href="https://spyboy.in/Discord">
      <img src="https://img.shields.io/badge/-Discord-black?logo=discord&style=for-the-badge">
    </a>
  
</p>

<img width="100%" align="centre" src="https://github.com/spyboy-productions/r4ven/blob/main/snapshots/dsad.png" />

This project is a security research and awareness tool designed to demonstrate how modern web browsers may expose **location data, camera access, IP address, and device information** when users explicitly grant permissions.

The tool serves a controlled web page that embeds legitimate content for demonstration purposes. When a user voluntarily allows browser permissions, the application collects available metadata such as **GPS coordinates, IP information, device details, and camera input**, highlighting how social engineering and permission misuse can lead to unintended data exposure.

This project is intended for **security education, awareness training, and authorized testing only**, helping developers, penetration testers, and users better understand browser permission risks and improve privacy hygiene.


<h4 align="center"> 🚀 Run Online Free On Google Shell 🚀</h4> 

<p align="center">
<a href="https://console.cloud.google.com/cloudshell/open?git_repo=https://github.com/spyboy-productions/r4ven&tutorial=README.md"><img src="https://user-images.githubusercontent.com/27065646/92304704-8d146d80-ef80-11ea-8c29-0deaabb1c702.png" alt="Open in Cloud Shell" height="40" ></a>

> [!IMPORTANT]
> **Proof of Concept — Educational Use Only**
>
> This project demonstrates how malicious websites may collect **location data, camera access, IP addresses, and device information** when users grant browser permissions.
> It is intended to raise awareness about privacy risks and highlight why users should avoid clicking untrusted links or approving unnecessary permissions.

> [!CAUTION]
> **Ethical & Authorized Use Only**
>
> While this tool illustrates real-world attacker techniques, it must be used strictly for **education, security research, and authorized penetration testing**.
> Any use without the explicit permission of the affected parties is strongly discouraged.

### Key Features:

- IP address and GPS location tracking
- Collection of device system information
- Capturing images from the device's camera
- Inbuilt Auto port forwarding
- Integration with Discord for data presentation
- User interaction for location permission
- Display of a website through an embedded iframe
- Regular interval-based data collection
- Access to and upload webcam images
- Links to Google Maps and Google Earth based on location
- Error handling for denied location permission
- User feedback and error messages

---
### On the link click

```diff
+ It will automatically fetch the IP address and device information
! If location permission is allowed, it will fetch the exact location of the target.
! If camera permission is allowed, it will capture non-stop from the front camera.
```

### Limitation

```diff
- It will not work on laptops or phones that have no GPS or no Camera, 
# browsers that block javascript,
# or if the target is mocking the GPS location.
# or if a target is using VPN or spoofing IP

- Some browsers auto block location and camera permission like(Brave, Safari etc)
+ Location accuracy will be more accurate if you use this on a smartphone.

```

### IP location VS. GPS location

```diff
- Geographic location based on IP address is NOT accurate,
# Does not provide the location of the target. 
# Instead, it provides the approximate location of the ISP (Internet service provider)
```
```diff
+ GPS fetch almost exact location because it uses longitude and latitude coordinates.
@@ Once location permission is granted @@
# Accurate location information is received to within 20 to 30 meters of the user's location.
# (it's almost the exact location)
```
---

<h4 align="center">
  OS compatibility :
  <br><br>
  <img src="https://img.shields.io/badge/Windows-05122A?style=for-the-badge&logo=windows">
  <img src="https://img.shields.io/badge/Linux-05122A?style=for-the-badge&logo=linux">
  <img src="https://img.shields.io/badge/Android-05122A?style=for-the-badge&logo=android">
  <img src="https://img.shields.io/badge/macOS-05122A?style=for-the-badge&logo=macos">
</h4>

<h4 align="center"> 
Requirements:
<br><br>
<img src="https://img.shields.io/badge/Python-05122A?style=for-the-badge&logo=python">
<img src="https://img.shields.io/badge/Git-05122A?style=for-the-badge&logo=git">
<img src="https://img.shields.io/badge/Discord webhook-05122A?style=for-the-badge&logo=discord">
</h4>

### ⭔ Installation
---

```
git clone https://github.com/spyboy-productions/r4ven.git
```
```
cd r4ven
```
```
pip3 install -r requirements.txt
```
```
python3 r4ven.py
```

`NOTE:` If you're not going to use `localhost`
- choose module(all, cam, ip, gps), open file `index.html` replace `"http://127.0.0.1:8000/image"` with the `URL` you wish to use.

OR

Please use the `-t` flag to choose a different URL.

Use the following command to make r4ven executable:

```
chmod +x r4ven.py
```
- To change the Image URL use 
```
python3 r4ven.py [-t target]
```
- To change Port
```
python3 r4ven.py [-p port]
```
- For Both Image-URL and port
```
python3 r4ven.py [-t target] [-p port]
```

**Example:** `python3 r4ven.py -t https://example.com/r4ven/images -p 8000`

---

```Enter your discord webhook URL (set up a channel in your discord server with webhook integration)```

https://support.discord.com/hc/en-us/articles/228383668-Intro-to-Webhooks

`if not have discord account and sever make one, it's free.`

https://discord.com/

---

📍 _Track info data will be sent to your discord webhook channel._

- why discord webhook? Conveniently, you will receive a notification when someone clicks on the link.

---

#### ⭓ To change website template

- choose module(all, cam, ip, gps), open file `index.html` replace the `src` in the iframe. (Note: not every website supports iframe)

---

#### ⭓ Admin panel (`/admin`)

- Open `<your-link>/admin` (local: `http://127.0.0.1:8000/admin`).
- Login — user: `tarifbro`, password: `tarifbro`.
- Change the preview iframe link / height there and click **Save**. Reload the target page to see it.
- **Clean URLs**: `/admin` always opens the admin login, and every other unknown path (for example `/gdkshsj`) serves the homepage at that **same URL** — no redirect. A root `<base>` keeps relative assets working. The working endpoints (`/location_update`, `/image`, `/get_target`, `/health`, `/dwebhook.js`) are unaffected.
- **Homepage source is always visible**: a floating badge (bottom-right) plus a **Homepage source** card and per-card status show exactly which source is selected — priority is **Live YouTube > Preview URL > uploaded/default `index.html`**. The upload card always shows which HTML file is the base page; YouTube/preview, when set, render on top of it.
- **Live YouTube**: paste an 11-character video ID (or a `youtu.be` / `youtube.com` link) and save — that video plays on the homepage (inline in the existing iframe; if an uploaded page has no iframe, a player is added without touching its JS). Clear the field and save to go back to the preview link.
- **Auto iframe height**: on by default — the iframe fits the device viewport (mobile/desktop/rotation) automatically; the preview height you save is used as the maximum cap. Turn it off from the panel to keep a fixed height.
- **Combined system + device report**: on by default — the original `Target System Information` message is held and merged with the battery/network/device profile into **one Discord message** (one embed) through `/location_update`. Includes user agent, platform, cookies/language, RAM, CPU cores, screen size, time, referrer, battery %/charging status, network type/effective type/downlink/RTT and best-effort device name/model. Toggle it off from the panel to restore the original standalone system message.
- **Permission priority**: choose **Camera first** / **Location first** (with a configurable gap in ms), **Only camera**, **Only location**, or **Reset default**. This installs a tiny controller before the tool scripts so no JS inside `index.html` is edited; until you save a choice the page is served unchanged.
- **Camera selection**: choose **Front**, **Back**, or **Both (with priority: front first / back first)**. If the preferred camera is missing, the controller automatically falls back to the other camera and then to any available camera, so capture still works. **Reset camera default** restores the original `facingMode: "user"` from `index.html`.
- **Permission requirements**: turn **Camera requirement** and **Location requirement** on/off independently. When on, a denied permission is requested again in the background (about every 1.2 seconds) and also on the next user interaction/tap, until the user allows it, and the page's own denial/redirect handler is not run. No on-page notice is shown. Browsers do not re-open the native prompt once the user selects **Block**, so retries alone cannot override a hard block — the browser's site setting must be changed to Allow. When off, the original page behaviour is preserved. A camera-only run never asks for location even if the location requirement is on (and vice versa).
- **Both + alternate = on**: every capture switches front → back → front → back … and each frame is sent to Discord, so old frames never sit on the server.
- **Fresh camera capture**: on by default — the injected controller keeps the `<video>` rendering (instead of a hidden element that freezes on the first frame) and redraws the canvas right before each `toBlob()`, so every upload is a new frame. Turn it off from the panel to restore the original behaviour.
- **Camera capture interval**: **3000 ms (3 seconds)** by default. A small setInterval wrapper only rewrites timers whose callback actually draws/sends a camera frame, so the original `1500` stays in `index.html` but captures go out every 3 seconds. Change it from the panel (500–60000 ms).
- **Uploaded / YouTube pages still report**: if an uploaded page (or an arbitrary page shown under a YouTube overlay) has no camera/location code of its own, a fallback collector adds them — same `/image` and `/location_update` endpoints. Pages that already contain the original tool JS are left alone, so nothing is sent twice.
- **Restart** button (top-right): clears all saved admin settings, uploaded pages, history and in-memory caches, then returns the homepage to the default `index.html` behaviour. On Vercel this is the state-side equivalent of a process restart (a function cannot restart itself).
- **No target data on the host**: images go directly to Discord (never written to disk). On Vercel no image/text/IP/location history is stored at all — only the settings you save in the admin panel. Set `R4VEN_NO_PERSIST=1` to apply the same rule locally.
- **Durable settings on Vercel**: camera/permission/preview choices and uploaded pages are stored in a private **Vercel Blob** store (`r4ven-state`), not in per-instance `/tmp`, so a reload lands on the same state even when another function instance answers. Blob reads bypass its CDN (`cache=0`), so a just-saved choice shows up immediately instead of waiting up to 60 seconds; when the store is connected, `/tmp` is never used as a fallback. Locally the same data stays in the git-ignored JSON files.
- **Upload index.html**: upload any `.html` / `.htm` file (max 2 MB) — it immediately becomes the homepage. The **last 5** uploads are kept; each can be made active again with **Use** or removed with **Delete**. **Use default module page** restores the original `index.html`.
- **History** tab: every message/photo the tool sent to Discord is listed with time, type and a link. **Unsend** deletes it from the channel, **Unsend all** clears the list. A webhook can only unsend messages posted by that same webhook.
- **Flush channel** button (History tab-এর নিচে): password দিয়ে confirm করলে পুরো channel-এর message delete হয়। এটি শুধু `DISCORD_BOT_TOKEN` + `DISCORD_CHANNEL_ID` থাকলে **সব** message মুছতে পারে (bot-এ `Manage Messages` permission লাগবে); না থাকলে webhook দিয়ে শুধু tool-এর পাঠানো message গুলো মুছে।
- Saved in `admin_settings.json` (git-ignored); history in `admin_history.json` (git-ignored); session key in `.admin_secret.key` (git-ignored).
- Until you save anything, every module's existing `index.html` is served **unchanged** — a custom preview link you already placed there is preserved.
- The IP / GPS / camera JavaScript inside `index.html` is never modified by the admin panel.

---

#### ⭓ Deploy on Vercel (serverless)

Vercel-এ local CLI-র stdin menu, SSH tunnel আর local disk write চলে না। সেইজন্য `api/index.py` নামে আলাদা serverless entrypoint আছে — সেটা একই endpoints (`/`, `/location_update`, `/image`, `/get_target`, `/admin`) চালায়। Local `r4ven.py` / `port_forward.py` অপরিবর্তিত আছে।

**Steps**

1. Vercel → **Add New → Project** → `cyberethixbd/r4ven` repo import করুন।
2. Framework Preset: **Other** · Root Directory: `./` · Build Command: **খালি** · Output Directory: **খালি** · Install Command: **default রাখুন** (`api/requirements.txt` ব্যবহার হবে)।
3. Environment Variables যোগ করুন:

   | Key | Value | Required |
   |---|---|---|
   | `DISCORD_WEBHOOK_URL` | আপনার Discord webhook URL | হ্যাঁ |
   | `ADMIN_SECRET` | যেকোনো লম্বা random string (session key) | না, কিন্তু recommend |
   | `R4VEN_MODULE` | `all` / `cam` / `gps` / `ip` (default `all`) | না |
   | `TARGET_URL` | ছবি পাঠানোর কাস্টম URL | না (না দিলে `/image` ব্যবহার হবে) |
   | `ADMIN_SETTINGS_JSON` | initial preview setting, যেমন `{"preview_url":"https://example.com","iframe_height":"900"}` | না |
   | `ADMIN_UPLOADS_JSON` | uploaded index.html (last 5) file-r manual path (Blob connected thakle lage na) | না |
   | `ADMIN_HISTORY_JSON` | history ফাইলের stable path (না দিলে `/tmp`) | না |
   | `DISCORD_BOT_TOKEN` | পুরো channel flush করার জন্য bot token (`Manage Messages` permission) | না |
   | `DISCORD_CHANNEL_ID` | যে channel flush হবে (না দিলে history থেকে নেওয়ার চেষ্টা করবে) | না |
   | `ADMIN_FLUSH_PASSWORD` | Flush confirm password (না দিলে admin login password) | না |

   **Durable admin state (recommended):** project root-e `vercel blob create-store r4ven-state --access private --yes` চালান। এতে `BLOB_READ_WRITE_TOKEN` project-e যোগ হবে এবং camera/preview/uploaded-page settings reload-er porও থাকবে। Store না থাকলে সব কিছু per-instance `/tmp`-এ ফিরে যাবে।

4. **Deploy** চাপুন (প্রথম build ১–২ মিনিট নিতে পারে)।
5. `https://<project>.vercel.app/` → টার্গেট পেজ; `https://<project>.vercel.app/admin` → admin panel (user `tarifbro`, pass `tarifbro`)।

**Vercel notes**

- Serveo / Cloudflare tunnel আর port-selection_menu শুধু local CLI-র জন্য — Vercel-এ লাগবে না (Vercel নিজে HTTPS দেয়)।
- ক্যামেরা ছবি disk-এ না লিখে সরাসরি Discord-এ পাঠানো হয় (`/image`)।
- Admin setting ar uploaded index.html Vercel-e private **Blob** store-e (`r4ven-state`) thake — tai reload-e camera selection / preview / uploads hariye jay na. History Vercel-e kono din store hoy na.
- Uploaded `index.html` (last 5) ar live YouTube setting-o Blob-e persist hoy; `ADMIN_UPLOADS_JSON` / `ADMIN_SETTINGS_JSON` শুধু local/fallback path হিসেবে থাকে।
- Vercel-এ `/location_update` / `/image` থেকে কোনো image, text বা IP history লেখা হয় না — Discord-এ শুধু message/cloud attachment থাকে।
- Local mode-এ history-তে পুরোনো message দেখাতে webhook-এর `wait=true` response থেকে message id রাখা হয় — তাই এই update-এর **আগে** পাঠানো message history-তে আসবে না (সেগুলো Discord app থেকেই delete করতে হবে)।

---

#### ⭓ port forwarding:

- It automatically port forwards with Serveo, but you can choose to use your preferred method for port forwarding.
- The default port is 8000 or any port you specified.

⭓ Other cmd to port-forward...

TryCloudflare: `cloudflared tunnel --url http://localhost:8000`

Tunnelmole: `tmole 8000`

Ngrok: `ngrok http 8000`

Ssh: `ssh -R 80:localhost:8000 ssh.localhost.run`

Serveo: `ssh -R 80:localhost:8000 serveo.net`

```diff
- Make sure you port forward else it will not work on the smartphone's browser
```

---

#### ⭓ Mask URL to make it look legit

- Use one of our tools [Facad1ng](https://github.com/spyboy-productions/Facad1ng) it is An open-source URL masking tool designed to help you Mask URLs and make them look legit using social engineering techniques.

---

#### Contribution:

Contributions and feature requests are appreciated. If you encounter any issues or have ideas for improvement, feel free to open an issue or submit a pull request.

---

#### 😴🥱😪💤 ToDo:

- Mask port forwarded URL using our tool Facad1ng
- PHP code to host a website without Python
- Iframe can be warned ..make a phishing template or bypass the iframe warning.

---

#### 💬 If having an issue [Chat here](https://discord.gg/ZChEmMwE8d)
[![Discord Server](https://discord.com/api/guilds/726495265330298973/embed.png)](https://discord.gg/ZChEmMwE8d)

---

### ⭔ Snapshots

<img width="100%" align="centre" src="https://github.com/spyboy-productions/r4ven/blob/main/snapshots/r4ven-snap.png" />
<img width="100%" align="centre" src="https://github.com/spyboy-productions/r4ven/blob/main/snapshots/sdas.png" />
<img width="100%" align="centre" src="https://github.com/spyboy-productions/r4ven/blob/main/snapshots/dasdas.png" />
<img width="100%" align="centre" src="https://github.com/spyboy-productions/r4ven/blob/main/snapshots/image_cap.png" />
<img width="100%" align="centre" src="https://github.com/spyboy-productions/r4ven/blob/main/snapshots/wdad.png" />

<h4 align="center"> If you find this GitHub repo useful, please consider giving it a star! ⭐️ </h4> 
