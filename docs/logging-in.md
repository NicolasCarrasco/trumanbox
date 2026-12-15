# Logging in to sites inside a box

A new box is like a new laptop: a clean browser with no accounts. You sign in once, by hand, and the box
remembers.

## Sign in through the web viewer

1. Open the panel at <http://localhost:6900> and choose **Open viewer** on the box
   (or go straight to `http://localhost:6900/viewer/<box>`).
2. You are looking at the box's screen. Click into the Chromium window, go to the site and sign in as usual:
   password, 2FA code, passkey prompt, "trust this device", all of it.
3. When Chromium offers to **save the password**, answer **Never** (or just close the bubble). You do not need
   it: the login persists through the site's cookies. And a saved password would sit in the box's profile,
   which is not encrypted at rest.
4. Close the tab of the viewer when you are done. The box keeps running, signed in.

Tips for the viewer:

- **Paste** in the toolbar sends text from your computer into the box. Your browser does not share its
  clipboard with the box, so this is how a long password or a code gets in.
- **Scale to fit** and **Full screen** help on a small window. To read small text, zoom with **−**, **+** and
  the percentage button (75 to 200 %; the percentage goes back to 100 %): the page scrolls when the screen is
  larger than the window, and your browser remembers the choice. The size of the box's screen itself is fixed.
- If an agent is working in another box while nothing happens in this one, the viewer says so and links there.
- **Wall**, in the panel, shows every awake box at once, refreshed about once a second. It only looks: it takes
  no screen from an agent and wakes nothing. Click a box to open its viewer and take control.
- While you are in the viewer, the screen is yours: agents cannot use the real mouse and keyboard (`screen_*`),
  and their page-level tools (`browser_*`) keep working in their own windows. The screen goes back to them when
  you close the viewer.
- If the box was asleep, opening the viewer wakes it.

## Or sign in over RDP

Same screen, in a native remote desktop window, and the same rule: while you are connected the screen is
yours. See [RDP](rdp.md).

## When an agent asks you to step in

Sites sometimes ask again: an expired session, a new 2FA prompt, a captcha. Agents are told to work through
sign-in pages with the tools they have, and to call a person when they are stuck or need something only you
have: a password, a code sent to your phone, a hardware key. The agent then calls `box_view`, which brings its
window to the front and gives you the viewer link and the RDP address. Open either one, do what the site asks,
and tell the agent you are done. It continues from the same page.

Do not paste passwords into a chat. The viewer is the place for them.

## What is kept

| | Kept? |
|---|---|
| Cookies and site sessions | Yes, in the box's profile on your disk |
| Site storage, history, permissions you granted | Yes |
| Downloads | Yes, in the box's downloads folder |
| Across `docker stop` / `docker start`, reboots and image updates | Yes, as long as the `trumanbox-data` volume stays |
| After deleting a box | Yes, unless you tick **Also delete the browser profile**. Creating a box with the same name brings the logins back |

A site can still end a session on its side (a timeout, a "sign out everywhere"). Then you sign in again, once.

## Things to know

- **You sign in to sites, not to the browser.** There is no browser account sync inside a box.
- **Do not save passwords in the box's browser.** Inside the container Chromium has no system keychain, so its
  password store is protected by file permissions only. Cookies keep you signed in without it. For a value an
  agent must type for you, use a [box secret](secrets.md): it fills it by name and never sees it.
- **Every session in a box is the same person.** All agents connected to a box share its logins. Use one box per
  identity or role.
- **Treat the profile as a set of passwords.** Whoever can read `/data/boxes/<box>/profile` is logged in to those
  accounts. See the security section of the [README](../README.md#security-in-plain-words).
