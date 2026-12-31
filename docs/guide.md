# The Nook guide

Everything Nook does, in detail. If you're new, start with the [README](../README.md).

- [Everyday use](#everyday-use)
- [Pipelines](#pipelines)
- [Watching your apps](#watching-your-apps)
- [Public links](#public-links)
- [On your phone](#on-your-phone)
- [Your folders on this Mac](#your-folders-on-this-mac)
- [Reviewing and merging branches](#reviewing-and-merging-branches)
- [GitHub backup](#github-backup)
- [Full backup](#full-backup)
- [Your data](#your-data)
- [Safety](#safety)
- [Changing Nook itself](#changing-nook-itself)

## Everyday use

`./nook install`, in Nook's folder, starts Nook at every login, and again if it ever stops. Run it again after changing Nook's code or moving its folder. `./nook uninstall` undoes that, and `./nook` alone runs Nook until you press Ctrl-C. Its log is `~/.nook/nook.log`.

Pipelines, schedules and static or process apps only run while Nook is running. Commits pushed straight to a repo folder while it's closed are picked up at the next start. Docker apps keep running without it.

Press ⌘K anywhere in Nook to jump to a repo, run or app.

The home page starts with what needs you: tests that failed, an app that is down, a missing backup, or work you haven't pushed. Each has a button that takes you there. If there is nothing, it says **All good**.

Below that is a card for each repo. While all is well, it only says **Live**, with the address, or **Passed** if the repo has no app. While something is running, or after it failed, the card shows every step, so you can see which one.

Each repo shows how **every** pipeline last went on its main branch, and its dot is red if any of them failed. Runs on other branches, and old commits you run again, don't change it.

## Pipelines

Put files in `.nook/workflows/`. The syntax is a small part of GitHub Actions, plus a `deploy:` block. Anything unsupported gives a clear error.

```yaml
name: Test and deploy
on:
  push:
    branches: [main]
    paths: ["app/**"]        # optional: only when these files change
    # paths-ignore: ["*.md"] # or, instead of paths: not when only these files change
  schedule:
    - cron: "0 3 * * *"      # 3:00 every day, in this Mac's time
  workflow_dispatch:          # optional: every pipeline has a Run button

jobs:
  test:
    runs-on: docker           # or mac, once "Allow Mac jobs" is on for the repo
    container: node:22-slim
    env:
      API_TOKEN: ${{ secrets.API_TOKEN }}
    steps:
      - run: npm ci
      - run: npm test

  deploy:
    needs: test
    if: nook.branch == 'main'
    deploy:
      type: docker
      port: 3000              # where you open it: http://localhost:3000
      container-port: 8000    # what the app listens on inside the container
      health: /health         # must answer below 400, or the old version comes back
      volumes: ["data:/app/data"]
```

| Deploy type | What it does | Own settings |
| --- | --- | --- |
| `docker` | Builds your Dockerfile and runs it | `container-port`, `dockerfile`, `context`, `volumes` |
| `static` | Serves a folder of web pages | `folder` |
| `process` | Runs a command on the Mac with `$PORT` set (needs Mac jobs) | `run` |

All types take `name`, `port`, `health`, `health-timeout` (seconds, default 60) and `env`. A job can have `steps:` and `deploy:` together, for example to build a site and publish the result. An app is offline for a moment while versions switch.

**Jobs:** `name`, `runs-on`, `container`, `needs`, `if`, `env`, `timeout-minutes`, `steps`, `deploy`.
**Steps:** `name`, `run`, `env`, `working-directory`, `if`, `continue-on-error`, `shell` (sh or bash).
**Values:** `secrets.NAME`, `env.NAME`, `nook.sha`, `nook.branch`, `nook.repo`, `nook.run`, `nook.event`.
**Not supported:** marketplace actions, matrix builds, service containers, caches and artifacts between jobs.

### Test results

A run starts with how many tests passed and failed, and the names of those that failed. Nook reads this from the output of cargo, pytest, unittest, Playwright, Vitest, Jest, Mocha, Node, Go (with `-v`) and RSpec. Any other script can print a last line like `27 passed, 1 failed`, and `FAIL name` for each failure. A step with `if: failure()` isn't counted, since it usually repeats what others printed.

## Watching your apps

The **Apps** page shows everything that runs: apps Nook deployed, other Docker apps on this Mac (found by themselves, grouped by Compose project), and web addresses you add.

- Nook looks every 15 seconds, and at web addresses once a minute. A Mac notification comes after two bad looks in a row, and again when the app is back.
- An app is down if it crashed, keeps restarting, fails its health check, doesn't answer, or answers with a server error. One you stopped yourself is only shown as not running.
- Watching never changes anything, and database ports are never contacted.
- Nook warns when less than 20 GB of disk space is free, and again under 10 GB.
- **Hide**, next to **Not running**, puts away the Docker apps you no longer use. Nothing is deleted, and you can show them again at the bottom of the page.
- **Edit** gives an app another name, and a link to its own control page if it has one.
- Nook can't tell you that this Mac itself is asleep, off or offline.

### Start, stop and restart

Docker apps have these buttons in their details. Containers start in the order they depend on each other. **Start** brings back only what was on when the app last ran, so a part you had turned off stays off. Stopping keeps the data, and doesn't cause a notification.

### An app's own buttons

Put them in `.nook/apps.yml` on the repo's default branch:

```yaml
apps:
  verity-demo:                 # a Compose project, a container, or this repo's app in Nook
    start: ./demo.sh start     # optional, both or neither: used instead of Nook's own
    stop: ./demo.sh stop
    buttons:
      - name: Reset demo
        confirm: All changes since the last reset are lost.   # optional: asks first
        run: ./demo.sh reset
```

Commands run on this Mac in a fresh copy of the repo, for at most 15 minutes, and only when you click. If one fails, its last line is shown. They are off until you turn on **Allow app buttons** in the repo's Settings.

### Programs on this Mac

The same file can list programs that are neither Docker apps nor deployed by Nook:

```yaml
apps:
  Night watch:                 # macOS keeps it running, as a login item
    background: night-watch    # the label macOS knows it by
    active: ~/Library/Logs/night-watch.log   # optional: a file it keeps writing to…
    within: 10                 # …at least this often, in minutes
    folder: tools/watch        # optional: where its code is in this repo
    about: Tells me when something moves.
  Simulator:                   # you start it when you need it
    program: ./start.sh
    port: 8000                 # optional: where it answers once it is ready
  My iPhone app:               # opens in Xcode
    open: ios/MyApp.xcodeproj
```

- **Background programs** are only watched. You are told when one stops, or runs but goes quiet for longer than `within`. Nook looks at the file's time, never at what is in it, and has no buttons for these.
- **Programs you start** are never "down" and cause no notifications. They run in the folder where you work on the repo, because what they need may be installed there. Starting one needs **Allow app buttons**, and it stops when Nook does.

## Public links

A public link gives an app that Nook deployed an address on the internet, such as `recipes.example.com`. Only the people you list can open it: Cloudflare sends each of them a code by email first.

### Connect once

Connecting puts nothing online. On the Apps page, open **Public links**. You need a domain on Cloudflare, and Zero Trust set up in that account. **Make a key at Cloudflare** opens Cloudflare's page for API tokens with the permissions filled in. Choose only the account and the domain you want to use.

Nook asks Cloudflare what the key can see, and only keeps a key that has everything it needs. It can't tell beforehand whether the key may also change those things.

Install `cloudflared` too, Cloudflare's own program that carries visitors to your Mac:

```bash
brew install cloudflared
```

### Share an app

On the app, click **Share**, choose a name and list the email addresses. It takes a minute or two. Nook then opens the address itself, as a stranger would. If Cloudflare's sign-in page doesn't come up, Nook turns the link off and says why.

<img src="images/share.png" width="420" alt="The Share form: a name for the address, who can open it, and when it turns off">

- **People on the list can do everything in the app that you can**, unless it has its own sign-in.
- **Send them the address yourself.** Nook and Cloudflare don't write to them until they open it.
- **They aren't asked for a code every time.** Cloudflare remembers a sign-in for a while, also for your other links and apps that allow the same email. To see what a stranger sees, use a browser that never signed in, with every private window closed first.
- **Who can open it** changes the list. If you remove someone, everybody has to sign in again.
- **The link turns itself off** after 24 hours, or the time you choose. **Change time** starts the time again, or keeps the link on until you turn it off.
- **It works while your Mac is awake**, Nook is running and the app is started. After your Mac slept, the page says how long the link couldn't be opened.
- **Turn off** works at once, even without internet. If Nook can't remove the address and the email check at Cloudflare just then, it says so and keeps trying.
- **There is no "anyone" option**, and Nook itself can't be shared.

If your browser says that the address can't be found, your network still remembers that it didn't exist, because someone looked it up before. That lasts up to half an hour, only on that network.

Webhooks and most phone apps can't get past the email check. Some apps also refuse addresses they don't know. Add the public address to the app's own list of allowed hosts then.

### If a link stops working

Nook looks at every link once in a while, both at Cloudflare and as a stranger would. If something has been wrong for two minutes, you get a notification, and it shows on the home page. That happens when your Mac loses its connection, or when someone changes or deletes what Nook made at Cloudflare. If a link ever opens without asking for an email, Nook turns it off at once.

### What Nook makes at Cloudflare

One tunnel named `nook-` and some letters, and for each link a DNS record and an Access application named “Nook: ” and the address. It adds One-time PIN as a way to sign in if you don't have it. It never changes or deletes anything else, and refuses a name that is in use.

### Disconnect

Turn off your links before you disconnect or remove Nook, or their leftovers stay at Cloudflare. **Disconnect** removes the key from this Mac. Delete it at Cloudflare too if you don't need it any more. After restoring a backup on another Mac, connect again: the key isn't in the backup.

## On your phone

You can look at your repos, runs and apps on your phone. It only reads: a phone can't change, start or delete anything. It needs [Tailscale](https://tailscale.com), which connects your own devices without going on the public internet.

1. Install Tailscale on this Mac and on your phone, and sign in with the same account.
2. Open **Phone** in Nook, and run the command it shows. You only do this once.
3. Open the address it shows in Safari on your phone. Tap Share, then **Add to Home Screen**.
4. Open Nook from your home screen. Click **Make a code** on your Mac and enter it on your phone. The code works once, for 10 minutes.

Your Mac has to be awake. The first secure address puts your Mac's Tailscale name in a public list of certificates. That doesn't let anyone in.

A phone doesn't get secrets, backups, public links, git access or what your apps print. It does see your code and the output of your runs. If you lose it, click **Remove** on the Phone page, and remove it from Tailscale too.

To turn this off, run `tailscale serve --https=443 off`.

### A real iPhone app

`ios/` has a small app that shows the same pages, behind Face ID. It asks again after a minute away. You build it yourself, with Xcode and an Apple developer account. With a free account it stops working after 7 days, and with a paid one after about a year. Then install it again.

1. Do the steps above first, up to the address.
2. Make the file `ios/Local.xcconfig`. Git leaves it out, so your address stays on this Mac. The **Phone** page shows the first line, ready to copy:

   ```
   NOOK_ADDRESS = your-mac.your-network.ts.net
   NOOK_TEAM = your team's ID, from developer.apple.com/account
   NOOK_BUNDLE = a name of your own, such as com.example.nook
   ```

3. Open `ios/Nook.xcodeproj` in Xcode, choose your iPhone at the top and press Run.
4. Enter a code from the **Phone** page. The app needs its own code, and is listed there as "iPhone app".

The app only holds Nook's address. What it shows comes from Nook, so you don't have to install it again when Nook changes, only when its address does.

## Your folders on this Mac

Each repo's page, and an app's details on the Apps page, show the folder to work in, such as `~/workspace/nook/my-app`. A button opens it in your editor, and the menu next to it copies its path or shows it in Finder.

- Nook finds it by itself: it looks in `~/workspace` for git folders and reads where their `git push` goes. **Folder settings**, in that menu, changes where it looks, and your editor.
- It tells you about changes you haven't committed or pushed, and when the folder is behind Nook.
- It warns about copies of the same project that aren't connected to Nook, such as an old GitHub clone.
- If there is no folder yet, **Clone** suggests a place next to your others.
- It only looks. It never pulls, changes or deletes anything there.

## Reviewing and merging branches

Push to a branch other than the default one, and it shows up in the repo's **Branches** tab. Its page lists the commits, every changed file and whether the tests passed.

- **Merge** puts the branch into the default branch. That is the same as a push there: pipelines run, apps deploy if the tests pass, and the GitHub backup follows.
- If the default branch hasn't moved on, it gets the very same commits. Otherwise Nook adds a merge commit. It never rewrites history.
- **Test together** adds the default branch's newer commits to your branch and runs its tests, so you know the two work together before you merge.
- Nook asks first if the tests failed, are still running or never ran.
- If both branches changed the same lines, the page names the files and gives the commands to sort it out in your own folder.
- If anyone pushes while you're reading, Nook doesn't merge what you haven't seen.

## GitHub backup

In a repo's **Settings → GitHub backup**, enter the address of a repo that already exists on GitHub. Nook then copies the default branch there after every push.

- It is one way, and never by force. If GitHub has commits that Nook doesn't, Nook leaves them alone and tells you.
- It uses this Mac's own GitHub sign-in (`gh auth setup-git` or the keychain), so no token is stored in Nook.
- It asks first if the GitHub repo is public.
- If GitHub can't be reached, it tries again every 15 minutes, and when Nook starts.
- Other branches, tags, secrets, runs and app data are not included. The full backup has those.

## Full backup

The **Backup** page saves everything in one encrypted file, in a folder you choose, such as one on an external drive.

- **What's in it:** every repo with all its branches and tags, secrets, settings, runs and logs, the files your deployed apps keep, and the PostgreSQL databases in your Docker containers. A database that is off can't be saved; Nook tells you if one you chose is missing.
- **What isn't:** work you haven't pushed to Nook, other kinds of databases, and what an app keeps in your browser. Docker images aren't either: after moving to a new Mac, run each app's pipeline once.
- **The password** can't be reset. Nook keeps a key made from it, so it can back up by itself, but never the password, and always asks for it to restore.
- **By itself:** every day or week, when the folder can be reached, so also soon after you connect the drive. It reads each new backup back in full before it removes older ones, and tells you if one fails or if a week goes by without one.
- **Restoring:** one repo (next to the one you have, if there is one), one database, or everything. What was there before is kept: databases as `name_before_<date>` in the same container, and the rest in `~/.nook/before-restore-<date>`. Delete those yourself when you're sure.
- **On a new Mac:** start Nook, open **Backup → Restore from a file**, and choose **Restore everything**.
- **Without the web page:** `./nook extract <backup file> <new folder>` writes everything in a backup to a folder, unencrypted.

## Your data

Everything is in `~/.nook`: repos (ordinary bare git repos), runs, logs, secrets and apps. The Backup page saves all of it.

| Setting | Default |
| --- | --- |
| `NOOK_DATA` | `~/.nook` |
| `NOOK_PORT` | `4600` |
| `NOOK_PARALLEL` (jobs at once) | `3` |
| `NOOK_CHECK` (seconds between looks at your apps) | `15` |

## Safety

- There is no login. Nook only listens on this Mac, and blocks requests from other websites. Any program or user account on this Mac can still open it, but only programs that run as you can change something.
- [A phone](#on-your-phone) comes in through a port of its own, 4604, which only listens on this Mac and is reached through Tailscale. Nook answers a fixed list of questions there, and only to phones you let in with a code. It keeps a fingerprint of each phone's key, not the key.
- Containers can read from Nook but not change it, whichever Docker app runs them. Nook looks at which program opened a connection, and blocks changes when it can't tell. Treat this as protection against accidents, not against determined hostile code.
- Mac jobs run as you, with access to all your files. They are off for every repo until you allow them.
- Secrets are stored unencrypted in `~/.nook/nook.db`, which only your user account can read. They are replaced with `***` in logs, unless a command changes how they look (for example, by encoding them).
- The keys to your Cloudflare account and to Nook's tunnel are in the Mac's Keychain instead, as “Nook Cloudflare” and “Nook Cloudflare tunnel”. That keeps them out of Nook's files and backups, but other programs that run as you may still be able to ask the Keychain for them.
- A public link is checked twice: Cloudflare asks for the email, and `cloudflared` on your Mac turns away anyone without Cloudflare's pass for that app. Which apps can be reached is decided on your Mac, not at Cloudflare.

## Changing Nook itself

The server is Python, in `nookd/`. The interface is React, in `web/`, with verity-light's fonts and icons, and calmer colours. The colours are in `web/src/index.css`. It's already built, so you only need this after changing something in `web/`. It builds inside Docker, so Node isn't needed on your Mac:

```bash
web/build.sh
```

Then reload the page. After changing the server, run `./nook install` again.

`.venv/bin/python tests/run.py` tests the server. `tests/ui/run.sh` tests every screen in the engines of Chrome, Safari and Firefox, in a container with its own empty Nook. Nook runs both on every push to its own repo (`.nook/workflows/test.yml`), but that never updates the Nook you are using: a restart would cancel the very run that is testing it.
