# Nook

**Push your code, and your Mac tests it, runs it and backs it up.**

Nook is a small, private home for your side projects. It keeps your git repos, runs your tests on every push, puts the new version live on your Mac if they pass, and tells you when an app goes down. There's no account and no server to rent.

![Nook's home page: what needs attention, and three projects that are live, each with its address](docs/images/home.png)

## What you get

- **Tests and deploys on every push.** The files look like GitHub Actions, and Nook suggests one that fits your project.
- **No broken versions.** If the tests or the new version's health check fail, the old one stays or comes back.
- **One page for everything that runs:** the apps Nook deployed, your other Docker apps, and web addresses you want to watch. You get a Mac notification when one goes down.
- **Branches you can review and merge,** with the changes, the commits and the test results in one place.
- **Links for people you choose.** Give an app a public address that only the email addresses you list can open. It turns itself off after a day, unless you choose otherwise. This is optional and needs a domain on Cloudflare.
- **Reminders of what's easy to forget,** such as work you haven't pushed or a missing backup.
- **One encrypted backup** of your repos, secrets, app files and PostgreSQL databases. Your main branches can also be copied to GitHub.

![The Apps page: every running app, its address and how much memory it uses](docs/images/apps.png)

## Is it for you?

It's a good fit if you work alone, have a few projects, and use a Mac that is on most of the time.

It isn't for you if:

- **you work in a team.** Nook has no logins and can only be used on the Mac it runs on. You can [look at it on your own phone](docs/guide.md#on-your-phone).
- **you want a public website.** Apps run on `localhost`. You can [show one to people you choose](#show-an-app-to-someone), but not to everyone, and only while your Mac is awake.
- **you use Windows or Linux.** Nook is made for macOS.

## Install

You need [Homebrew](https://brew.sh) and [Docker Desktop](https://www.docker.com/products/docker-desktop/). Docker runs your tests and apps, and Nook offers to open it when it's closed.

1. Install Python and git. Nook needs Python 3.11 or newer, and the one that comes with Apple's tools can be older.

   ```bash
   brew install python git
   ```

2. Download Nook. Keep the folder, because Nook runs from it.

   ```bash
   git clone https://github.com/Luxubu/nook.git ~/nook
   ```

3. Start it, now and at every login.

   ```bash
   ~/nook/nook install
   ```

Then open **http://localhost:4600**.

To try it without starting it at login, use `~/nook/nook` in step 3, and press Ctrl-C to stop it.

## Your first five minutes

1. Click **Try the example**. Nook makes a small website, tests it and puts it live. The first time, Docker has to download what the test needs.
2. Open `index.html` in Nook, change the heading and save. The live site updates by itself.
3. Now remove the `<h1>` line and save. The test fails, and the old site stays up.

## Add your own project

1. Click **New repo**, choose **An existing repo**, and enter its GitHub address or a folder on your Mac. Nook copies it and doesn't change the original.
2. Open its **Pipelines** tab and pick a suggestion. Nook knows Node.js, Python, Go and Rust projects, Dockerfiles and plain websites.
3. Click **Clone** and run the command it shows in Terminal. That gives you a folder that pushes to Nook, and you work there from now on. Nook looks for your folders in `~/workspace`. If yours are somewhere else, change it under **Folder settings**, in the menu below the repo's name.

![A branch that is ready to merge, with its test results and changes](docs/images/branch.png)

## Show an app to someone

Everything above works without Cloudflare. To give an app an address on the internet, you need a domain on Cloudflare and Cloudflare's Zero Trust, which has a free plan.

1. Install `cloudflared`, Cloudflare's program that carries visitors to your Mac.

   ```bash
   brew install cloudflared
   ```

2. On the **Apps** page, open **Public links** and connect your Cloudflare account. Nook opens the right page there, with the permissions filled in.
3. Open your repo's **Apps** tab and click **Share**. Choose a name, list who can open it, and send them the address.

Cloudflare asks visitors for their email and sends them a code before they see anything. If the link breaks, Nook tells you. If it ever opens without asking, Nook turns it off. The guide explains [how links work and what Nook makes at Cloudflare](docs/guide.md#public-links).

![An app with a public link: three people can open it, and it turns off in 24 hours](docs/images/link.png)

## Good to know about safety

- **Only your Mac can open Nook,** and phones you let in, which can only read. But any program or person using your Mac can. There is no password.
- **Secrets are stored unencrypted** in `~/.nook`, in a file only your user account can read.
- **People you share an app with can do everything in it that you can,** unless it has its own sign-in. The link leads only to that app, not to Nook or your other apps.
- **Tests run in Docker** unless you allow a repo to run commands directly on your Mac. Those can reach all your files, so only allow it for code you trust.

The guide has [more about safety](docs/guide.md#safety).

## Update or remove

To update, get the new version and install it again:

```bash
git -C ~/nook pull && ~/nook/nook install
```

If Nook doesn't start, the reason is in `~/.nook/nook.log`. After moving Nook's folder, run `install` again from its new place.

To stop Nook, and no longer start it at login:

```bash
~/nook/nook uninstall
```

Your repos and settings stay in `~/.nook`. **Deleting that folder deletes your repos too,** so make a backup or push them somewhere else first. Turn off your public links before you uninstall, so nothing stays behind at Cloudflare. Docker apps keep running without Nook: if you don't want them, remove them on the Apps page before you uninstall.

## More

- [The guide](docs/guide.md) has everything in detail: pipelines, app buttons, backups and settings.
- [Changing Nook itself](docs/guide.md#changing-nook-itself) explains how the code is laid out and tested.

## Licence

Nook is under the [MIT licence](LICENSE). The fonts that come with it, Inter and IBM Plex Mono, are under the [SIL Open Font License](LICENSE-fonts.txt).
